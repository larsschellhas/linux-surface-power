"""scripts/install-beta.sh (docs/beta.md) on a fake root: what is installed, what is refused before anything changes, what is removed.
Every system tool the scripts could reach is replaced by a stand-in on PATH."""
import os
import platform
import shutil
import stat
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.join(HERE, "..")
KVER = platform.release()

STUBS = {
    # is-active / is-enabled answer from ACTIVE_UNITS / ENABLED_UNITS (space-separated unit names).
    "systemctl": '''echo "systemctl $*" >> "$CALLS"
for last; do :; done
case "$1" in
    is-active) case " ${ACTIVE_UNITS:-} " in *" $last "*) exit 0;; esac; exit 3;;
    is-enabled) case " ${ENABLED_UNITS:-} " in *" $last "*) exit 0;; esac; exit 1;;
esac''',
    "modprobe": '''echo "modprobe $*" >> "$CALLS"
if [ "$1" = surface_rapl_mmio ]; then
    [ -z "${LOAD_FAILS:-}" ] || exit 1
    mkdir -p "$SURFACE_POWER_INSTALL_ROOT/sys/module/surface_rapl_mmio/parameters"
    echo "${ALLOW_WRITE:-Y}" > "$SURFACE_POWER_INSTALL_ROOT/sys/module/surface_rapl_mmio/parameters/allow_write"
fi''',
    "rmmod": 'echo "rmmod $*" >> "$CALLS"\nrm -rf "$SURFACE_POWER_INSTALL_ROOT/sys/module/$1"',
    "depmod": 'echo "depmod $*" >> "$CALLS"',
    "make": '''echo "make" >> "$CALLS"
[ -z "${MAKE_FAILS:-}" ] || { echo "cc: error"; exit 2; }
for a; do case "$a" in M=*) : > "${a#M=}/surface_rapl_mmio.ko";; esac; done''',
    "sleep": ":",
    "git": "echo test",
    # `python3 -m venv ... DIR` makes a venv whose pip does nothing; the signing call only answers.
    "python3": '''case "$*" in
    *tools.kit.signing*) echo "sign" >> "$CALLS"; exit "${SIGN:-0}";;
esac
for last; do :; done
mkdir -p "$last/bin"
printf "#!/bin/sh\\n" > "$last/bin/pip"
chmod +x "$last/bin/pip"
printf '#!/bin/sh\\nexit "${DGPU_RC:-0}"\\n' > "$last/bin/python3"
chmod +x "$last/bin/python3"''',
}


class InstallBeta(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = os.path.join(tmp.name, "root")
        # A copy of what the scripts read: they remove build directories in their checkout.
        self.repo = os.path.join(tmp.name, "repo")
        for part in ("scripts/install-beta.sh", "scripts/install-control-test.sh", "packaging", "kernel/surface-rapl-mmio"):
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
                    "SURFACE_POWER_INSTALL_ROOT": self.root, "TMPDIR": tmp.name}
        os.makedirs(os.path.join(self.root, "usr/lib/systemd/system-sleep"))
        os.makedirs(os.path.join(self.root, f"lib/modules/{KVER}/build"))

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

    def run_script(self, *args, script="install-beta.sh", **env):
        return subprocess.run(["sh", os.path.join(self.repo, "scripts", script), *args],
                              env={**self.env, **env}, capture_output=True, text=True, timeout=30)

    def called(self):
        if not os.path.exists(self.calls):
            return []
        with open(self.calls) as f:
            return f.read().splitlines()

    def forget_calls(self):
        if os.path.exists(self.calls):
            os.remove(self.calls)

    KO = f"lib/modules/{KVER}/updates/surface_rapl_mmio.ko"
    OPTIONS = "etc/modprobe.d/surface-power-beta.conf"
    DROPIN = "etc/systemd/system/surface-powerd.service.d/50-beta.conf"
    UNIT = "etc/systemd/system/surface-powerd.service"
    MARK = "var/lib/surface-power/beta.installed"
    INSTALLED = (KO, OPTIONS, DROPIN, UNIT, MARK, "opt/surface-power", "usr/lib/systemd/system-sleep/surface-power",
                 "etc/systemd/system/surface-gpu-clockd.service", "etc/systemd/system/surface-gpu-clockd.socket")

    def assert_untouched(self, r, words):
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(words, r.stderr)
        self.assertFalse(self.exists(self.MARK))
        self.assertFalse(self.exists(self.KO))
        self.assertFalse([c for c in self.called() if c.startswith(("modprobe", "rmmod", "depmod"))
                          or c.split()[:2] in (["systemctl", "stop"], ["systemctl", "disable"], ["systemctl", "enable"])])

    def test_installs_module_unit_and_starts_it_at_boot(self):
        r = self.run_script(ENABLED_UNITS="thermald.service")
        self.assertEqual(r.returncode, 0, r.stderr)
        for rel in self.INSTALLED:
            self.assertTrue(self.exists(rel), rel)
        self.assertEqual(self.read(self.OPTIONS), "options surface_rapl_mmio allow_write=1\n")
        dropin = self.read(self.DROPIN)
        self.assertIn("ExecCondition=/bin/grep -qx Y /sys/module/surface_rapl_mmio/parameters/allow_write\n", dropin)
        self.assertIn("Wants=modprobe@surface_rapl_mmio.service modprobe@surface_aggregator_cdev.service\n", dropin)
        self.assertIn("/bin/surface-powerd --control\n", self.read(self.UNIT))
        calls = self.called()
        self.assertIn("systemctl enable surface-powerd.service", calls)
        self.assertIn("systemctl disable --now thermald.service", calls)
        self.assertLess(calls.index("sign"), calls.index("modprobe surface_rapl_mmio"))
        self.assertLess(calls.index("modprobe surface_rapl_mmio"), calls.index("systemctl restart surface-powerd.service"))

    def test_goes_on_from_the_control_test(self):
        self.put("sys/module/surface_rapl_mmio/parameters/allow_write", "Y\n")
        self.assertEqual(self.run_script(script="install-control-test.sh").returncode, 0)
        self.forget_calls()
        r = self.run_script(ACTIVE_UNITS="surface-powerd.service")
        self.assertEqual(r.returncode, 0, r.stderr)
        calls = self.called()
        self.assertLess(calls.index("rmmod surface_rapl_mmio"), calls.index("modprobe surface_rapl_mmio"))

    def test_refuses_next_to_tuned(self):
        self.assert_untouched(self.run_script(ENABLED_UNITS="tuned.service"), "tuned")

    def test_refuses_without_kernel_headers(self):
        os.rmdir(os.path.join(self.root, f"lib/modules/{KVER}/build"))
        self.assert_untouched(self.run_script(), "kernel headers")

    def test_changes_nothing_when_the_build_or_the_signature_fails(self):
        self.assert_untouched(self.run_script(MAKE_FAILS="1"), "did not build")
        self.assert_untouched(self.run_script(SIGN="1"), "cannot be signed")

    def test_leaves_another_installation_alone(self):
        self.put(self.UNIT, "theirs\n")
        self.assert_untouched(self.run_script(), "another installation")
        self.assertEqual(self.read(self.UNIT), "theirs\n")

    def test_leaves_another_setup_of_the_module_alone(self):
        self.put("etc/modules-load.d/mine.conf", "surface_rapl_mmio\n")
        self.assert_untouched(self.run_script(), "another setup of the module")

    def test_a_module_that_does_not_load_or_is_read_only_starts_nothing(self):
        for env, words in (({"LOAD_FAILS": "1"}, "did not load"), ({"ALLOW_WRITE": "N"}, "not writable")):
            r = self.run_script(**env)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn(words, r.stderr)
            self.assertFalse(self.exists(self.UNIT))
            self.assertNotIn("systemctl enable surface-powerd.service", self.called())
            self.assertEqual(self.run_script("--remove").returncode, 0)
            self.assertFalse(self.exists(self.MARK))
            self.assertFalse(self.exists(self.KO))

    def test_update_and_remove_bring_thermald_back(self):
        self.assertEqual(self.run_script(ENABLED_UNITS="thermald.service").returncode, 0)
        r = self.run_script(ACTIVE_UNITS="surface-powerd.service")       # thermald is disabled by now
        self.assertEqual(r.returncode, 0, r.stderr)
        self.put("var/lib/surface-power/series-20261204.csv", "t_ms\n")
        self.put("lib/modules/0.0-older/updates/surface_rapl_mmio.ko", "")
        self.forget_calls()
        r = self.run_script("--remove")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.count("removed"), 1, r.stdout)
        for rel in self.INSTALLED + ("lib/modules/0.0-older/updates/surface_rapl_mmio.ko",):
            self.assertFalse(self.exists(rel), rel)
        self.assertTrue(self.exists("var/lib/surface-power/series-20261204.csv"))
        calls = self.called()
        self.assertLess(calls.index("systemctl disable --now surface-powerd.service"), calls.index("rmmod surface_rapl_mmio"))
        self.assertIn("depmod 0.0-older", calls)
        self.assertIn("systemctl enable --now thermald.service", calls)

    def test_remove_leaves_thermald_off_where_it_was_off(self):
        self.assertEqual(self.run_script().returncode, 0)
        self.forget_calls()
        self.assertEqual(self.run_script("--remove").returncode, 0)
        self.assertNotIn("systemctl enable --now thermald.service", self.called())

    def test_the_control_test_script_does_not_take_a_beta_apart(self):
        self.assertEqual(self.run_script().returncode, 0)
        self.forget_calls()
        for args in (("--remove",), ()):
            r = self.run_script(*args, script="install-control-test.sh")
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("install-beta.sh", r.stderr)
        self.assertEqual(self.called(), [])
        self.assertTrue(self.exists(self.UNIT))


if __name__ == "__main__":
    unittest.main()
