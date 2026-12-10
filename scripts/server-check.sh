#!/bin/bash
# Is this Linux server able to run Mobile Agent with its Android phones? Run it before building (no root needed, changes nothing).
#   bash scripts/server-check.sh
# Exit code 0: ready. 1: something is missing (each FAIL line says what to do). Paths can be overridden for tests (PROC, DEV_KVM, HYPERVISOR_FILE, DF_PATH).
set -u
PROC="${PROC:-/proc}"; DEV_KVM="${DEV_KVM:-/dev/kvm}"; HYPERVISOR_FILE="${HYPERVISOR_FILE:-/sys/hypervisor/type}"; DF_PATH="${DF_PATH:-}"
ARCH="${ARCH:-$(uname -m)}"; OS="${OS:-$(uname -s)}"; MIN_DISK_GB="${MIN_DISK_GB:-30}"
fails=0; warns=0
pass() { printf 'PASS  %s\n' "$1"; }
fail() { printf 'FAIL  %s\n' "$1"; fails=$((fails + 1)); }
warn() { printf 'WARN  %s\n' "$1"; warns=$((warns + 1)); }

[ "$OS" = "Linux" ] && pass "Linux" || fail "This is $OS. The server image runs on Linux (Ubuntu 22.04/24.04 tested in the docs)."

case "$ARCH" in
  x86_64|amd64) pass "x86_64 CPU: both phones (Android emulator with Google Play, and LineageOS) can run" ;;
  aarch64|arm64) warn "ARM64 CPU: only LineageOS can run here (Google publishes no Android emulator for Linux on ARM); the server image is built for x86_64" ;;
  *) fail "CPU architecture $ARCH is not supported (x86_64 needed)" ;;
esac

hyp=""; [ -r "$HYPERVISOR_FILE" ] && hyp="$(cat "$HYPERVISOR_FILE" 2>/dev/null)"
if [ -e "$DEV_KVM" ]; then
  pass "hardware virtualization: $DEV_KVM is present"
  if [ -r "$DEV_KVM" ] && [ -w "$DEV_KVM" ]; then pass "$DEV_KVM is usable by $(id -un 2>/dev/null || echo this user)"
  else warn "$DEV_KVM exists but this user cannot open it; the container gets access through the kvm group (compose sets it), so this is fine for Docker"; fi
  gid="$(stat -c %g "$DEV_KVM" 2>/dev/null || true)"; [ -n "$gid" ] && pass "kvm group id: $gid (compose.server.yml reads it as KVM_GID)"
else
  if [ "$hyp" = "xen" ]; then
    fail "no $DEV_KVM: this is a Xen virtual machine (for example AWS t2/m4/c4), which cannot run another virtual machine. Use an instance with nested virtualization: AWS m8i/c8i/r8i (launch with NestedVirtualization=enabled), GCP n2 (--enable-nested-virtualization), Azure Dv3/Ev3 (security type Standard). See docs/server.md."
  else
    fail "no $DEV_KVM: hardware virtualization is off or not offered here. On a cloud VM switch on nested virtualization (AWS m8i/c8i/r8i, GCP n2, Azure Dv3/Ev3); on bare metal enable VT-x/AMD-V in the BIOS and load kvm_intel or kvm_amd. See docs/server.md."
  fi
fi
if grep -qwE 'vmx|svm' "$PROC/cpuinfo" 2>/dev/null; then pass "CPU virtualization flags (vmx/svm) visible"
elif [ "$ARCH" = "x86_64" ] || [ "$ARCH" = "amd64" ]; then warn "the CPU does not show vmx/svm: nested virtualization is probably not enabled for this instance"; fi

mem_kb="$(awk '/^MemTotal:/ {print $2}' "$PROC/meminfo" 2>/dev/null)"
if [ -n "$mem_kb" ]; then
  mem_gb=$((mem_kb / 1024 / 1024))
  if [ "$mem_gb" -ge 12 ]; then pass "memory: ${mem_gb} GB"
  elif [ "$mem_gb" -ge 8 ]; then warn "memory: ${mem_gb} GB works for one phone at a time; 16 GB is comfortable"
  else fail "memory: ${mem_gb} GB; at least 8 GB is needed (the phone alone takes 2 to 3 GB)"; fi
else warn "could not read the memory size"; fi

cpus="$(grep -c '^processor' "$PROC/cpuinfo" 2>/dev/null || echo 0)"
if [ "$cpus" -ge 4 ]; then pass "$cpus CPUs"; elif [ "$cpus" -ge 2 ]; then warn "$cpus CPUs: the phone renders in software, 4 or more is much smoother"; else fail "$cpus CPU: at least 2 are needed"; fi

if command -v docker >/dev/null 2>&1; then
  v="$(docker version --format '{{.Server.Version}}' 2>/dev/null || true)"
  if [ -z "$v" ]; then fail "Docker is installed but not reachable (is the daemon running, and is this user in the docker group?)"
  elif [ "${v%%.*}" -ge 24 ] 2>/dev/null; then pass "Docker $v"; else fail "Docker $v is too old (24 or newer)"; fi
  docker compose version >/dev/null 2>&1 && pass "docker compose" || fail "the docker compose plugin is missing (apt install docker-compose-plugin)"
  [ -z "$DF_PATH" ] && DF_PATH="$(docker info --format '{{.DockerRootDir}}' 2>/dev/null || echo /)"
else
  fail "Docker is not installed (https://docs.docker.com/engine/install/ubuntu/)"
fi
[ -z "$DF_PATH" ] && DF_PATH=/
free_gb="$(df -Pk "$DF_PATH" 2>/dev/null | awk 'NR==2 {print int($4/1024/1024)}')"
if [ -n "$free_gb" ]; then
  if [ "$free_gb" -ge "$MIN_DISK_GB" ]; then pass "free disk for Docker: ${free_gb} GB"; else fail "free disk for Docker: ${free_gb} GB; the image and phones need about $MIN_DISK_GB GB"; fi
fi

if command -v ss >/dev/null 2>&1; then
  for p in 80 443; do
    if ss -ltnH "sport = :$p" 2>/dev/null | grep -q .; then fail "port $p is in use: the HTTPS proxy needs ports 80 and 443 (stop the other web server, or change the ports in compose.server.yml)"
    else pass "port $p is free"; fi
  done
fi

echo
if [ "$fails" -eq 0 ]; then echo "READY: $warns warning(s). Next: see docs/server.md, Deploy."; exit 0; fi
echo "NOT READY: $fails problem(s), $warns warning(s). Fix the FAIL lines first."; exit 1
