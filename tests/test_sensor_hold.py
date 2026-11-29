"""A temperature sensor that cannot be read keeps its last value until the emergency (spec inputs 7.1, supervisor 4, DV-12).

Test IDs SH-n are those of spec inputs 7.1. Everything runs on the fake sysfs; the synthetic blob has one skin controller on
TEMP/509 (set point 48.0 °C, U_on 21 W, U_off 30 W) in front of PL1 and no thermal actions."""
import io
import json
import os
import tempfile
import unittest

from fakesys import FakeSys
from helpers import TEMP
from test_daemon import blob_text

from surface_power import daemon, monitor, supervisor
from surface_power.adapters import inputs as inp
from surface_power.loader.model import ChannelRef

PL1 = "sys/class/powercap/intel-rapl:0/constraint_0_power_limit_uw"
SKIN_FILE = "sys/class/hwmon/hwmon2/temp9_input"
SKIN, CPU, B609 = ChannelRef(TEMP, 509), ChannelRef(TEMP, 102), ChannelRef(TEMP, 609)
FIRMWARE_PL1 = 28_000_000          # differs from the controller's U_off (30 W): a restore and a release can be told apart


def break_read(fs: FakeSys, rel: str) -> None:
    """The device is there, the read fails (EISDIR)."""
    p = fs.path(rel)
    os.remove(p)
    os.makedirs(p)


def mend_read(fs: FakeSys, rel: str, millicelsius: int) -> None:
    os.rmdir(fs.path(rel))
    fs.write(rel, millicelsius)


class SourceTest(unittest.TestCase):
    """The hold in the hwmon adapter."""

    def setUp(self):
        self.fs = FakeSys()
        self.fs.write(SKIN_FILE, 45000)
        self.src = inp.HwmonTemperatures(self.fs.root)
        self.src.restrict({SKIN, CPU})

    def tearDown(self):
        self.fs.cleanup()

    def test_sh1_a_failed_read_keeps_the_last_value_for_60_s(self):
        good = self.src.read(0)[SKIN]
        break_read(self.fs, SKIN_FILE)
        for t in (1000, 30000, 60999):
            self.assertEqual(self.src.read(t)[SKIN], good, t)
            self.assertEqual(self.src.held, {SKIN}, t)
        self.assertIsNone(self.src.read(61000)[SKIN])                # 60 s after the first failed read
        self.assertEqual(self.src.held, set())
        self.assertIsNone(self.src.read(62000)[SKIN])                # and it stays invalid

    def test_sh2_a_good_read_ends_the_hold_and_restarts_the_time(self):
        self.src.read(0)
        break_read(self.fs, SKIN_FILE)
        self.src.read(1000)
        mend_read(self.fs, SKIN_FILE, 46000)
        self.assertEqual(self.src.read(30000)[SKIN], inp.mc_to_dk(46000))
        self.assertEqual(self.src.held, set())
        break_read(self.fs, SKIN_FILE)
        self.assertEqual(self.src.read(80000)[SKIN], inp.mc_to_dk(46000))
        self.assertEqual(self.src.read(139999)[SKIN], inp.mc_to_dk(46000))
        self.assertIsNone(self.src.read(140000)[SKIN])

    def test_sh3_without_an_earlier_value_there_is_nothing_to_hold(self):
        break_read(self.fs, SKIN_FILE)
        self.assertIsNone(self.src.read(0)[SKIN])
        self.assertEqual(self.src.held, set())

    def test_sh4_text_that_is_no_number_is_held_too(self):
        good = self.src.read(0)[SKIN]
        self.fs.write(SKIN_FILE, "garbage")
        self.assertEqual(self.src.read(1000)[SKIN], good)
        self.assertEqual(self.src.held, {SKIN})

    def test_sh5_after_a_resume_no_value_from_before_the_sleep(self):
        self.src.read(0)
        break_read(self.fs, SKIN_FILE)
        self.src.read(1000)
        self.src.reset_hold()
        self.assertIsNone(self.src.read(2000)[SKIN])
        self.assertEqual(self.src.held, set())

    def test_the_log_names_the_sensor_once_per_episode(self):
        self.src.read(0)
        break_read(self.fs, SKIN_FILE)
        for t in range(1000, 70000, 1000):
            self.src.read(t)
        texts = [text for _prio, text in self.src.drain_events()]
        self.assertEqual(sum("holding its last value" in t and str(SKIN) in t for t in texts), 1, texts)
        self.assertEqual(sum("invalid now" in t and str(SKIN) in t for t in texts), 1, texts)

    def test_a_sensor_that_fails_every_other_second_does_not_fill_the_log(self):
        self.src.read(0)
        for i in range(60):
            break_read(self.fs, SKIN_FILE)
            self.src.read(2000 * i + 1000)
            mend_read(self.fs, SKIN_FILE, 45000)
            self.src.read(2000 * i + 2000)
        self.assertLessEqual(len(self.src.drain_events()), 4)


class BaseSensorTest(unittest.TestCase):
    """SH-6: a source that is gone is absent, not held (spec supervisor 4.1)."""

    def setUp(self):
        self.fs = FakeSys()
        self.fs.add_base_sensors(40.0)
        self.src = inp.HwmonTemperatures(self.fs.root)
        self.src.restrict({B609})
        self.file = "sys/class/hwmon/hwmon10/temp9_input"

    def tearDown(self):
        self.fs.cleanup()

    def test_sh6_removed_while_held_is_absent_at_once(self):
        self.src.read(0)
        break_read(self.fs, self.file)
        self.assertEqual(self.src.read(1000)[B609], inp.mc_to_dk(40000))
        self.fs.remove_base_sensors()
        self.assertIsNone(self.src.read(2000)[B609])
        self.assertEqual(self.src.held, set())
        self.assertEqual(self.src.absent_now, {B609})

    def test_sh6_gone_and_found_again_in_the_same_read(self):
        """The read says "no such device" (here a dangling link) and the look-up lists the sensor again at once: the value of
        the device that was gone is not held."""
        self.src.read(0)
        p = self.fs.path(self.file)
        os.remove(p)
        os.symlink(p + ".gone", p)
        self.assertIsNone(self.src.read(10000)[B609])
        self.assertEqual(self.src.held, set())

    def test_sh6_no_value_from_before_the_detach(self):
        self.src.read(0)
        self.fs.remove_base_sensors()
        self.assertIsNone(self.src.read(1000)[B609])
        self.fs.readd_base_sensors(11)
        break_read(self.fs, "sys/class/hwmon/hwmon11/temp9_input")        # back, but not readable yet
        for t in (7000, 8000):
            self.assertIsNone(self.src.read(t)[B609], t)
        self.assertEqual(self.src.held, set())


class GuardTest(unittest.TestCase):
    """SH-9: a held value never ends a temperature emergency."""

    def test_sh9_no_recovery_from_a_skin_emergency_on_a_held_value(self):
        g = supervisor.Guard(skin=[SKIN])
        for t in range(0, 11000, 1000):
            g.check(t, {SKIN: inp.mc_to_dk(61000)}, False)
        self.assertTrue(g.emergency)
        for t in range(11000, 200000, 1000):
            g.check(t, {SKIN: inp.mc_to_dk(40000)}, False, held={SKIN})
        self.assertTrue(g.emergency)
        for t in range(200000, 262000, 1000):
            g.check(t, {SKIN: inp.mc_to_dk(40000)}, False)
        self.assertFalse(g.emergency)

    def test_sh9_no_recovery_from_a_cpu_emergency_on_a_held_value(self):
        g = supervisor.Guard(skin=[], cpu=CPU)
        for t in range(0, 11000, 1000):
            g.check(t, {CPU: inp.mc_to_dk(106000)}, False)
        self.assertTrue(g.emergency)
        for t in range(11000, 200000, 1000):
            g.check(t, {CPU: inp.mc_to_dk(50000)}, False, held={CPU})
        self.assertTrue(g.emergency)


class DaemonHoldTest(unittest.TestCase):
    def setUp(self):
        self.fs = FakeSys()
        self.run = tempfile.TemporaryDirectory()
        self.state = tempfile.TemporaryDirectory()
        self.blob = os.path.join(self.run.name, "blob.txt")
        with open(self.blob, "w") as f:
            f.write(blob_text())
        self.fs.write(PL1, FIRMWARE_PL1)
        self.out = io.StringIO()

    def tearDown(self):
        self.fs.cleanup()
        self.run.cleanup()
        self.state.cleanup()

    def start(self):
        args = ["--root", self.fs.root, "--blob", self.blob, "--run-dir", self.run.name, "--state-dir", self.state.name,
                "--no-ec", "--control"]
        return daemon.Daemon(daemon.parse_args(args), monitor.Journal(stream=self.out))

    def status(self):
        with open(os.path.join(self.run.name, "status.json")) as f:
            return json.load(f)

    def pl1(self) -> int:
        return int(self.fs.read(PL1))

    def heat(self, d, seconds: int = 60) -> int:
        """Skin around 50 °C, above the set point, with the 0.1 K noise of a real sensor. Returns the time after the last cycle."""
        for i in range(seconds):
            self.fs.write(SKIN_FILE, 50000 + 100 * (i % 2))
            d.cycle(i * 1000)
        return seconds * 1000

    def test_sh7_the_limit_stays_until_the_emergency_and_no_release_is_written(self):
        d = self.start()
        t0 = self.heat(d)
        throttled = self.pl1()
        self.assertLess(throttled, 21_000_001)
        break_read(self.fs, SKIN_FILE)
        seen = [throttled]
        for t in range(t0, t0 + 60000, 1000):
            d.cycle(t)
            self.assertEqual(d.state, "control", t)
            seen.append(self.pl1())
        self.assertEqual(seen, sorted(seen, reverse=True))           # held above the set point: the controller never goes up
        self.assertLess(seen[-1], throttled)                         # and it goes on regulating on the held value
        self.assertEqual(self.status()["inputs_held"], [str(SKIN)])
        d.cycle(t0 + 60000)                                          # 60 s after the first failed read
        self.assertEqual(d.state, "emergency")
        self.assertLessEqual(self.pl1(), seen[-1])                   # the emergency raises nothing (spec supervisor 4.2)
        d.stop()
        self.assertEqual(self.pl1(), FIRMWARE_PL1)

    def test_sh8_held_values_do_not_end_the_emergency(self):
        d = self.start()
        t0 = self.heat(d)
        break_read(self.fs, SKIN_FILE)
        for t in range(t0, t0 + 70000, 1000):
            d.cycle(t)
        self.assertEqual(d.state, "emergency")
        t = t0 + 70000
        for i in range(30):                                          # one good read every 5 s, held in between
            if i % 5 == 0:
                mend_read(self.fs, SKIN_FILE, 40000)
                d.cycle(t + i * 1000)
                break_read(self.fs, SKIN_FILE)
            else:
                d.cycle(t + i * 1000)
        self.assertEqual(d.state, "emergency")
        mend_read(self.fs, SKIN_FILE, 40000)
        for t in range(t0 + 100000, t0 + 112000, 1000):
            d.cycle(t)
        self.assertEqual(d.state, "control")
        self.assertNotIn("inputs_held", self.status())
        d.stop()

    def test_sh5_after_a_resume_the_daemon_holds_nothing(self):
        d = self.start()
        t0 = self.heat(d)
        break_read(self.fs, SKIN_FILE)
        d.cycle(t0)
        d.before_sleep()
        d.after_resume(t0 + 1000)
        d.cycle(t0 + 2000)
        self.assertIsNone(d.values[SKIN])
        self.assertNotIn("inputs_held", self.status())
        d.stop()


if __name__ == "__main__":
    unittest.main()
