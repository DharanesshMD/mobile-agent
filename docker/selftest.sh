#!/bin/bash
# Inside the server container: do both phones really run here? Prints one PASS/FAIL line per check and a summary to paste back.
#   docker compose -f compose.server.yml exec mobile-agent /opt/docker/selftest.sh        (scripts/server-selftest.sh runs it for you)
# The emulator: the app boots it by itself when it is Phone, so this waits for it and reads it over adb.
# LineageOS before its guided first start: booted here once to prove it works, screenshotted, then shut down and its disks reset, so the
# Setup page's guided first start still begins from a clean phone. Nothing here sends anything outside the container.
set -u
cd /app
fails=0
pass() { printf 'PASS  %s\n' "$1"; }
fail() { printf 'FAIL  %s\n' "$1"; fails=$((fails + 1)); }
info() { printf 'INFO  %s\n' "$1"; }
usage() { ps -o rss=,pcpu= -p "$1" 2>/dev/null | awk '{printf "%.2f GB memory, %s%% CPU", $1/1048576, $2}'; }

echo "== container"
if [ -r /dev/kvm ] && [ -w /dev/kvm ]; then pass "/dev/kvm usable by $(id -un)"; else fail "/dev/kvm not usable: nothing below can boot (docs/server.md)"; fi
python -c 'import urllib.request as u; u.urlopen("http://127.0.0.1:8000/api/health", timeout=5)' 2>/dev/null && pass "web app answers inside the container" || fail "web app does not answer on :8000"
info "Phone is: $(grep -h '^PHONE_BACKEND=' data/settings.env 2>/dev/null | tail -1 | cut -d= -f2 || true) (empty = the emulator until LineageOS is set up)"
info "memory free in the container's host: $(awk '/MemAvailable/ {printf "%.1f GB", $2/1048576}' /proc/meminfo), CPUs: $(nproc)"

echo "== Android emulator (Android 14, Google Play)"
EMU_BIN="$(ls "$ANDROID_HOME"/emulator/qemu/linux-x86_64/qemu-system-x86_64* 2>/dev/null | head -1)"
if [ -n "$EMU_BIN" ] && [ -x "$EMU_BIN" ]; then
  missing="$(ldd "$EMU_BIN" 2>/dev/null | grep 'not found' | awk '{print $1}' | tr '\n' ' ')"
  [ -z "$missing" ] && pass "emulator installed, all its libraries present" || fail "emulator libraries missing: $missing"
else fail "emulator not in the image ($EMU_BIN)"; fi
[ -f "$ANDROID_AVD_HOME/agent34ps.avd/config.ini" ] && pass "its phone (AVD agent34ps) is in the data volume" || fail "no AVD agent34ps in $ANDROID_AVD_HOME"
emulator -accel-check 2>&1 | grep -qi "is installed and usable" && pass "emulator sees KVM" || fail "emulator -accel-check: $(emulator -accel-check 2>&1 | tail -1)"
EMU="adb -s emulator-5554"
EMU_MATCH='^[^ ]*qemu-system[^ ]* .*-avd agent34ps( |$)'   # as agent/lifecycle.py finds it
if pgrep -f "$EMU_MATCH" >/dev/null || [ "$(grep -h '^PHONE_BACKEND=' data/settings.env 2>/dev/null | tail -1 | cut -d= -f2)" != "lineage" ]; then
  info "waiting up to 10 minutes for the emulator to finish booting (the app starts it)..."
  ok=""
  for _ in $(seq 1 120); do
    [ "$($EMU shell getprop sys.boot_completed 2>/dev/null | tr -d '\r')" = "1" ] && { ok=1; break; }
    sleep 5
  done
  if [ -n "$ok" ]; then
    pass "emulator booted: Android $($EMU shell getprop ro.build.version.release | tr -d '\r'), $($EMU shell getprop ro.product.model | tr -d '\r'), $($EMU shell wm size | tr -d '\r' | tail -1)"
    $EMU shell pm list packages 2>/dev/null | grep -q com.android.vending && pass "Google Play is on it" || fail "no Google Play on the emulator"
    $EMU exec-out screencap -p > data/selftest-emulator.png 2>/dev/null && [ -s data/selftest-emulator.png ] && pass "screenshot: data/selftest-emulator.png ($(stat -c %s data/selftest-emulator.png) bytes)" || fail "no screenshot from the emulator"
    pid="$(pgrep -f "$EMU_MATCH" | head -1)"; [ -n "$pid" ] && info "emulator uses $(usage "$pid")"
  else
    fail "emulator did not boot in 10 minutes (see data/emulator.log)"
  fi
else
  info "LineageOS is Phone, so the emulator is not started (switch on the Setup page to test it)"
fi

echo "== LineageOS (Android 17)"
[ -f "$LINEAGE_BASE/vda.qcow2" ] && pass "LineageOS disks in the image ($(du -sh "$LINEAGE_BASE" | cut -f1))" || fail "no LineageOS in $LINEAGE_BASE"
command -v qemu-system-x86_64 >/dev/null && pass "$(qemu-system-x86_64 --version | head -1)" || fail "qemu-system-x86_64 missing"
LIN="adb -s localhost:5575"
if [ -f data/lineage/setup-done ]; then
  info "LineageOS is set up (first start done)"
  if pgrep -f "qemu-system-x86_64 -name lineage" >/dev/null; then
    adb connect localhost:5575 >/dev/null 2>&1
    pass "running: Android $($LIN shell getprop ro.build.version.release 2>/dev/null | tr -d '\r'), $($LIN shell wm size 2>/dev/null | tr -d '\r' | tail -1)"
    info "LineageOS uses $(usage "$(pgrep -f 'qemu-system-x86_64 -name lineage' | head -1)")"
  else info "not running now (it starts when it is Phone and a task needs it)"; fi
elif pgrep -f "qemu-system-x86_64 -name lineage" >/dev/null; then
  info "LineageOS is running for its guided first start: finish it on the Setup page"
else
  info "booting LineageOS once to check it (first boot: up to 10 minutes)..."
  bash scripts/lineage-vm.sh > /dev/null 2> data/selftest-lineage.err || { fail "LineageOS did not start: $(tail -1 data/selftest-lineage.err)"; }
  t0=$(date +%s); state=""
  for _ in $(seq 1 120); do
    adb connect localhost:5575 >/dev/null 2>&1
    state="$($LIN get-state 2>/dev/null | tr -d '\r')"
    case "$state" in device|unauthorized) break ;; esac
    pgrep -f "qemu-system-x86_64 -name lineage" >/dev/null || break
    sleep 5
  done
  pid="$(pgrep -f 'qemu-system-x86_64 -name lineage' | head -1)"
  if [ "$state" = device ] || [ "$state" = unauthorized ]; then
    pass "LineageOS booted to Android in $(( $(date +%s) - t0 )) s (adb: $state; Android keeps adb locked until its first-start screens are done)"
    sleep 20   # let the first screen draw
    python -c 'from agent.qmp import Qmp; open("data/selftest-lineage.png", "wb").write(Qmp("data/lineage/qmp.sock").screenshot())' 2>/dev/null \
      && pass "screenshot of its first-start screen: data/selftest-lineage.png ($(stat -c %s data/selftest-lineage.png) bytes)" || fail "no screenshot through QEMU"
    [ -n "$pid" ] && info "LineageOS uses $(usage "$pid")"
  else
    fail "LineageOS did not reach Android in 10 minutes (see data/lineage/serial.log)"
  fi
  if [ -n "$pid" ]; then kill "$pid" 2>/dev/null; sleep 3; kill -9 "$pid" 2>/dev/null; fi
  rm -rf data/lineage/disks data/lineage/vars.fd data/lineage/qmp.sock data/lineage/monitor.sock   # back to a clean phone for the guided first start
  info "LineageOS shut down and reset: set it up from the Setup page"
fi

echo
[ "$fails" -eq 0 ] && echo "SELFTEST PASSED" || echo "SELFTEST: $fails problem(s)"
exit $(( fails > 0 ))
