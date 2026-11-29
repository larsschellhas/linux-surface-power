"""The power mode keeps its last value too (spec inputs 7.2): the platform profile and the power source are held separately.

Test IDs SL-n are those of spec inputs 7.2. Fake sysfs; the synthetic blob gives PL1 13 W for slider state 2 (balanced on
battery) and its block default 25 W while the slider is invalid."""
import io
import json
import os
import tempfile
import unittest

from fakesys import FakeSys
from helpers import SYSTEM
from test_daemon import blob_text

from surface_power import daemon, monitor
from surface_power.adapters import inputs as inp
from surface_power.loader.model import ChannelRef

SLIDER = ChannelRef(SYSTEM, 1)
PROFILE, ONLINE = "sys/firmware/acpi/platform_profile", "sys/class/power_supply/ADP1/online"
PL1 = "sys/class/powercap/intel-rapl:0/constraint_0_power_limit_uw"


class SourceTest(unittest.TestCase):
    def setUp(self):
        self.fs = FakeSys()                                      # performance on AC: state 5
        self.src = inp.SliderState(self.fs.root)

    def tearDown(self):
        self.fs.cleanup()

    def value(self, t):
        return self.src.read(t)[SLIDER]

    def test_sl1_an_unreadable_profile_is_held_for_60_s(self):
        self.assertEqual(self.value(0), 5)
        os.remove(self.fs.path(PROFILE))
        for t in (1000, 60999):
            self.assertEqual((self.value(t), self.src.held), (5, {SLIDER}), t)
        self.assertEqual((self.value(61000), self.src.held), (None, set()))
        self.assertIsNone(self.value(62000))

    def test_sl2_the_power_source_is_followed_while_the_profile_is_held(self):
        self.value(0)
        os.remove(self.fs.path(PROFILE))
        self.value(1000)
        self.fs.write(ONLINE, 0)
        self.assertEqual((self.value(2000), self.src.held), (6, {SLIDER}))      # performance on battery
        self.fs.write(ONLINE, 1)
        self.assertEqual(self.value(3000), 5)

    def test_sl3_the_profile_is_followed_while_the_power_source_is_held(self):
        self.fs.write(ONLINE, 0)
        self.assertEqual(self.value(0), 6)
        os.remove(self.fs.path(ONLINE))
        self.fs.write(PROFILE, "balanced")
        self.assertEqual((self.value(1000), self.src.held), (2, {SLIDER}))
        self.assertIsNone(self.value(61000))

    def test_sl4_a_profile_name_without_a_slider_state_counts_as_unreadable(self):
        self.value(0)
        self.fs.write(PROFILE, "quiet")
        self.assertEqual((self.value(1000), self.src.held), (5, {SLIDER}))
        self.assertIsNone(self.value(61000))

    def test_sl5_nothing_to_hold_without_an_earlier_value_or_after_a_resume(self):
        os.remove(self.fs.path(PROFILE))
        self.assertEqual((self.value(0), self.src.held), (None, set()))
        self.fs.write(PROFILE, "performance")
        self.value(1000)
        os.remove(self.fs.path(PROFILE))
        self.src.reset_hold()
        self.assertEqual((self.value(2000), self.src.held), (None, set()))

    def test_a_good_read_restarts_the_time_and_the_log_says_it_once(self):
        self.value(0)
        os.remove(self.fs.path(PROFILE))
        for t in range(1000, 30000, 1000):
            self.value(t)
        self.fs.write(PROFILE, "performance")
        self.assertEqual((self.value(30000), self.src.held), (5, set()))
        os.remove(self.fs.path(PROFILE))
        self.assertEqual(self.value(80000), 5)
        self.assertEqual(self.value(139999), 5)
        self.assertIsNone(self.value(140000))
        texts = [t for _p, t in self.src.drain_events()]
        self.assertEqual(sum("holding" in t for t in texts), 2, texts)      # two episodes, more than 60 s apart
        self.assertEqual(sum("invalid now" in t for t in texts), 1, texts)


class DaemonTest(unittest.TestCase):
    def setUp(self):
        self.fs = FakeSys()
        self.run = tempfile.TemporaryDirectory()
        self.state = tempfile.TemporaryDirectory()
        self.blob = os.path.join(self.run.name, "blob.txt")
        with open(self.blob, "w") as f:
            f.write(blob_text())
        self.fs.write(PROFILE, "balanced")
        self.fs.write(ONLINE, 0)
        self.out = io.StringIO()

    def tearDown(self):
        self.fs.cleanup()
        self.run.cleanup()
        self.state.cleanup()

    def test_sl6_a_lost_profile_raises_nothing_and_ends_in_an_emergency_after_60_s(self):
        args = ["--root", self.fs.root, "--blob", self.blob, "--run-dir", self.run.name, "--state-dir", self.state.name,
                "--no-ec", "--control"]
        d = daemon.Daemon(daemon.parse_args(args), monitor.Journal(stream=self.out))
        for t in range(0, 5000, 1000):
            d.cycle(t)
        self.assertEqual(self.fs.read(PL1), "13000000")
        os.remove(self.fs.path(PROFILE))
        for t in range(5000, 65000, 1000):
            d.cycle(t)
            self.assertEqual((d.state, self.fs.read(PL1)), ("control", "13000000"), t)
        with open(os.path.join(self.run.name, "status.json")) as f:
            status = json.load(f)
        self.assertEqual(status["inputs_held"], [str(SLIDER)])
        self.assertEqual(status["slider"], {"state": 2, "profile": "balanced", "ac": False})
        for t in range(65000, 200000, 1000):
            d.cycle(t)
            self.assertEqual(self.fs.read(PL1), "13000000", t)
        self.assertEqual(d.state, "emergency")
        d.stop()
        self.assertEqual(self.fs.read(PL1), "30000000")


if __name__ == "__main__":
    unittest.main()
