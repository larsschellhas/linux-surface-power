"""tools/control_load.py: the load for the control run before the beta (plan L9 b, docs/beta.md)."""
import json
import os
import unittest

from fakesys import FakeSys

from surface_power.tools import control_load as cl

PCI = "0000:02:00.0"


def status(state="control", dgpu=True, skin_dk=3131):
    outs = [{"channel": "0B7B5350/51"}] + ([{"channel": cl.DGPU_LIMIT}] if dgpu else [])
    return {"state": state, "outputs": outs, "slider": {"ac": True},
            "inputs": [{"channel": "2E8B14C2/509", "value": skin_dk, "valid": True},
                       {"channel": "2E8B14C2/605", "value": None, "valid": False},
                       {"channel": "2E8B14C2/102", "value": 3731, "valid": True},      # the CPU (100 °C), not a skin sensor
                       {"channel": "28B7BD85/1", "value": 9999, "valid": True}],
            "dgpu": {"power_w": 49.0, "cap_mhz": 1245}}


class Fake:
    def __init__(self, early=None):
        self.started, self.stopped, self.early = [], 0, early

    def start(self, seconds, cpus=None):
        self.started.append((seconds, cpus))

    def stop(self):
        self.stopped += 1

    def ended_early(self):
        return self.early


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


class ControlLoadTest(unittest.TestCase):
    def setUp(self):
        self.fs = FakeSys()

    def tearDown(self):
        self.fs.cleanup()

    def put(self, st):
        path = self.fs.path(cl.STATUS)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            json.dump(st, f)

    def nvidia(self):
        self.fs.write(f"sys/bus/pci/devices/{PCI}/vendor", "0x10de")
        self.fs.write(f"sys/bus/pci/devices/{PCI}/class", "0x030200")

    def go(self, seconds=600, info=None, cpu=None, gpu=None, hook=None):
        c = Clock()
        cpu, gpu = cpu or Fake(), gpu or Fake()
        def sleep(s):
            c.sleep(s)
            if hook:
                hook(c.t)
        info = info or {"required": False, "run": False, "reason": "x"}
        return cl.run(self.fs.root, seconds, None, cpu, gpu, info, clock=c, sleep=sleep, say=lambda *a: None), cpu, gpu

    # --- what the blob asks for ---
    def test_gpu_part_follows_the_blob(self):
        self.nvidia()
        self.assertEqual(cl.gpu_plan(status(dgpu=False), self.fs.root)["required"], False)
        plan = cl.gpu_plan(status(dgpu=True), self.fs.root, which=lambda n: "/usr/bin/ffmpeg", lacks=lambda: [])
        self.assertEqual((plan["required"], plan["run"]), (True, True))

    def test_required_gpu_part_that_cannot_run_is_named(self):
        self.assertEqual(cl.gpu_plan(status(), self.fs.root)["reason"], "no NVIDIA GPU found (base detached?)")
        self.nvidia()
        self.assertEqual(cl.gpu_plan(status(), self.fs.root, which=lambda n: None)["reason"], "ffmpeg is not installed")
        plan = cl.gpu_plan(status(), self.fs.root, which=lambda n: "/usr/bin/ffmpeg", lacks=lambda: ["hevc_nvenc"])
        self.assertEqual((plan["run"], plan["reason"]), (False, "ffmpeg lacks hevc_nvenc"))

    def test_ffmpeg_features_are_checked(self):
        import subprocess
        def run(cmd, **kw):
            out = " V....D hevc_nvenc  NVIDIA NVENC\n" if cmd[-1] == "-encoders" else " ... hwupload_cuda V->V upload\n"
            return subprocess.CompletedProcess(cmd, 0, out, "")
        self.assertEqual(cl.ffmpeg_lacks(run=run), ["bilateral_cuda"])
        def fail(cmd, **kw):
            raise FileNotFoundError
        self.assertEqual(cl.ffmpeg_lacks(run=fail), ["hevc_nvenc", "hwupload_cuda", "bilateral_cuda"])

    def test_install_hint_per_distribution(self):
        for text, fam, cmd in (('ID=zorin\nID_LIKE="ubuntu debian"\n', "debian", "sudo apt install ffmpeg"),
                               ('ID=bazzite\nID_LIKE="fedora"\n', "fedora", "sudo dnf install ffmpeg"),
                               ("ID=cachyos\nID_LIKE=arch\n", "arch", "sudo pacman -S ffmpeg"),
                               ("ID=nixos\n", "other", None)):
            self.fs.write("etc/os-release", text)
            self.assertEqual(cl.os_family(self.fs.root), fam)
            h = cl.hint({"reason": "ffmpeg is not installed"}, self.fs.root)
            self.assertIn(cmd or "Install ffmpeg from your distribution", h)
            self.assertIn("start this test again", h)
        self.assertIn("Attach the base", cl.hint({"reason": "no NVIDIA GPU found (base detached?)"}, self.fs.root))

    def test_refuses_with_a_hint_when_the_required_gpu_part_cannot_run(self):
        import contextlib
        import io
        from unittest import mock
        self.put(status())                                              # the blob limits the dGPU, no NVIDIA GPU here
        self.fs.write("etc/os-release", 'ID=ubuntu\nID_LIKE=debian\n')
        err = io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()), \
                mock.patch.object(cl.kitload, "Load", side_effect=AssertionError("no load may start")):
            self.assertEqual(cl.main(["--root", self.fs.root]), 3)
        self.assertIn("no NVIDIA GPU found", err.getvalue())
        self.assertIn("Nothing was started", err.getvalue())

    # --- the run ---
    def test_ten_minutes_count_and_samples_are_kept(self):
        self.put(status(dgpu=False))
        res, cpu, gpu = self.go()
        self.assertIsNone(res["aborted"])
        self.assertTrue(res["counts_for_beta"])
        self.assertEqual(cpu.started, [(615, None)])
        self.assertEqual(gpu.started, [])
        self.assertEqual(len(res["samples"]), 300)
        s = res["samples"][0]
        self.assertEqual((s["state"], s["skin_max_c"], s["package_c"], s["ac"]), ("control", 40.0, 50.0, True))
        self.assertGreaterEqual(cpu.stopped, 1)

    def test_shorter_than_ten_minutes_does_not_count(self):
        self.put(status(dgpu=False))
        res, _, _ = self.go(seconds=120)
        self.assertFalse(res["counts_for_beta"])

    def test_gpu_runs_where_required_and_an_early_end_spoils_the_run(self):
        self.put(status())
        info = {"required": True, "run": True, "reason": None}
        res, _, gpu = self.go(info=info)
        self.assertEqual(gpu.started, [(615, None)])
        self.assertTrue(res["counts_for_beta"])
        self.assertIn("hevc_nvenc", res["gpu"]["command"])
        res, _, _ = self.go(info=info, gpu=Fake(early="ffmpeg ended with 1: no CUDA"))
        self.assertEqual(res["gpu"]["ended_early"], "ffmpeg ended with 1: no CUDA")
        self.assertIsNone(res["aborted"])                              # the CPU load goes on
        self.assertFalse(res["counts_for_beta"])

    def test_required_gpu_not_run_does_not_count(self):
        self.put(status())
        res, _, _ = self.go(info={"required": True, "run": False, "reason": "ffmpeg is not installed"})
        self.assertFalse(res["counts_for_beta"])

    def test_stops_when_the_daemon_leaves_control(self):
        self.put(status(dgpu=False))
        res, cpu, _ = self.go(hook=lambda t: t >= 100 and self.put(status(state="emergency", dgpu=False)))
        self.assertEqual(res["aborted"], "the daemon left control: emergency")
        self.assertLess(res["loaded_s"], 110)
        self.assertGreaterEqual(cpu.stopped, 1)
        self.assertFalse(res["counts_for_beta"])

    def test_stops_when_the_status_file_is_gone(self):
        self.put(status(dgpu=False))
        res, _, _ = self.go(hook=lambda t: t >= 50 and os.path.exists(self.fs.path(cl.STATUS)) and os.remove(self.fs.path(cl.STATUS)))
        self.assertEqual(res["aborted"], "the daemon's status file is gone (daemon stopped?)")

    def test_stops_on_a_hot_package_after_15_s(self):
        self.put(status(dgpu=False))
        res, _, _ = self.go(hook=lambda t: t >= 20 and self.fs.write("sys/class/hwmon/hwmon8/temp1_input", 105000))
        self.assertTrue(res["aborted"].startswith("CPU package at 105.0 °C"))
        self.assertLessEqual(res["loaded_s"], 40)

    def test_refuses_without_a_daemon_in_control(self):
        import contextlib
        import io
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cl.main(["--root", self.fs.root]), 2)
            self.put(status(state="dry-run"))
            self.assertEqual(cl.main(["--root", self.fs.root]), 2)

    def test_gpu_command_ends_by_itself(self):
        cmd = cl.gpu_cmd(615)
        self.assertEqual(cmd[cmd.index("-t") + 1], "615")
        self.assertLess(cmd.index("-t"), cmd.index("-i"))            # an input option: the source ends


if __name__ == "__main__":
    unittest.main()
