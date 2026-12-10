"""scripts/server-check.sh: says plainly whether a Linux server can run the image with its phones, with fake /proc, /dev/kvm and docker."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "server-check.sh"


def fake_server(kvm: bool, hypervisor: str = "", cpus: int = 4, mem_gb: int = 16, flags: str = "vmx", docker_version: str = "29.4.0"):
    d = Path(tempfile.mkdtemp())
    (d / "proc").mkdir()
    (d / "proc" / "cpuinfo").write_text("".join(f"processor\t: {i}\nflags\t\t: fpu {flags} sse\n\n" for i in range(cpus)))
    (d / "proc" / "meminfo").write_text(f"MemTotal:       {mem_gb * 1024 * 1024} kB\n")
    if hypervisor:
        (d / "hyp").write_text(hypervisor + "\n")
    if kvm:
        (d / "kvm").write_text("")
    bin_ = d / "bin"
    bin_.mkdir()
    (bin_ / "docker").write_text(f"""#!/bin/sh
case "$1" in
  version) echo {docker_version} ;;
  compose) exit 0 ;;
  info) echo {d} ;;
esac
""")
    (bin_ / "docker").chmod(0o755)
    env = {"PATH": f"{bin_}:/usr/bin:/bin", "OS": "Linux", "ARCH": "x86_64", "PROC": str(d / "proc"), "DEV_KVM": str(d / "kvm"),
           "HYPERVISOR_FILE": str(d / "hyp"), "DF_PATH": "/", "MIN_DISK_GB": "1"}
    return env


def run(env: dict) -> tuple[int, str]:
    r = subprocess.run(["bash", str(SCRIPT)], capture_output=True, text=True, env=env, timeout=30)
    return r.returncode, r.stdout


class ServerCheck(unittest.TestCase):
    def test_an_aws_t2_is_refused_with_what_to_use_instead(self):
        code, out = run(fake_server(kvm=False, hypervisor="xen", flags=""))
        self.assertEqual(code, 1)
        self.assertIn("Xen virtual machine", out)
        self.assertIn("m8i", out)
        self.assertIn("NOT READY", out)

    def test_a_server_with_kvm_and_enough_of_everything_is_ready(self):
        env = fake_server(kvm=True)
        code, out = run(env)
        self.assertEqual(code, 0, out)
        self.assertIn("PASS  hardware virtualization", out)
        self.assertIn("READY", out)

    def test_too_little_memory_and_an_old_docker_are_failures(self):
        code, out = run(fake_server(kvm=True, mem_gb=4, docker_version="20.10.2"))
        self.assertEqual(code, 1)
        self.assertIn("FAIL  memory: 4 GB", out)
        self.assertIn("too old", out)

    def test_no_kvm_without_xen_explains_nested_virtualization(self):
        code, out = run(fake_server(kvm=False, flags=""))
        self.assertEqual(code, 1)
        self.assertIn("nested virtualization", out)
        self.assertIn("WARN  the CPU does not show vmx/svm", out)


if __name__ == "__main__":
    unittest.main()
