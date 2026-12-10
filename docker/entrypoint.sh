#!/bin/sh
# Container start: the app refuses a non-loopback HOST without APP_TOKEN, so make sure one exists.
# APP_TOKEN from the environment wins; otherwise a random one is created once and kept in the data volume.
set -eu
mkdir -p data/logs data/apk
# no /dev/kvm (Docker Desktop on Mac/Windows): the emulator can only run in software
[ -e /dev/kvm ] || export EMU_ACCEL=off
# an APK shipped with the image (docker/mobile-agent.apk) is offered on the pairing page
if [ -f /opt/docker/mobile-agent.apk ] && [ ! -f data/apk/mobile-agent.apk ]; then cp /opt/docker/mobile-agent.apk data/apk/mobile-agent.apk; fi

if [ "${PHONES_IN_IMAGE:-}" = "1" ]; then
  # The server image (docs/server.md): the phones run in this container, with the server's hardware virtualization.
  if [ ! -r /dev/kvm ] || [ ! -w /dev/kvm ]; then
    if [ -e /dev/kvm ]; then why="/dev/kvm is here but user $(id -un) cannot open it: set KVM_GID to the server's kvm group id (stat -c %g /dev/kvm), as scripts/server-deploy.sh does"
    else why="no /dev/kvm in the container: the server has no hardware virtualization, or compose.server.yml's devices line is missing"; fi
    echo "ERROR: the phones cannot start. $why. See docs/server.md (bash scripts/server-check.sh on the server says what is missing)." >&2
    [ "${ALLOW_NO_KVM:-}" = "1" ] || exit 1
    echo "ALLOW_NO_KVM=1: starting the web app without phones." >&2
  fi
  # adb's key (what the phones trust) and the emulator's own settings live in the data volume, so a new container is trusted like the old one
  mkdir -p data/android-user "$ANDROID_AVD_HOME"
  if [ ! -L "$HOME/.android" ]; then rm -rf "$HOME/.android"; ln -s /app/data/android-user "$HOME/.android"; fi
  # the emulator's phone (its AVD) is made once, in the data volume, from the system image inside the image
  if [ -d "$ANDROID_HOME/system-images" ] && [ ! -f "$ANDROID_AVD_HOME/agent34ps.avd/config.ini" ]; then
    echo "Creating the Android emulator's phone (agent34ps) in the data volume..."
    echo no | avdmanager --silent create avd -n agent34ps -k "system-images;android-34;google_apis_playstore;x86_64" -d pixel_6 --force > /dev/null
  fi
fi

if [ -z "${APP_TOKEN:-}" ]; then
  f=data/.app_token
  if [ ! -s "$f" ]; then
    umask 077
    python -c 'import secrets; print(secrets.token_urlsafe(32))' > "$f"
  fi
  APP_TOKEN="$(cat "$f")"
  export APP_TOKEN
  if [ -n "${PUBLIC_URL:-}" ]; then
    echo "No APP_TOKEN set: using the generated one in the data volume. Open ${PUBLIC_URL%/}/#token=$APP_TOKEN"
  else
    echo "No APP_TOKEN set: using the generated one in the data volume. Open http://localhost:<published port, 8000 by default>/#token=$APP_TOKEN"
  fi
fi
exec "$@"
