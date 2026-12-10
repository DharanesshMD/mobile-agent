"""LineageOS setup: pinned downloads are checked, the recovery is written into the VM disk offline, and the owner's guided part ends when adb answers."""
import hashlib
import os
import shutil
import struct
import subprocess
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from agent import lineagesetup as ls
from agent.lineagesetup import LineageInstaller, flash_partition, parse_gpt


def gpt_disk(parts: dict[str, tuple[int, int]], sectors: int) -> bytes:
    """A raw disk image with a protective MBR, a GPT header at LBA 1 and entries at LBA 2 (enough for parse_gpt and qemu)."""
    disk = bytearray(sectors * 512)
    hdr = bytearray(92)
    hdr[:8] = b"EFI PART"
    struct.pack_into("<QII", hdr, 72, 2, 128, 128)
    disk[512:512 + 92] = hdr
    for i, (name, (first, last)) in enumerate(parts.items()):
        e = bytearray(128)
        e[:16] = b"\x11" * 16  # any non-zero type GUID
        struct.pack_into("<QQ", e, 32, first, last)
        n = name.encode("utf-16-le")
        e[56:56 + len(n)] = n
        disk[1024 + i * 128: 1024 + (i + 1) * 128] = e
    return bytes(disk)


class Gpt(unittest.TestCase):
    def test_partitions_are_read_by_name(self):
        parts = parse_gpt(gpt_disk({"misc": (40, 47), "recovery": (48, 63)}, 64))
        self.assertEqual(parts, {"misc": (40 * 512, 8 * 512), "recovery": (48 * 512, 16 * 512)})

    def test_a_disk_without_gpt_is_refused(self):
        with self.assertRaises(ValueError):
            parse_gpt(bytes(4096))

    @unittest.skipUnless(shutil.which("qemu-img") and shutil.which("qemu-io"), "needs QEMU's tools")
    def test_an_image_is_written_into_its_partition_of_a_qcow2_disk_and_checked(self):
        tmp = Path(tempfile.mkdtemp())
        raw, disk, img = tmp / "d.raw", tmp / "d.qcow2", tmp / "rec.img"
        raw.write_bytes(gpt_disk({"boot": (40, 47), "recovery": (48, 63)}, 64))
        subprocess.run(["qemu-img", "convert", "-f", "raw", "-O", "qcow2", str(raw), str(disk)], check=True, capture_output=True)
        img.write_bytes(b"R" * 5000)  # not a whole number of sectors
        with mock.patch.object(ls, "qemu_tool", lambda n: shutil.which(n)):
            flash_partition(disk, "recovery", img)
            subprocess.run(["qemu-img", "convert", "-f", "qcow2", "-O", "raw", str(disk), str(tmp / "out.raw")], check=True, capture_output=True)
            out = (tmp / "out.raw").read_bytes()
            self.assertEqual(out[48 * 512: 48 * 512 + 5000], b"R" * 5000)
            self.assertEqual(out[40 * 512: 48 * 512], bytes(8 * 512))  # the partition before it is untouched
            with self.assertRaises(ValueError):
                flash_partition(disk, "vendor_boot", img)
            img.write_bytes(b"R" * 9000)  # bigger than the 16-sector partition
            with self.assertRaises(ValueError):
                flash_partition(disk, "recovery", img)


class Fingerprint(unittest.TestCase):
    def test_it_matches_what_android_shows(self):
        tmp = Path(tempfile.mkdtemp()) / "adbkey.pub"
        tmp.write_text("QUJD user@host\n")  # base64 of "ABC"
        d = hashlib.md5(b"ABC").hexdigest().upper()
        self.assertEqual(ls.adb_fingerprint(tmp), ":".join(d[i:i + 2] for i in range(0, 32, 2)))
        self.assertEqual(ls.adb_fingerprint(tmp.with_name("missing.pub")), "")


class FakeBackend:
    def __init__(self):
        self.started = 0

    def pids(self):
        return [1] if self.started else []

    def start(self):
        self.started += 1


class Adb:
    """adb as the setup sees it: 'device' after the first boot, a shell only once the owner allowed USB debugging."""
    def __init__(self, allowed_after=2):
        self.calls, self.shell_tries, self.allowed_after = [], 0, allowed_after

    def __call__(self, cmd, **kw):
        self.calls.append(cmd)
        r = mock.Mock(returncode=0, stdout="", stderr="")
        if cmd[1] == "connect":
            r.stdout = "connected"
        elif "get-state" in cmd:
            r.stdout = "device"
        elif cmd[4:6] == ["echo", "ready"]:
            self.shell_tries += 1
            r.stdout = "ready" if self.shell_tries > self.allowed_after else ""
            r.stderr = "" if self.shell_tries > self.allowed_after else "error: closed"
        return r


class Installer(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.saved, self.restarted = {}, []

    def make(self, **kw):
        inst = LineageInstaller(lambda k, v: self.saved.__setitem__(k, v), lambda: self.restarted.append(1), directory=self.dir,
                                backend=kw.pop("backend", FakeBackend()), sleep=lambda s: None, **kw)
        self.stopped = []
        inst._stop_emulator = lambda: self.stopped.append(1)  # never the real emulator of the computer running the tests
        return inst

    def vm_zip(self) -> bytes:
        tmp = self.dir / "src.zip"
        with zipfile.ZipFile(tmp, "w") as zf:
            zf.writestr(f"{ls.lineagevm.utm()}/Data/vda.qcow2", b"disk")
            zf.writestr(f"{ls.lineagevm.utm()}/Data/vdb.qcow2", b"data")
        data = tmp.read_bytes()
        tmp.unlink()
        return data

    def test_plain_lineage_downloads_checks_unpacks_boots_and_waits_for_the_owner(self):
        data = self.vm_zip()
        fetched = []

        def fetch(url, dest, progress):
            fetched.append(url)
            dest.write_bytes(data)
            progress(100)
        adb = Adb()
        inst = self.make(fetch=fetch, sh=adb)
        key = ls.vm_key()
        with mock.patch.dict(ls.RELEASE, {key: (ls.RELEASE[key][0], len(data), hashlib.sha256(data).hexdigest())}), \
                mock.patch.object(ls.lineagevm, "qemu_path", return_value="/opt/homebrew/bin/qemu-system-aarch64"):
            inst._work(google=False)
        self.assertEqual(fetched, [ls.RELEASE[key][0]])
        self.assertTrue((self.dir / "setup-done").exists())
        self.assertEqual(self.stopped, [1])  # the emulator is shut down: LineageOS is Phone after the restart
        self.assertTrue((self.dir / ls.lineagevm.utm() / "Data" / "vda.qcow2").exists())
        self.assertFalse(list((self.dir / "dl").glob("*.zip")))  # the 1.1 GB download is removed once unpacked
        self.assertEqual(inst.backend.started, 1)
        self.assertEqual(adb.shell_tries, 3)  # it waited for the owner's "Allow"
        self.assertEqual(self.saved, {"PHONE_BACKEND": "lineage"})
        self.assertEqual(self.restarted, [1])
        self.assertIn(["adb", "-s", "localhost:5575", "shell", "locksettings", "set-disabled", "true"], adb.calls)
        self.assertEqual(inst.state()["state"], "restarting")

    def test_a_download_that_does_not_match_its_checksum_is_deleted_and_nothing_is_booted(self):
        inst = self.make(fetch=lambda url, dest, p: dest.write_bytes(b"tampered"), sh=Adb())
        with mock.patch.object(ls.lineagevm, "qemu_path", return_value="/q"):
            inst._work(google=False)
        st = inst.state()
        self.assertEqual(st["state"], "failed")
        self.assertIn("checksum", st["error"])
        self.assertFalse(list((self.dir / "dl").glob("*")))
        self.assertEqual(inst.backend.started, 0)
        self.assertEqual(self.saved, {})

    def test_without_homebrew_it_says_how_to_get_qemu(self):
        inst = self.make(sh=Adb())
        with mock.patch.object(ls.lineagevm, "qemu_path", return_value=None), mock.patch("shutil.which", return_value=None):
            inst._work(google=False)
        self.assertIn("brew.sh", inst.state()["error"])

    def test_the_guided_part_shows_the_fingerprint_to_compare(self):
        (self.dir / ls.lineagevm.utm() / "Data").mkdir(parents=True)
        (self.dir / ls.lineagevm.utm() / "Data" / "vda.qcow2").write_bytes(b"x")
        seen = []
        inst = self.make(sh=Adb(allowed_after=1))
        orig = inst._set

        def spy(**kw):
            if kw.get("state") == "guided":
                seen.append(kw["guide"])
            orig(**kw)
        inst._set = spy
        with mock.patch.object(ls.lineagevm, "qemu_path", return_value="/q"), mock.patch.object(ls, "adb_fingerprint", return_value="AA:BB"):
            inst._work(google=False)
        self.assertTrue(any("AA:BB" in line for line in seen[0]))
        self.assertTrue(any("Skip anyway" in line for line in seen[0]))

    def test_the_owner_has_two_hours_then_it_stops_and_says_so(self):
        (self.dir / ls.lineagevm.utm() / "Data").mkdir(parents=True)
        (self.dir / ls.lineagevm.utm() / "Data" / "vda.qcow2").write_bytes(b"x")
        now = [0.0]
        inst = self.make(sh=Adb(allowed_after=10 ** 6), clock=lambda: now[0])
        inst.sleep = lambda s: now.__setitem__(0, now[0] + s)
        with mock.patch.object(ls.lineagevm, "qemu_path", return_value="/q"):
            inst._work(google=False)
        st = inst.state()
        self.assertEqual(st["state"], "failed")
        self.assertIn("finish the phone's setup", st["error"])
        self.assertEqual(self.saved, {})

    def test_google_apps_go_in_through_recovery_and_only_install_anyway_is_the_owners(self):
        inst = self.make(sh=Adb())
        keys, phases = [], []
        state = {"now": "device"}

        class Q:
            def key(self, k):
                keys.append(k)
                if keys[-3:] == ["down", "enter", "enter"]:
                    state["now"] = "sideload"

        class Proc:
            def __init__(self):
                self.polls, self.returncode = 0, None
                self.stdout = mock.Mock(read=lambda: "Total xfer: 1.00x")

            def poll(self):
                self.polls += 1
                if self.polls > 2:
                    self.returncode = 0
                    state["now"] = "device"
                return self.returncode
        popen_calls = []
        inst._qmp, inst.popen = Q(), lambda cmd, **kw: popen_calls.append(cmd) or Proc()
        inst._get_state = lambda: state["now"]
        orig = inst._adb

        def adb(*args, **kw):
            if args[:2] == ("reboot", "recovery"):
                state["now"] = "unauthorized"  # the debug recovery's adb, before sideload
            return orig(*args, **kw)
        inst._adb = adb
        orig_set = inst._set
        inst._set = lambda **kw: (phases.append(kw.get("phase")) if kw.get("state") == "guided" else None, orig_set(**kw))[1]
        inst._install_google(Path("/tmp/gapps.zip"))
        self.assertEqual(keys, ["down", "enter", "enter", "enter"])  # Apply update, Apply from ADB; then Reboot system now
        self.assertEqual(popen_calls, [["adb", "-s", "localhost:5575", "sideload", "/tmp/gapps.zip"]])
        self.assertEqual(phases, ["recovery"])
        self.assertIn(["adb", "-s", "localhost:5575", "shell", "tradeinmode", "evaluate"], inst.sh.calls)

    def test_the_x86_64_image_is_offered_without_google_apps(self):
        inst = self.make()
        with mock.patch.object(ls, "supported", return_value=True), mock.patch.object(ls.lineagevm, "arch", return_value="x86_64"):
            with self.assertRaises(ValueError) as e:
                inst.start(google=True)
            self.assertIn("only for ARM", str(e.exception))
            self.assertEqual(ls.vm_key(), "vm_x86_64")
            self.assertEqual(ls.lineagevm.utm(), "LineageOS_on_x86_64.utm")

    def test_a_linux_server_with_kvm_is_supported_and_one_without_is_not(self):
        with mock.patch.object(ls.sys, "platform", "linux"), mock.patch.object(ls.os.path, "exists", side_effect=lambda p: p == "/dev/kvm"):
            self.assertTrue(ls.supported())
        with mock.patch.object(ls.sys, "platform", "linux"), mock.patch.object(ls.os.path, "exists", return_value=False):
            self.assertFalse(ls.supported())

    def test_on_the_server_image_nothing_is_downloaded_and_the_finish_is_remembered(self):
        base = self.dir / "base"
        base.mkdir()
        (base / "vda.qcow2").write_bytes(b"x")
        adb = Adb()
        inst = self.make(sh=adb, fetch=lambda *a: self.fail("nothing is downloaded on the server image"))
        with mock.patch.dict(os.environ, {"LINEAGE_BASE": str(base)}), mock.patch.object(ls.lineagevm, "qemu_path", return_value="/usr/bin/qemu-system-x86_64"):
            self.assertTrue(ls.lineagevm.installed(self.dir))
            self.assertFalse(ls.lineagevm.set_up(self.dir))  # bundled, but the first-start screens are not done: not offered as Phone yet
            self.assertEqual(ls.gb(False), 0)
            inst._work(google=False)
            self.assertTrue(ls.lineagevm.set_up(self.dir))
        self.assertEqual(inst.backend.started, 1)
        self.assertEqual(self.saved, {"PHONE_BACKEND": "lineage"})

    def test_only_an_apple_silicon_mac_is_offered(self):
        inst = self.make()
        with mock.patch.object(ls, "supported", return_value=False):
            with self.assertRaises(ValueError):
                inst.start(google=True)



class Api(unittest.TestCase):
    def setUp(self):
        from test_chat import Spark, setup
        self.c, _, self.bot, self.app = setup(Spark())
        self.inst = self.app.state.lineage_installer

    def test_the_setup_state_describes_the_lineage_phone(self):
        ln = self.c.get("/api/setup").json()["lineage"]
        self.assertEqual(set(ln) >= {"supported", "installed", "version", "gb", "gb_plain", "active", "fingerprint", "install"}, True)
        self.assertEqual(ln["install"]["state"], "idle")
        if ln["google"]:  # Google apps exist for the arm64 image only
            self.assertGreater(ln["gb"], ln["gb_plain"])
        else:
            self.assertEqual(ln["gb"], ln["gb_plain"])

    def test_the_live_view_only_works_while_the_owner_has_a_part_to_do(self):
        self.assertEqual(self.c.get("/api/setup/lineage/screen").status_code, 409)
        self.assertEqual(self.c.post("/api/setup/lineage/input", json={"kind": "tap", "x": 1, "y": 2}).status_code, 409)
        taps, keys = [], []

        class Q:
            def screenshot(self):
                return b"\x89PNG\r\n\x1a\nfake"

            def tap(self, x, y):
                taps.append((x, y))

            def key(self, k):
                keys.append(k)
        self.inst._qmp = Q()
        self.inst._set(state="guided", phase="first-boot", guide=["Tap Start"])
        r = self.c.get("/api/setup/lineage/screen")
        self.assertEqual((r.status_code, r.headers["content-type"]), (200, "image/png"))
        self.assertEqual(self.c.post("/api/setup/lineage/input", json={"kind": "tap", "x": 360, "y": 1515}).status_code, 200)
        self.assertEqual(self.c.post("/api/setup/lineage/input", json={"kind": "key", "key": "enter"}).status_code, 200)
        self.assertEqual(self.c.post("/api/setup/lineage/input", json={"kind": "key", "key": "power"}).status_code, 400)
        self.assertEqual(self.c.post("/api/setup/lineage/input", json={"kind": "tap", "x": "left"}).status_code, 400)
        self.assertEqual((taps, keys), ([(360.0, 1515.0)], ["enter"]))

    def test_switching_phone_saves_the_choice_and_restarts_only_when_that_phone_exists(self):
        from agent import emulatorsetup, lineagevm
        from agent.lifecycle import EmulatorBackend
        before = os.environ.get("PHONE_BACKEND")
        self.addCleanup(lambda: os.environ.__setitem__("PHONE_BACKEND", before) if before is not None else os.environ.pop("PHONE_BACKEND", None))
        stopped = []
        with mock.patch.object(emulatorsetup, "restart_app") as restart, mock.patch.object(lineagevm, "installed", return_value=False), \
                mock.patch.object(EmulatorBackend, "available", return_value=True), mock.patch.object(lineagevm.LineageBackend, "pids", return_value=[7]), \
                mock.patch.object(lineagevm.LineageBackend, "stop", lambda self: stopped.append("lineage")):
            self.assertEqual(self.c.post("/api/setup/phone", json={"backend": "lineage"}).status_code, 400)
            self.assertEqual(self.c.post("/api/setup/phone", json={"backend": "cloud"}).status_code, 400)
            r = self.c.post("/api/setup/phone", json={"backend": "emulator"})
            self.assertEqual(r.json(), {"ok": True, "restarting": True})
            for _ in range(50):
                if restart.called:
                    break
                time.sleep(0.02)
            self.assertTrue(restart.called)
        self.assertEqual(stopped, ["lineage"])  # the phone no longer chosen was shut down first
        self.assertEqual(os.environ.get("PHONE_BACKEND"), "emulator")


class SavedChoice(unittest.TestCase):
    def test_the_phone_choice_survives_a_cold_start(self):
        from agent import setup as su
        path = Path(tempfile.mkdtemp()) / "settings.env"
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("PHONE_BACKEND", None)
            su._save(path, "PHONE_BACKEND", "emulator")
            os.environ.pop("PHONE_BACKEND")  # a new process: only the file remains
            su.load_saved(path)
            self.assertEqual(os.environ.get("PHONE_BACKEND"), "emulator")


if __name__ == "__main__":
    unittest.main()
