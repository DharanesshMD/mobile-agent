# syntax=docker/dockerfile:1
# Mobile Agent: web UI + orchestrator + A2A + vault + phone gateway.
#   docker build .                     the app alone: phones are real phones, or an emulator on the host (docs/docker.md)
#   docker build --target server ...   the app AND its Android phones inside (Android emulator with Google Play, and LineageOS): a Linux x86_64
#                                      server with KVM (docs/server.md). Google's SDK terms do not allow publishing that image: build it where it runs.
ARG PYTHON_VERSION=3.12

FROM python:${PYTHON_VERSION}-slim AS builder
COPY --from=ghcr.io/astral-sh/uv:0.10.12 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --no-install-project

# What both images share: the system packages the app and the emulator need, the app user, the settings.
FROM python:${PYTHON_VERSION}-slim AS base
RUN apt-get update && apt-get install -y --no-install-recommends android-tools-adb tini procps default-jre-headless \
       libpulse0 libgl1 libnss3 libx11-6 libxkbfile1 libxcomposite1 libxdamage1 libxrandr2 libxfixes3 libxcursor1 libxi6 libxtst6 libasound2 libdbus-1-3 bash \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 app \
    && mkdir -p /app/data && chown -R app:app /app
WORKDIR /app
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    ANDROID_HOME=/app/data/android-sdk ANDROID_AVD_HOME=/app/data/android-avd EMU_GPU=swiftshader_indirect EMU_CORES=2 \
    MOBILE_AGENT_DOCKER=1 HOST=0.0.0.0 A2A_HOST=0.0.0.0 PORT=8000 PHONE_GATEWAY_PORT=8765 GAMES_PHONE=off
EXPOSE 8000 8765
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/api/health', timeout=4)"]
ENTRYPOINT ["/usr/bin/tini", "--", "/opt/docker/entrypoint.sh"]
CMD ["python", "-m", "agent.service"]

FROM base AS runtime
COPY --from=builder --chown=app:app /app/.venv /app/.venv
COPY --chown=app:app agent ./agent
COPY --chown=app:app web ./web
COPY --chown=app:app prompts ./prompts
COPY --chown=app:app scripts ./scripts
COPY --chown=app:app docker/ /opt/docker/
RUN chmod +x /opt/docker/entrypoint.sh
USER app
VOLUME /app/data

# Unit tests in the image (they need no phone or key; about 4 min):
#   docker build --target test -t mobile-agent:test . && docker run --rm --entrypoint python mobile-agent:test -m unittest discover -s tests
FROM runtime AS test
USER root
COPY --chown=app:app tests ./tests
COPY --chown=app:app docs ./docs
COPY --chown=app:app pyproject.toml ./
USER app
ENV HOST=127.0.0.1 A2A_HOST=127.0.0.1 PHONE_SLEEP=on GAMES_PHONE=on

# ---- the server image: the phones' large downloads first, in their own stages, so a code change rebuilds in seconds ----------------------------
# The Android emulator and its Android 14 Google Play system image (about 6 GB unpacked). Building it is accepting Google's Android SDK terms.
FROM python:${PYTHON_VERSION}-slim AS android-sdk
ARG TARGETARCH
ARG ACCEPT_ANDROID_SDK_LICENSE=no
ARG TOOLS_BUILD=11076708
ARG TOOLS_SHA1=d313adb7aedccf6cf0cfca51ec180f0059f5f8f8
RUN if [ "$TARGETARCH" != "amd64" ]; then echo "The server image is for x86_64 (amd64) servers: build with --platform linux/amd64 (Google publishes no emulator for Linux on ARM)." >&2; exit 1; fi; \
    if [ "$ACCEPT_ANDROID_SDK_LICENSE" != "yes" ]; then echo "The server image contains Google's Android emulator and a Google Play system image. Read the Android SDK terms at https://developer.android.com/studio/terms and build with --build-arg ACCEPT_ANDROID_SDK_LICENSE=yes if you accept them." >&2; exit 1; fi
RUN apt-get update && apt-get install -y --no-install-recommends curl unzip ca-certificates default-jre-headless && rm -rf /var/lib/apt/lists/*
RUN curl -fsSL -o /tmp/tools.zip "https://dl.google.com/android/repository/commandlinetools-linux-${TOOLS_BUILD}_latest.zip" \
    && echo "${TOOLS_SHA1}  /tmp/tools.zip" | sha1sum -c - \
    && unzip -q /tmp/tools.zip -d /tmp/tools && mkdir -p /opt/android-sdk/cmdline-tools && mv /tmp/tools/cmdline-tools /opt/android-sdk/cmdline-tools/latest \
    && rm -rf /tmp/tools /tmp/tools.zip
# sdkmanager checks every package it downloads against Google's published checksum
RUN yes | /opt/android-sdk/cmdline-tools/latest/bin/sdkmanager --sdk_root=/opt/android-sdk --licenses > /dev/null \
    && /opt/android-sdk/cmdline-tools/latest/bin/sdkmanager --sdk_root=/opt/android-sdk "emulator" "platform-tools" "system-images;android-34;google_apis_playstore;x86_64" > /dev/null \
    && mkdir -p /opt/android-sdk/platforms

# LineageOS 24 (Android 17) for x86_64: the same community build as on the Mac (docs/lineage.md), checked against the pinned SHA-256
# (also in agent/lineagesetup.py RELEASE["vm_x86_64"]). Only its two disks are kept, read-only: each phone writes to an overlay in the data volume.
FROM python:${PYTHON_VERSION}-slim AS lineage
ARG LINEAGE_URL=https://github.com/jqssun/android-lineage-qemu/releases/download/v2026.11.29/UTM-VM-lineage-24.0-20261129-jqssun-virtio_x86_64.zip
ARG LINEAGE_SHA256=bb0450881e04fce211a26508009a997d0b6cefed7ac28cca17356f933798f398
RUN apt-get update && apt-get install -y --no-install-recommends curl unzip ca-certificates && rm -rf /var/lib/apt/lists/*
RUN curl -fsSL -o /tmp/vm.zip "$LINEAGE_URL" && echo "$LINEAGE_SHA256  /tmp/vm.zip" | sha256sum -c - \
    && unzip -q /tmp/vm.zip -d /tmp/vm && mkdir -p /opt/lineage \
    && mv /tmp/vm/LineageOS_on_x86_64.utm/Data/vda.qcow2 /tmp/vm/LineageOS_on_x86_64.utm/Data/vdb.qcow2 /opt/lineage/ \
    && chmod 444 /opt/lineage/*.qcow2 && rm -rf /tmp/vm /tmp/vm.zip

FROM base AS server
RUN apt-get update && apt-get install -y --no-install-recommends qemu-system-x86 qemu-utils ovmf && rm -rf /var/lib/apt/lists/*
COPY --from=android-sdk /opt/android-sdk /opt/android-sdk
COPY --from=lineage /opt/lineage /opt/lineage
ENV ANDROID_HOME=/opt/android-sdk ANDROID_SDK_ROOT=/opt/android-sdk ANDROID_AVD_HOME=/app/data/android-avd LINEAGE_BASE=/opt/lineage PHONES_IN_IMAGE=1 \
    PATH="/app/.venv/bin:/opt/android-sdk/platform-tools:/opt/android-sdk/emulator:/opt/android-sdk/cmdline-tools/latest/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
COPY --from=builder --chown=app:app /app/.venv /app/.venv
COPY --chown=app:app agent ./agent
COPY --chown=app:app web ./web
COPY --chown=app:app prompts ./prompts
COPY --chown=app:app scripts ./scripts
COPY --chown=app:app docker/ /opt/docker/
RUN chmod +x /opt/docker/entrypoint.sh /opt/docker/selftest.sh
USER app
VOLUME /app/data

# keep the plain `docker build .` result the runtime image
FROM runtime
