"""The LineageOS VM backend: finds its own QEMU process, freezes and wakes it, re-makes the TCP adb link, and shuts Android down before the VM."""
import os
import shutil
import signal
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from agent import lineagevm
from agent.lineagevm import LineageBackend


class Result:
    def __init__(self, stdout="", stderr=""):
        self.stdout, self.stderr = stdout, stderr


class Process(unittest.TestCase):
    def test_pids_match_the_vm_but_never_a_shell_that_only_mentions_it_or_the_emulator(self):
        b = LineageBackend(name="lintest9")  # not the real VM's name: one may be running on this computer
        real = subprocess.Popen(["bash", "-c", 'exec -a "qemu-system-aarch64 -name lintest9 -machine virt" sleep 8'])
        real_x86 = subprocess.Popen(["bash", "-c", 'exec -a "/usr/bin/qemu-system-x86_64 -name lintest9 -machine q35" sleep 8'])
        emulator = subprocess.Popen(["bash", "-c", 'exec -a "qemu-system-aarch64-headless -avd lintest9" sleep 8'])
        decoy = subprocess.Popen(["bash", "-c", "sleep 8 # qemu-system-aarch64 -name lintest9"])
        try:
            time.sleep(0.5)
            self.assertEqual(sorted(b.pids()), sorted([real.pid, real_x86.pid]))
        finally:
            for p in (real, real_x86, emulator, decoy):
                p.kill()
                p.wait()

    def test_sleep_freezes_only_the_vm_and_wake_waits_for_android(self):
        b = LineageBackend()
        sent = []
        with mock.patch.object(b, "pids", return_value=[7]), mock.patch.object(b, "_adb", side_effect=lambda *a, **k: "Physical size: 720x1600" if "wm" in a else "1"), \
                mock.patch.object(b, "connect"), mock.patch("os.kill", lambda p, s: sent.append((p, s))), mock.patch("time.sleep"):
            b.pause()
            self.assertTrue(b.resume())
        self.assertEqual(sent, [(7, signal.SIGSTOP), (7, signal.SIGCONT)])  # no network helper to freeze with it

    def test_stop_shuts_android_down_first_and_forces_only_a_vm_that_hangs(self):
        b = LineageBackend()
        calls, sent = [], []
        with mock.patch.object(b, "_adb", side_effect=lambda *a, **k: calls.append(a) or ""), mock.patch.object(b, "pids", side_effect=[[7], []]), \
                mock.patch("os.kill", lambda p, s: sent.append((p, s))), mock.patch("time.sleep"):
            b.stop()
        self.assertEqual(calls, [("shell", "reboot", "-p")])
        self.assertEqual(sent, [(7, signal.SIGCONT)])  # it went down by itself: nothing forced
        sent.clear()
        with mock.patch.object(b, "_adb", return_value=""), mock.patch.object(b, "pids", return_value=[7]), \
                mock.patch("os.kill", lambda p, s: sent.append((p, s))), mock.patch("time.sleep"):
            b.stop()
        self.assertEqual([s for _, s in sent], [signal.SIGCONT, signal.SIGTERM, signal.SIGKILL])


class Boot(unittest.TestCase):
    def test_after_a_boot_the_swipe_lock_screen_is_switched_off_and_dismissed(self):
        b = LineageBackend()
        calls = []
        with mock.patch.object(b, "_adb", side_effect=lambda *a, **k: calls.append(a) or ""):
            b.after_boot()
        self.assertEqual(calls, [("shell", "locksettings", "set-disabled", "true"), ("shell", "wm", "dismiss-keyguard")])


class Adb(unittest.TestCase):
    def test_a_dropped_tcp_link_is_connected_again_and_the_command_retried_once(self):
        b = LineageBackend(adb=["adb", "-s", "localhost:5575"])
        runs = []

        def run(cmd, **kw):
            runs.append(cmd)
            if cmd[1] == "connect":
                return Result("connected to localhost:5575")
            return Result(stderr="error: device 'localhost:5575' not found") if len([c for c in runs if c[1] != "connect"]) == 1 else Result("1\n")

        with mock.patch("subprocess.run", run):
            self.assertEqual(b._adb("shell", "getprop", "sys.boot_completed"), "1")
        self.assertEqual([c[1] for c in runs], ["-s", "connect", "-s"])
        self.assertEqual(runs[1], ["adb", "connect", "localhost:5575"])

    def test_a_working_link_is_not_reconnected(self):
        b = LineageBackend(adb=["adb", "-s", "localhost:5575"])
        with mock.patch("subprocess.run", return_value=Result("ok")) as run:
            self.assertEqual(b._adb("shell", "echo", "ok"), "ok")
        self.assertEqual(run.call_count, 1)


class Choice(unittest.TestCase):
    def test_lineageos_is_phone_when_installed_unless_the_owner_chose_the_emulator(self):
        from agent.service import phone_backend
        self.assertEqual(phone_backend(None, lineage_ok=True, emulator_ok=True), "lineage")
        self.assertEqual(phone_backend("", lineage_ok=False, emulator_ok=True), "emulator")
        self.assertEqual(phone_backend("emulator", lineage_ok=True, emulator_ok=True), "emulator")
        self.assertEqual(phone_backend(" LineAge ", lineage_ok=True, emulator_ok=True), "lineage")

    def test_a_choice_that_is_not_installed_falls_back_to_the_other(self):
        from agent.service import phone_backend
        self.assertEqual(phone_backend("lineage", lineage_ok=False, emulator_ok=True), "emulator")
        self.assertEqual(phone_backend("emulator", lineage_ok=True, emulator_ok=False), "lineage")
        self.assertEqual(phone_backend("emulator", lineage_ok=False, emulator_ok=False), "emulator")  # nothing installed: today's behaviour

    def test_the_lineage_address_can_never_be_added_as_an_extra_phone(self):
        from agent.adbphones import parse_adb_phones
        phones, problems = parse_adb_phones("spare=localhost:5575")
        self.assertEqual(phones, {})
        self.assertIn("clashes with Phone", problems[0])


class Install(unittest.TestCase):
    def test_installed_only_when_the_vm_disk_is_there(self):
        d = Path(tempfile.mkdtemp())
        self.assertFalse(lineagevm.installed(d))
        (d / "LineageOS_on_arm64.utm" / "Data").mkdir(parents=True)
        (d / "LineageOS_on_arm64.utm" / "Data" / "vda.qcow2").write_bytes(b"x")
        self.assertTrue(lineagevm.installed(d))

    def test_the_server_image_reads_its_bundled_disks_and_needs_the_first_start_done(self):
        d, base = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp())
        with mock.patch.dict("os.environ", {"LINEAGE_BASE": str(base)}):
            self.assertFalse(lineagevm.installed(d))
            (base / "vda.qcow2").write_bytes(b"x")
            self.assertTrue(lineagevm.installed(d))
            self.assertFalse(lineagevm.set_up(d))
            (d / lineagevm.SETUP_DONE).write_text("done")
            self.assertTrue(lineagevm.set_up(d))

    def test_the_qemu_for_this_cpu_is_used(self):
        with mock.patch("platform.machine", return_value="x86_64"):
            self.assertEqual(lineagevm.qemu_binary(), "qemu-system-x86_64")
        with mock.patch("platform.machine", return_value="arm64"):
            self.assertEqual(lineagevm.qemu_binary(), "qemu-system-aarch64")

    def test_the_vm_starts_from_the_script_in_the_foreground_with_its_folder_and_port(self):
        d = Path(tempfile.mkdtemp())
        b = LineageBackend(directory=d, log=d / "vm.log")
        with mock.patch("subprocess.Popen") as popen:
            b.start()
        cmd, kw = popen.call_args[0][0], popen.call_args[1]
        self.assertEqual(cmd[-1], "--foreground")
        self.assertTrue(cmd[1].endswith("scripts/lineage-vm.sh"))
        self.assertEqual(kw["env"]["LINEAGE_DIR"], str(d))
        self.assertTrue(kw["start_new_session"])


@unittest.skipUnless(shutil.which("qemu-system-x86_64") and shutil.which("qemu-img"), "needs QEMU for x86_64")
class Script(unittest.TestCase):
    """scripts/lineage-vm.sh on the server layout, without starting anything (LINEAGE_DRY_RUN prints the QEMU command)."""
    def run_script(self, **env):
        base, d = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp())
        for disk, size in (("vda", "64M"), ("vdb", "16M")):
            subprocess.run(["qemu-img", "create", "-q", "-f", "qcow2", str(base / f"{disk}.qcow2"), size], check=True)
        r = subprocess.run(["bash", str(lineagevm.ROOT / "scripts" / "lineage-vm.sh")], capture_output=True, text=True, timeout=30,
                           env={**os.environ, "LINEAGE_ARCH": "x86_64", "LINEAGE_BASE": str(base), "LINEAGE_DIR": str(d), "LINEAGE_DRY_RUN": "1", **env})
        return r, base, d

    def test_the_x86_64_server_vm_uses_q35_uefi_and_thin_overlays_on_the_bundled_disks(self):
        r, base, d = self.run_script(LINEAGE_ACCEL="tcg")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("qemu-system-x86_64 -name lineage -machine q35 -accel tcg", r.stdout)
        self.assertIn(f"file={d}/disks/vda.qcow2", r.stdout)
        self.assertIn("if=pflash,format=raw,readonly=on", r.stdout)
        info = subprocess.run(["qemu-img", "info", str(d / "disks" / "vda.qcow2")], capture_output=True, text=True).stdout
        self.assertIn(f"backing file: {base}/vda.qcow2", info)  # the 2.4 GB image is not copied into the data volume
        self.assertTrue((d / "vars.fd").exists())

    def test_without_kvm_it_refuses_and_says_why(self):
        if os.access("/dev/kvm", os.R_OK | os.W_OK):
            self.skipTest("this computer has KVM")
        r, _, _ = self.run_script(LINEAGE_ACCEL="kvm")
        self.assertEqual(r.returncode, 3)
        self.assertIn("No usable /dev/kvm", r.stderr)
        self.assertIn("docs/server.md", r.stderr)


if __name__ == "__main__":
    unittest.main()
