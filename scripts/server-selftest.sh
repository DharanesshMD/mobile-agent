#!/bin/bash
# On the server, after scripts/server-deploy.sh: does everything work as on the Mac? Paste the whole output back if anything FAILs.
#   bash scripts/server-selftest.sh [domain]
set -u
cd "$(dirname "$0")/.."
DOMAIN="${1:-${DOMAIN:-}}"
export DOMAIN="${DOMAIN:-unset.invalid}" KVM_GID="${KVM_GID:-$(stat -c %g /dev/kvm 2>/dev/null || echo 0)}"
C="docker compose -f compose.server.yml"
echo "== server"
echo "INFO  $(uname -srm), $(nproc) CPUs, $(free -g | awk '/^Mem:/ {print $2" GB memory, "$7" GB available"}')"
$C ps --format '{{.Service}}: {{.Status}}' 2>/dev/null | sed 's/^/INFO  /'
if [ "$DOMAIN" != "unset.invalid" ]; then
  code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 "https://$DOMAIN/api/health")"
  [ "$code" = "200" ] && echo "PASS  https://$DOMAIN answers (valid certificate)" || echo "FAIL  https://$DOMAIN: HTTP $code (DNS, ports 80/443, or the https container: $C logs https)"
  code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 "https://$DOMAIN/api/setup")"
  [ "$code" = "401" ] || [ "$code" = "403" ] && echo "PASS  the API refuses requests without the token" || echo "FAIL  /api/setup without a token gave HTTP $code"
else
  echo "INFO  no domain given: HTTPS not checked (bash scripts/server-selftest.sh agent.example.com)"
fi
$C exec -T mobile-agent /opt/docker/selftest.sh
echo "== memory now"
docker stats --no-stream --format 'INFO  {{.Name}}: {{.MemUsage}}, {{.CPUPerc}} CPU' 2>/dev/null
