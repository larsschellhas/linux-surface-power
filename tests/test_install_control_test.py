"""scripts/install-control-test.sh (docs/control-test.md) on a fake root: what is installed, what is refused, what is removed.
Every system tool the script could reach is replaced by a stand-in on PATH."""
import os
import shutil
import stat
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.join(HERE, "..")

# `python3 -m venv ... DIR` makes a venv whose pip does nothing; every call of the other tools is only recorded.
STUBS = {
    "systemctl": 'echo "systemctl $*" >> "$CALLS"\ncase "$1" in is-active) exit "${ACTIVE:-3}";; esac',
    "modprobe": 'echo "modprobe $*" >> "$CALLS"',
    "sleep": ":",
    "git": "echo test",
    "python3": '''for last; do :; done
mkdir -p "$last/bin"
printf "#!/bin/sh\\n" > "$last/bin/pip"
chmod +x "$last/bin/pip"
printf '#!/bin/sh\\nexit "${DGPU_RC:-0}"\\n' > "$last/bin/python3"
chmod +x "$last/bin/python3"''',
}


class InstallControlTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = os.path.join(tmp.name, "root")
        # A copy of what the script reads: it removes build directories in its checkout.
        self.repo = os.path.join(tmp.name, "repo")
        for part in ("scripts/install-control-test.sh", "packaging"):
            src, dst = os.path.join(REPO, part), os.path.join(self.repo, part)
            if os.path.isdir(src):
                shutil.copytree(src, dst)
            else:
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copy(src, dst)
        bin_dir = os.path.join(tmp.name, "bin")
        os.makedirs(bin_dir)
        for name, body in STUBS.items():
            path = os.path.join(bin_dir, name)
            with open(path, "w") as f:
                f.write("#!/bin/sh\n" + body + "\n")
            os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)
        self.calls = os.path.join(tmp.name, "calls")
        self.env = {**os.environ, "PATH": bin_dir + os.pathsep + os.environ["PATH"], "CALLS": self.calls,
                    "SURFACE_POWER_INSTALL_ROOT": self.root}
        os.makedirs(os.path.join(self.root, "usr/lib/systemd/system-sleep"))
        self.put("sys/module/surface_rapl_mmio/parameters/allow_write", "Y\n")

    def put(self, rel, text):
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)

    def read(self, rel):
        with open(os.path.join(self.root, rel)) as f:
            return f.read()

    def exists(self, rel):
        return os.path.exists(os.path.join(self.root, rel))

    def run_script(self, *args, **env):
        return subprocess.run(["sh", os.path.join(self.repo, "scripts/install-control-test.sh"), *args],
                              env={**self.env, **env}, capture_output=True, text=True, timeout=30)

    def called(self):
        if not os.path.exists(self.calls):
            return []
        with open(self.calls) as f:
            return f.read().splitlines()

    INSTALLED = ("etc/systemd/system/surface-powerd.service", "etc/systemd/system/surface-power-sleep.service",
                 "usr/lib/systemd/system-sleep/surface-power", "etc/systemd/system/surface-gpu-clockd.service",
                 "etc/systemd/system/surface-gpu-clockd.socket", "opt/surface-power")

    def test_installs_the_packaged_units_and_the_sleep_hook(self):
        r = self.run_script()
        self.assertEqual(r.returncode, 0, r.stderr)
        for rel in self.INSTALLED:
            self.assertTrue(self.exists(rel), rel)
        unit = self.read("etc/systemd/system/surface-powerd.service")
        self.assertIn(f"ExecStart={self.root}/opt/surface-power/bin/surface-powerd --control\n", unit)
        self.assertIn(f"ExecStopPost={self.root}/opt/surface-power/bin/surface-power-reset\n", unit)
        with open(os.path.join(REPO, "packaging/systemd/surface-powerd.service")) as f:
            packaged = f.read()
        self.assertEqual([x for x in unit.splitlines() if not x.startswith("Exec")],
                         [x for x in packaged.splitlines() if not x.startswith("Exec")])
        self.assertIn(f"ExecStart={self.root}/opt/surface-power/bin/surface-gpu-clockd\n",
                      self.read("etc/systemd/system/surface-gpu-clockd.service"))
        self.assertIn("systemctl enable --now surface-gpu-clockd.socket", self.called())
        self.assertIn("systemctl enable surface-power-sleep.service", self.called())
        calls = self.called()
        self.assertIn("systemctl restart surface-powerd.service", calls)
        # earlier starts must not refuse this one (start limit of the unit)
        self.assertEqual(calls[calls.index("systemctl restart surface-powerd.service") - 1],
                         "systemctl reset-failed surface-powerd.service")
        # Never at boot: the module is loaded by hand.
        self.assertFalse([c for c in self.called() if "enable" in c and "surface-powerd" in c])

    HELPER = ("etc/systemd/system/surface-gpu-clockd.service", "etc/systemd/system/surface-gpu-clockd.socket")

    def test_the_helper_follows_the_blob(self):
        # no dGPU limit in the blob: no helper; the rest is installed
        self.assertEqual(self.run_script(DGPU_RC="1").returncode, 0)
        self.assertFalse([rel for rel in self.HELPER if self.exists(rel)])
        self.assertFalse([c for c in self.called() if "enable" in c and "gpu-clockd" in c])
        self.assertTrue(self.exists("etc/systemd/system/surface-powerd.service"))
        # a blob that cannot be read is not a "no"
        self.assertEqual(self.run_script(DGPU_RC="2").returncode, 0)
        self.assertTrue(all(self.exists(rel) for rel in self.HELPER))
        # an update that finds none takes it away again
        self.assertEqual(self.run_script(DGPU_RC="1").returncode, 0)
        self.assertFalse([rel for rel in self.HELPER if self.exists(rel)])
        self.assertIn("systemctl disable surface-gpu-clockd.socket", self.called())

    def test_refuses_without_a_writable_module(self):
        self.put("sys/module/surface_rapl_mmio/parameters/allow_write", "N\n")
        r = self.run_script()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("allow_write=1", r.stderr)
        self.assertEqual(self.called(), [])
        self.assertFalse(self.exists("etc/systemd/system/surface-powerd.service"))

    def test_the_kernels_own_module_has_no_parameter_and_is_writable(self):
        shutil.rmtree(os.path.join(self.root, "sys/module/surface_rapl_mmio/parameters"))
        r = self.run_script()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(self.exists("etc/systemd/system/surface-powerd.service"))

    def test_refuses_without_any_module(self):
        shutil.rmtree(os.path.join(self.root, "sys/module/surface_rapl_mmio"))
        r = self.run_script()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("load the module", r.stderr)
        self.assertEqual(self.called(), [])

    def test_leaves_another_installation_alone(self):
        self.put("etc/systemd/system/surface-powerd.service", "theirs\n")
        r = self.run_script()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("another installation", r.stderr)
        r = self.run_script("--remove")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.read("etc/systemd/system/surface-powerd.service"), "theirs\n")
        self.assertEqual(self.called(), [])

    def test_refuses_next_to_a_running_daemon(self):
        r = self.run_script(ACTIVE="0")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("already running", r.stderr)

    def test_updates_its_own_installation_and_removes_it(self):
        self.assertEqual(self.run_script().returncode, 0)
        r = self.run_script(ACTIVE="0")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.put("var/lib/surface-power/series-20261204.csv", "t_ms\n")
        r = self.run_script("--remove")
        self.assertEqual(r.returncode, 0, r.stderr)
        for rel in self.INSTALLED:
            self.assertFalse(self.exists(rel), rel)
        self.assertTrue(self.exists("var/lib/surface-power/series-20261204.csv"))
        calls = self.called()
        self.assertIn("systemctl disable --now surface-power-sleep.service", calls)
        # the daemon stops first: its reset needs the helper
        self.assertLess(calls.index("systemctl stop surface-powerd.service"),
                        calls.index("systemctl disable --now surface-gpu-clockd.socket"))


if __name__ == "__main__":
    unittest.main()
