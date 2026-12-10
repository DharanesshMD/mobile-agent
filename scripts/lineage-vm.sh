#!/bin/bash
# Start the LineageOS phone: a QEMU virtual machine with the computer's hardware virtualization, no window.
#   Apple Silicon Mac: the arm64 image, qemu-system-aarch64 with Apple's hvf.   Linux x86_64 (the server image): the x86_64 image, qemu-system-x86_64 with KVM.
# adb reaches it on localhost:$LINEAGE_ADB_PORT (default 5575; 5554/5555 belong to the Android emulator).
# QEMU's control sockets (qmp.sock, monitor.sock) sit next to the disks: they take a screenshot and send taps when adb cannot yet (first-time setup).
# Disks: the unpacked release in $LINEAGE_DIR/LineageOS_on_<arch>.utm/Data, or, with LINEAGE_BASE (the server image), thin overlays in $LINEAGE_DIR/disks
# on the read-only disks in LINEAGE_BASE: the 2.4 GB image stays in the Docker image, only what the phone changes is written to the data volume.
# Usage: lineage-vm.sh            start in the background (prints the QEMU pid)
#        lineage-vm.sh --foreground   start in this shell (for the app's lifecycle, which tracks the process itself)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DIR="${LINEAGE_DIR:-$ROOT/data/lineage}"
BASE="${LINEAGE_BASE:-}"
PORT="${LINEAGE_ADB_PORT:-5575}"
MEM="${LINEAGE_MEMORY:-2048}"
CPUS="${LINEAGE_CORES:-2}"
WIDTH="${LINEAGE_WIDTH:-720}"; HEIGHT="${LINEAGE_HEIGHT:-1600}"   # a phone-shaped screen: on a wide one Android 17 turns on desktop windowing and the setup wizard opens off-screen
ARCH="${LINEAGE_ARCH:-$(uname -m)}"
case "$ARCH" in
  arm64|aarch64) BIN=qemu-system-aarch64; MACHINE=virt; UTM=LineageOS_on_arm64.utm
                 FIRMWARE="edk2-aarch64-code.fd:edk2-arm-vars.fd AAVMF_CODE.fd:AAVMF_VARS.fd" ;;
  x86_64|amd64)  BIN=qemu-system-x86_64; MACHINE=q35; UTM=LineageOS_on_x86_64.utm
                 FIRMWARE="edk2-x86_64-code.fd:edk2-i386-vars.fd OVMF_CODE_4M.fd:OVMF_VARS_4M.fd OVMF_CODE.fd:OVMF_VARS.fd" ;;
  *) echo "LineageOS cannot run on a $ARCH CPU (arm64 or x86_64 needed)" >&2; exit 1 ;;
esac
QEMU="${QEMU:-$(command -v "$BIN" || echo "/opt/homebrew/bin/$BIN")}"
[ -x "$QEMU" ] || { echo "$BIN is not installed (Mac: brew install qemu; Debian/Ubuntu: apt install qemu-system-x86 qemu-utils ovmf)" >&2; exit 1; }
QEMU_IMG="$(dirname "$QEMU")/qemu-img"; [ -x "$QEMU_IMG" ] || QEMU_IMG="$(command -v qemu-img || true)"
case "$(uname -s)" in Darwin) DEFAULT_ACCEL=hvf ;; *) DEFAULT_ACCEL=kvm ;; esac
ACCEL="${LINEAGE_ACCEL:-$DEFAULT_ACCEL}"
if [ "$ACCEL" = kvm ] && ! { [ -r /dev/kvm ] && [ -w /dev/kvm ]; }; then
  echo "No usable /dev/kvm: this computer offers no hardware virtualization to $(id -un), so the phone cannot start. On a server see docs/server.md (nested virtualization, and the kvm group in compose.server.yml)." >&2
  exit 3
fi
CPU=host; [ "$ACCEL" = tcg ] && CPU=max   # tcg: software only, for tests; far too slow for a phone

CODE=""; VARS_TEMPLATE=""
for pair in $FIRMWARE; do   # the UEFI firmware and its settings template must be a matching pair (their sizes go together)
  for d in "$(dirname "$QEMU")/../share/qemu" /usr/share/qemu /usr/share/OVMF /usr/share/ovmf /usr/share/AAVMF /usr/share/qemu-efi-aarch64; do
    if [ -f "$d/${pair%%:*}" ] && [ -f "$d/${pair##*:}" ]; then CODE="$d/${pair%%:*}"; VARS_TEMPLATE="$d/${pair##*:}"; break 2; fi
  done
done
[ -n "$CODE" ] || { echo "No UEFI firmware for $BIN found (Debian/Ubuntu: apt install ovmf)" >&2; exit 1; }

mkdir -p "$DIR"
if [ -n "$BASE" ]; then
  DATA="$DIR/disks"
  [ -f "$BASE/vda.qcow2" ] || { echo "LineageOS is not in $BASE" >&2; exit 1; }
  mkdir -p "$DATA"
  for d in vda vdb; do
    [ -f "$DATA/$d.qcow2" ] || "$QEMU_IMG" create -q -f qcow2 -F qcow2 -b "$BASE/$d.qcow2" "$DATA/$d.qcow2"
  done
else
  DATA="$DIR/$UTM/Data"
  [ -f "$DATA/vda.qcow2" ] || { echo "LineageOS is not installed in $DIR" >&2; exit 1; }
fi
[ -f "$DIR/vars.fd" ] || cp "$VARS_TEMPLATE" "$DIR/vars.fd"   # UEFI settings, the size the firmware expects
chmod u+w "$DIR/vars.fd"
if pgrep -f "$BIN -name lineage" >/dev/null; then   # one VM per disk: never remove a running VM's control sockets or start a second one
  echo "LineageOS is already running (pid $(pgrep -f "$BIN -name lineage" | head -1))" >&2; exit 2
fi
rm -f "$DIR/qmp.sock" "$DIR/monitor.sock"
ARGS=(-name lineage -machine "$MACHINE" -accel "$ACCEL" -cpu "$CPU" -m "$MEM" -smp "$CPUS"
  -drive "if=pflash,format=raw,readonly=on,file=$CODE"
  -drive "if=pflash,format=raw,file=$DIR/vars.fd"
  -drive "if=none,id=vda,format=qcow2,file=$DATA/vda.qcow2" -device virtio-blk-pci,drive=vda
  -drive "if=none,id=vdb,format=qcow2,file=$DATA/vdb.qcow2" -device virtio-blk-pci,drive=vdb
  -device "virtio-gpu-pci,xres=$WIDTH,yres=$HEIGHT" -display none
  -device virtio-net-pci,netdev=net0 -netdev "user,id=net0,hostfwd=tcp:127.0.0.1:$PORT-:5555"
  -device qemu-xhci -device usb-tablet -device usb-kbd -device virtio-rng-pci
  -serial "file:$DIR/serial.log"
  -monitor "unix:$DIR/monitor.sock,server,nowait" -qmp "unix:$DIR/qmp.sock,server,nowait")
if [ "${LINEAGE_DRY_RUN:-}" = 1 ]; then echo "$QEMU ${ARGS[*]}"; exit 0; fi   # tests: print the command instead of starting it
if [ "${1:-}" = "--foreground" ]; then
  exec "$QEMU" "${ARGS[@]}"
fi
nohup "$QEMU" "${ARGS[@]}" > "$DIR/qemu.log" 2>&1 &
echo $!
