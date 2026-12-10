"""One-click LineageOS phone setup (Setup page): install QEMU, download and check the image, optionally add Google apps, boot it, and guide the owner
through the first-boot screens in a live view, then make it "Phone".

What is automatic: QEMU from Homebrew; the VM package and (with Google apps) the debug recovery and MindTheGapps, each checked against the SHA-256
pinned below; the debug recovery written into the VM disk before its first boot (qemu-io, no fastboot); a first boot; the way into recovery
(Android 17's trade-in "evaluate" shell, then `adb reboot recovery`); the recovery menu keys; the Google apps package sent with `adb sideload`.
What the owner does, in the live view (agent/qmp.py screenshots and touches, since adb is locked until setup is done): answer "Install anyway?"
in recovery, tap through the setup wizard (Google's terms are theirs to accept), turn on USB debugging and allow this computer. When adb answers,
the phone gets the phone density, no lock screen and no adb expiry, PHONE_BACKEND=lineage is saved and the app restarts.

On a Linux server (the server image, docs/server.md) the x86_64 image is already in the Docker image and nothing is downloaded or flashed: the setup
boots it and guides the owner through the same first-start screens. Google apps for Android 17 exist only for ARM, so there it is LineageOS alone.

Sources and trust (docs/lineage.md): the VM image and recovery are community builds of LineageOS (github.com/jqssun/android-lineage-qemu, GPL-3.0,
built in GitHub Actions); MindTheGapps is linked from the LineageOS wiki. Pinned files change only by editing RELEASE.
"""
import base64
import hashlib
import logging
import os
import platform
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from pathlib import Path
from typing import Callable

from agent import lineagevm
from agent.emulatorsetup import download, run_streaming

log = logging.getLogger("agent.lineagesetup")

JQ = "https://github.com/jqssun/android-lineage-qemu/releases/download/v2026.11.29/"
MTG = "https://github.com/MindTheGapps/17.0.0-arm64/releases/download/MindTheGapps-17.0.0-arm64-20261127_104311/"
RELEASE = {  # name: (url, bytes, sha256)
    "vm": (JQ + "UTM-VM-lineage-24.0-20261129-jqssun-virtio_arm64only.zip", 1122574226, "a3f70a6fb2b354fe15a18daeaaeae55617d0436c5e4a1e40b710adf51fcc2480"),
    "vm_x86_64": (JQ + "UTM-VM-lineage-24.0-20261129-jqssun-virtio_x86_64.zip", 1204068903, "bb0450881e04fce211a26508009a997d0b6cefed7ac28cca17356f933798f398"),  # also pinned in the Dockerfile
    "recovery": (JQ + "recovery_arm64only-userdebug.img", 63983616, "61018ed96d6358a7dc2b5d58fd5de6dd0b79411b7602bbefff1341dfaef010f2"),
    "gapps": (MTG + "MindTheGapps-17.0.0-arm64-20261127_104311.zip", 544284491, "3e4cbb79d9b5caf74ebbbfaacf2097a59c48ad9432eaeff4c879842fda3bbd75"),
}
VERSION = "LineageOS 24.0 (Android 17)"
BOOT_WAIT_S = 20 * 60  # a first boot on a busy Mac took 7 minutes
OWNER_WAIT_S = 2 * 3600  # the guided screens: every waiting state has a timeout


def supported() -> bool:
    """Apple Silicon Mac (Apple's hardware virtualization), or Linux with KVM (the server image): both run the image at full speed."""
    if sys.platform == "darwin":
        return platform.machine() == "arm64"
    return sys.platform.startswith("linux") and os.path.exists("/dev/kvm")


def google_ok() -> bool:
    """MindTheGapps publishes Android 17 Google apps for ARM only: no Play Store on the x86_64 image."""
    return lineagevm.arch() == "arm64"


def vm_key() -> str:
    return "vm_x86_64" if lineagevm.arch() == "x86_64" else "vm"


def gb(google: bool) -> float:
    """Download size: nothing for an image that is already here (the server image), plus Google apps where they exist."""
    vm = 0 if lineagevm.installed() else RELEASE[vm_key()][1]
    return round((vm + (RELEASE["recovery"][1] + RELEASE["gapps"][1] if google and google_ok() else 0)) / 1e9, 1)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def adb_fingerprint(pub: Path | None = None) -> str:
    """The fingerprint Android shows in "Allow USB debugging?", for this computer's adb key: the owner compares it before allowing."""
    try:
        key = (pub or Path.home() / ".android" / "adbkey.pub").read_text().split()[0]
        d = hashlib.md5(base64.b64decode(key)).hexdigest().upper()
        return ":".join(d[i:i + 2] for i in range(0, 32, 2))
    except (OSError, IndexError, ValueError):
        return ""


def parse_gpt(head: bytes) -> dict[str, tuple[int, int]]:
    """{partition name: (byte offset, byte size)} from the first sectors of a disk (protective MBR, GPT header, entries)."""
    hdr = head[512:1024]
    if hdr[:8] != b"EFI PART":
        raise ValueError("no GPT partition table on the VM disk")
    lba, count, size = struct.unpack_from("<QII", hdr, 72)
    out = {}
    for i in range(count):
        e = head[lba * 512 + i * size: lba * 512 + (i + 1) * size]
        if len(e) < 128 or e[:16] == b"\0" * 16:
            continue
        first, last = struct.unpack_from("<QQ", e, 32)
        out[e[56:128].decode("utf-16-le").rstrip("\0")] = (first * 512, (last - first + 1) * 512)
    return out


def qemu_tool(name: str) -> str:
    q = lineagevm.qemu_path() or ""
    return str(Path(q).with_name(name)) if q else name


def flash_partition(disk: Path, name: str, image: Path, run=subprocess.run) -> None:
    """Write an image into one partition of the (stopped) VM disk, then read it back and compare."""
    with tempfile.TemporaryDirectory() as tmp:
        head = Path(tmp) / "head.bin"
        run([qemu_tool("qemu-img"), "dd", "-f", "qcow2", "-O", "raw", f"if={disk}", f"of={head}", "bs=512", "count=34"], check=True, capture_output=True, timeout=120)
        parts = parse_gpt(head.read_bytes())
        if name not in parts:
            raise ValueError(f"the VM disk has no {name} partition")
        off, size = parts[name]
        n = image.stat().st_size
        if n > size or off % 512:
            raise ValueError(f"the {name} image does not fit its partition")
        run([qemu_tool("qemu-io"), "-f", "qcow2", "-c", f"write -s {image} {off} {n}", str(disk)], check=True, capture_output=True, timeout=300)
        back = Path(tmp) / "back.img"
        run([qemu_tool("qemu-img"), "dd", "-f", "qcow2", "-O", "raw", f"if={disk}", f"of={back}", "bs=512", f"skip={off // 512}", f"count={off // 512 + -(-n // 512)}"],  # qemu-img dd counts from the start of the disk, skip included
            check=True, capture_output=True, timeout=300)
        if hashlib.sha256(back.read_bytes()[:n]).hexdigest() != sha256(image):
            raise ValueError(f"writing the {name} partition did not stick")


GUIDE_RECOVERY = ["The phone shows \"Signature verification failed. Install anyway?\". Google apps are not signed by LineageOS; you chose to add them.",
                  "Press Down, then Enter, to choose Yes. The rest happens by itself."]
GUIDE_GOOGLE = ["Tap Start. If \"Low battery\" appears, tap OK: this phone has no battery.",
                "Copy apps & data: Don't copy. Sign in: Skip, then Skip (you can sign in later).",
                "Set a PIN: Skip, then Skip anyway (a lock screen would stop the agent).",
                "Google services: switch off what you do not want, then Accept (this accepts Google's terms for this phone).",
                "Restore: Skip. LineageOS features and theme: Next. Navigation: Finish. Swipe up to go home."]
GUIDE_PLAIN = ["Tap Start, pick a language, then Next on the date page. Restore: Skip.",
               "Location and diagnostics: switch off what you do not want, then Next.",
               "Screen lock: Not now, then Skip anyway (a lock screen would stop the agent).",
               "Theme: Next. Navigation: Finish. Swipe up to go home."]
GUIDE_ADB = ["Settings, About phone: tap Build number 7 times.",
             "Settings, System, Developer options: switch on USB debugging, then OK.",
             "\"Allow USB debugging?\": check the fingerprint is {fp}, tick \"Always allow from this computer\", then Allow."]


class LineageInstaller:
    def __init__(self, save: Callable[[str, str], None], restart: Callable[[], None], *, directory: Path | None = None, fetch=download, run=run_streaming,
                 sh=subprocess.run, popen=subprocess.Popen, backend=None, qmp=None, sleep=time.sleep, clock=time.time, adb: str = "adb"):
        self.save, self.restart, self.fetch, self.run, self.sh, self.popen, self.sleep, self.clock = save, restart, fetch, run, sh, popen, sleep, clock
        self.dir = directory or lineagevm.DIR
        self.backend = backend or lineagevm.LineageBackend(directory=self.dir)
        self.serial, self.adb_bin = lineagevm.SERIAL, adb
        self._qmp = qmp
        self.lock = threading.Lock()
        self.s = {"state": "idle", "step": "", "pct": 0, "message": "", "error": "", "phase": "", "guide": [], "google": True}

    # --- state ---------------------------------------------------------------------------------------------------------------------------------
    def state(self) -> dict:
        with self.lock:
            return dict(self.s)

    def _set(self, **kw) -> None:
        with self.lock:
            self.s.update(kw)

    def qmp(self):
        if self._qmp is None:
            from agent.qmp import Qmp
            self._qmp = Qmp(str(self.dir / "qmp.sock"))
        return self._qmp

    def start(self, google: bool) -> dict:
        if not supported():
            raise ValueError("The LineageOS phone needs an Apple Silicon Mac, or a Linux server with hardware virtualization (/dev/kvm; see docs/server.md).")
        if google and not google_ok():
            raise ValueError("Google apps for Android 17 exist only for ARM, and this computer runs the x86_64 image: set it up without Google apps.")
        with self.lock:
            if self.s["state"] in ("running", "guided", "restarting"):
                return dict(self.s)
            self.s = {"state": "running", "step": "Starting", "pct": 0, "message": "", "error": "", "phase": "", "guide": [], "google": bool(google)}
        threading.Thread(target=self._work, args=(bool(google),), daemon=True, name="lineage-setup").start()
        return self.state()

    # --- adb -------------------------------------------------------------------------------------------------------------------------------------
    def _adb(self, *args: str, timeout: float = 15) -> tuple[int, str]:
        try:
            r = self.sh([self.adb_bin, "-s", self.serial, *args], capture_output=True, text=True, timeout=timeout)
            return r.returncode, ((r.stdout or "") + (r.stderr or "")).strip()
        except (subprocess.TimeoutExpired, OSError) as e:
            return 1, type(e).__name__

    def _connect(self) -> None:
        try:
            self.sh([self.adb_bin, "connect", self.serial], capture_output=True, text=True, timeout=8)
        except (subprocess.TimeoutExpired, OSError):
            pass

    def _get_state(self) -> str:
        self._connect()
        out = self._adb("get-state", timeout=8)[1]
        return out.splitlines()[-1].strip() if out else ""

    def _wait(self, ok: Callable[[], bool], seconds: float, what: str, every: float = 4) -> None:
        end = self.clock() + seconds
        while self.clock() < end:
            if ok():
                return
            self.sleep(every)
        raise RuntimeError(f"timed out waiting for {what}")

    # --- the work ---------------------------------------------------------------------------------------------------------------------------------
    def _get(self, key: str) -> Path:
        url, size, digest = RELEASE[key]
        dest = self.dir / "dl" / url.rsplit("/", 1)[1]
        dest.parent.mkdir(parents=True, exist_ok=True)
        if not (dest.exists() and dest.stat().st_size == size and sha256(dest) == digest):
            self._set(step=f"Downloading {dest.name} ({size / 1e6:.0f} MB)", pct=0, message="")
            self.fetch(url, dest, lambda p: self._set(pct=p))
            self._set(step=f"Checking {dest.name}", pct=100)
            if dest.stat().st_size != size or sha256(dest) != digest:
                dest.unlink(missing_ok=True)
                raise RuntimeError(f"{dest.name} did not match its published checksum, so it was deleted. Try again later.")
        return dest

    def _work(self, google: bool) -> None:
        try:
            if not lineagevm.qemu_path():
                if sys.platform != "darwin":
                    raise RuntimeError("QEMU is not installed. Use the server image (docs/server.md), or: sudo apt install qemu-system-x86 qemu-utils ovmf")
                if not shutil.which("brew"):
                    raise RuntimeError("QEMU is needed and is installed with Homebrew, which this Mac does not have. Install Homebrew from brew.sh, then try again.")
                self._set(step="Installing QEMU with Homebrew (about 730 MB)", pct=0)
                if self.run(["brew", "install", "qemu"], lambda p, t: self._set(message=t[:140])) != 0 or not lineagevm.qemu_path():
                    raise RuntimeError("Homebrew could not install QEMU (see its message above).")
            if not lineagevm.installed(self.dir):
                z = self._get(vm_key())
                self._set(step=f"Unpacking {VERSION}", pct=0, message="")
                with zipfile.ZipFile(z) as zf:
                    zf.extractall(self.dir)
                z.unlink(missing_ok=True)  # 1.1 GB the phone does not need any more
            disk = self.dir / lineagevm.utm() / "Data" / "vda.qcow2"
            if google:
                recovery, gapps = self._get("recovery"), self._get("gapps")
                if self.backend.pids():
                    raise RuntimeError("The LineageOS phone is running; stop it first (Setup, switch Phone to the emulator) and try again.")
                self._set(step="Adding a recovery that can install Google apps", pct=0, message="")
                flash_partition(disk, "recovery", recovery, run=self.sh)
            self._set(step="Starting the phone for the first time (can take 5 minutes or more)", pct=0, message="")
            if not self.backend.pids():
                self.backend.start()
            self._wait(lambda: self._get_state() in ("device", "unauthorized"), BOOT_WAIT_S, "the first boot")
            if google:
                self._install_google(gapps)
            self._guided("first-boot", (GUIDE_GOOGLE if google else GUIDE_PLAIN) + [g.format(fp=adb_fingerprint() or "the one on this page") for g in GUIDE_ADB])
            self._set(state="running", step="Finishing", phase="", guide=[], message="")
            for args in (("settings", "put", "global", "adb_allowed_connection_time", "0"), ("wm", "density", "320"), ("locksettings", "set-disabled", "true")):
                self._adb("shell", *args)
            (self.dir / lineagevm.SETUP_DONE).write_text(time.strftime("%Y-%m-%d %H:%M:%S\n"))
            self.save("PHONE_BACKEND", "lineage")
            self._stop_emulator()
            self._set(state="restarting", step="Restarting the app with LineageOS as Phone", pct=100)
            log.info("LineageOS phone set up (google=%s); restarting", google)
            self.restart()
        except Exception as e:
            log.warning("LineageOS setup failed: %s", e)
            self._set(state="failed", error=str(e) or type(e).__name__, phase="", guide=[])

    def _stop_emulator(self) -> None:
        """The emulator is no longer Phone after the restart: shut it down, or it keeps 2.5 GB of memory for nothing."""
        from agent.lifecycle import EmulatorBackend
        try:
            em = EmulatorBackend(["adb", "-s", "emulator-5554"])
            if em.pids():
                self._set(step="Shutting down the Android emulator")
                em.stop()
        except Exception as e:
            log.warning("could not stop the emulator (%s); restarting anyway", type(e).__name__)

    def _install_google(self, gapps: Path) -> None:
        """Into recovery through the trade-in shell, then the menu keys and adb sideload. Only "Install anyway?" is the owner's."""
        self._set(step="Opening recovery to add Google apps", message="")
        self._adb("shell", "tradeinmode", "evaluate", timeout=30)  # Android 17 locks adb until setup is done; this one-off shell is wiped with the setup data
        self.sleep(4)
        self._connect()
        self._adb("reboot", "recovery", timeout=20)
        self.sleep(20)
        self._wait(lambda: self._get_state() in ("recovery", "unauthorized"), 600, "recovery")
        for attempt in range(3):
            self.sleep(6)
            for k in ("down", "enter", "enter"):  # Apply update, Apply from ADB
                self.qmp().key(k)
                self.sleep(1.5)
            try:
                self._wait(lambda: self._get_state() == "sideload", 40, "sideload mode")
                break
            except RuntimeError:
                if attempt == 2:
                    raise RuntimeError("recovery did not open \"Apply from ADB\"")
                self.qmp().key("back")
        self._set(step="Sending Google apps to the phone", message="")
        proc = self.popen([self.adb_bin, "-s", self.serial, "sideload", str(gapps)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self._guided_while(proc, GUIDE_RECOVERY)
        out = proc.stdout.read() if proc.stdout else ""
        if proc.returncode != 0 and "Total xfer" not in out:
            raise RuntimeError("Google apps were not installed (recovery said no). Start the setup again and choose Yes at \"Install anyway?\".")
        self._set(state="running", phase="", guide=[], step="Restarting the phone with Google apps")
        self.sleep(5)
        self.qmp().key("enter")  # "Reboot system now" is highlighted after an install
        self.sleep(20)
        self._wait(lambda: self._get_state() in ("device", "unauthorized"), BOOT_WAIT_S, "the phone after adding Google apps")

    def _guided_while(self, proc, guide: list[str]) -> None:
        self._set(state="guided", phase="recovery", guide=guide, step="Your turn on the phone screen below")
        end = self.clock() + OWNER_WAIT_S
        while proc.poll() is None:
            if self.clock() > end:
                proc.kill()
                raise RuntimeError("No answer on the phone screen in time; start the setup again.")
            self.sleep(2)

    def _guided(self, phase: str, guide: list[str]) -> None:
        """Wait until adb answers with a real shell: the owner finished the setup wizard and allowed USB debugging."""
        self._set(state="guided", phase=phase, guide=guide, step="Your turn on the phone screen below")

        def ready() -> bool:
            self._connect()  # each try makes the phone ask "Allow USB debugging?" once it is switched on
            return self._adb("shell", "echo", "ready", timeout=8)[1].endswith("ready")
        self._wait(ready, OWNER_WAIT_S, "you to finish the phone's setup", every=5)
