#!/bin/bash
# Build and start Mobile Agent with its Android phones on this Linux server, with HTTPS at your domain (docs/server.md).
#   bash scripts/server-deploy.sh agent.example.com
# Runs the server check first, asks you to accept Google's Android SDK terms (the image holds Google's emulator), builds (first time: 20-40 minutes,
# about 12 GB of downloads), starts, waits until the app answers over HTTPS, and prints the sign-in link. Run it again to update after a git pull.
set -euo pipefail
cd "$(dirname "$0")/.."
DOMAIN="${1:-${DOMAIN:-}}"
[ -n "$DOMAIN" ] || { echo "Usage: bash scripts/server-deploy.sh <domain>   (a DNS A record for the domain must point at this server)" >&2; exit 1; }
bash scripts/server-check.sh || { echo "Fix the FAIL lines above first." >&2; exit 1; }

ips="$(getent ahostsv4 "$DOMAIN" 2>/dev/null | awk '{print $1}' | sort -u | tr '\n' ' ')"
if [ -z "$ips" ]; then echo "WARN  $DOMAIN does not resolve yet: HTTPS needs its DNS A record pointing at this server's public IP (it can take a few minutes)."
else echo "INFO  $DOMAIN points at: $ips(this must be this server's public IP; on AWS, the instance's Elastic or public IPv4)"; fi

if [ "${ACCEPT_ANDROID_SDK_LICENSE:-}" != "yes" ]; then
  echo
  echo "The image contains Google's Android emulator and an Android 14 Google Play system image, under the Android SDK terms:"
  echo "  https://developer.android.com/studio/terms"
  read -r -p "Type yes if you accept them: " answer
  [ "$answer" = "yes" ] || { echo "Not accepted: nothing was built." >&2; exit 1; }
  ACCEPT_ANDROID_SDK_LICENSE=yes
fi
KVM_GID="$(stat -c %g /dev/kvm)"
export DOMAIN KVM_GID ACCEPT_ANDROID_SDK_LICENSE
docker compose -f compose.server.yml up -d --build

echo "Waiting for https://$DOMAIN (the first HTTPS certificate takes up to a minute)..."
for _ in $(seq 1 60); do
  if curl -fsS --max-time 5 "https://$DOMAIN/api/health" > /dev/null 2>&1; then
    echo "READY: https://$DOMAIN answers."
    link="$(docker compose -f compose.server.yml logs mobile-agent 2>/dev/null | grep -o "https://[^ ]*#token=[^ ]*" | tail -1)"
    [ -n "$link" ] && echo "Sign in once with: $link   (keep it private; the browser remembers it)" \
                   || echo "You set APP_TOKEN yourself: open https://$DOMAIN/#token=<your APP_TOKEN>"
    echo "Then: Setup (top right) for the Meta API key and the phones. Check the phones with: bash scripts/server-selftest.sh"
    exit 0
  fi
  sleep 5
done
echo "https://$DOMAIN does not answer yet. Look at: docker compose -f compose.server.yml logs --tail 50" >&2
exit 1
