"""The LineageOS phone: a QEMU virtual machine (hardware virtualization: Apple's hvf on a Mac, KVM on Linux; no window) that can stand in for the
Android emulator as "Phone".

Same power model as the emulator (agent/lifecycle.py): sleep freezes the QEMU process (SIGSTOP), wake unfreezes it, stop shuts Android down and
then the process, boot runs scripts/lineage-vm.sh. The differences from the emulator: adb reaches it over TCP (localhost:LINEAGE_ADB_PORT), so the
link is re-made after a boot or a freeze instead of appearing by itself; there is no emulator console (`adb emu`) and no network helper process.
The image comes from data/lineage/ (set up once by agent/lineagesetup.py), or in the server image from LINEAGE_BASE (read-only disks baked into the
image; the phone writes to overlays in data/lineage/disks). See docs/lineage.md and docs/server.md for where it comes from and how it is trusted.
"""
import os
import platform
import re
import shutil
import signal
import subprocess
import time
from pathlib import Path

from agent.lifecycle import ROOT, EmulatorBackend

PORT = int(os.environ.get("LINEAGE_ADB_PORT", "5575"))
SERIAL = f"localhost:{PORT}"
DIR = Path(os.environ.get("LINEAGE_DIR") or ROOT / "data" / "lineage")
NAME = "lineage"  # QEMU's -name: how the process is found


SETUP_DONE = "setup-done"  # written when the owner finished the first-start screens (server image: the bundled disks start unset)


def arch() -> str:
    return "x86_64" if platform.machine().lower() in ("x86_64", "amd64") else "arm64"


def base() -> Path | None:
    """The server image's read-only disks (LINEAGE_BASE), else None (the Mac: the unpacked release in DIR)."""
    b = os.environ.get("LINEAGE_BASE", "").strip()
    return Path(b) if b else None


def utm() -> str:
    return f"LineageOS_on_{arch()}.utm"


def installed(directory: Path | None = None) -> bool:
    """Is a LineageOS VM image on this computer (nothing is started)? It may still need its first-start screens: see set_up()."""
    b = base()
    if b:
        return (b / "vda.qcow2").exists()
    return ((directory or DIR) / utm() / "Data" / "vda.qcow2").exists()


def set_up(directory: Path | None = None) -> bool:
    """Ready to be "Phone": installed, and its first start done. On a Mac the setup only unpacks the image as part of the guided setup, so an image there
    counts; the server image ships the disks unset, so there the setup leaves a mark when the owner has finished."""
    if not installed(directory):
        return False
    return base() is None or ((directory or DIR) / SETUP_DONE).exists()


def qemu_binary() -> str:
    return "qemu-system-x86_64" if arch() == "x86_64" else "qemu-system-aarch64"


def qemu_path() -> str | None:
    name = qemu_binary()
    for p in (os.environ.get("QEMU"), shutil.which(name), f"/opt/homebrew/bin/{name}", f"/usr/local/bin/{name}", f"/usr/bin/{name}"):
        if p and Path(p).exists():
            return p
    return None


class LineageBackend(EmulatorBackend):
    def __init__(self, adb: list[str] | None = None, script: Path | None = None, log: Path | None = None, directory: Path | None = None, name: str = NAME):
        super().__init__(adb or ["adb", "-s", SERIAL], avd=name, script=script or ROOT / "scripts" / "lineage-vm.sh", log=log or ROOT / "data" / "lineage.log")
        self.dir, self.name = directory or DIR, name

    @staticmethod
    def available(avd: str = NAME) -> bool:
        return set_up() and qemu_path() is not None and (ROOT / "scripts" / "lineage-vm.sh").exists()

    def _adb(self, *args: str, timeout: float = 8) -> str:
        """Like the emulator's, but a TCP adb link that dropped (after a boot or a freeze) is connected again and the command tried once more."""
        for attempt in range(2):
            try:
                out = subprocess.run([*self.adb, *args], capture_output=True, text=True, timeout=timeout)
            except (subprocess.TimeoutExpired, OSError):
                return ""
            if attempt == 0 and re.search(r"not found|offline|no devices|unauthorized|closed", out.stderr or "", re.I):
                self.connect()
                continue
            return out.stdout.strip()
        return ""

    def connect(self) -> None:
        serial = self.adb[self.adb.index("-s") + 1] if "-s" in self.adb else SERIAL
        try:
            subprocess.run([self.adb[0], "connect", serial], capture_output=True, text=True, timeout=6)
        except (subprocess.TimeoutExpired, OSError):
            pass

    def pids(self) -> list[int]:
        # Anchored at the start of the command line, like the emulator's: a shell that merely mentions the VM never matches.
        out = subprocess.run(["pgrep", "-f", rf"^[^ ]*qemu-system-(aarch64|x86_64) -name {re.escape(self.name)}( |$)"], capture_output=True, text=True).stdout
        return [int(p) for p in out.split()]

    @staticmethod
    def netsim_pids() -> list[int]:
        return []  # no network helper process: QEMU's own user-mode network lives inside its process

    def kick_network(self) -> None:
        """The VM's network is an ethernet port, not Wi-Fi: airplane mode off and on makes apps drop their dead connections after a long freeze."""
        self._adb("shell", "cmd", "connectivity", "airplane-mode", "enable", timeout=6)
        self._adb("shell", "cmd", "connectivity", "airplane-mode", "disable", timeout=6)

    def stop(self) -> None:
        for pid in self.pids():
            os.kill(pid, signal.SIGCONT)  # a frozen process cannot shut down
        self._adb("shell", "reboot", "-p", timeout=8)  # Android shuts down cleanly and QEMU exits with it
        for _ in range(60):
            if not self.pids():
                return
            time.sleep(0.5)
        for pid in self.pids():
            os.kill(pid, signal.SIGTERM)
        for _ in range(10):
            if not self.pids():
                return
            time.sleep(0.5)
        for pid in self.pids():
            os.kill(pid, signal.SIGKILL)

    def start(self) -> None:
        self.log.parent.mkdir(parents=True, exist_ok=True)
        with open(self.log, "ab") as out:
            subprocess.Popen(["/bin/bash", str(self.script), "--foreground"], stdout=out, stderr=out, stdin=subprocess.DEVNULL, start_new_session=True,
                             env={**os.environ, "LINEAGE_DIR": str(self.dir), "LINEAGE_ADB_PORT": str(PORT)})

    def after_boot(self) -> None:
        """There is no PIN on this phone, only the swipe lock screen, which would stop every task: switch it off (it stays off) and dismiss it now."""
        self._adb("shell", "locksettings", "set-disabled", "true", timeout=8)
        self._adb("shell", "wm", "dismiss-keyguard", timeout=6)

    def booted(self) -> bool:
        self.connect()  # cheap when already connected; needed after a boot, when nothing connects by itself
        return super().booted()
