"""In an emergency every limit can only go down (spec supervisor 4.2, deviation DS-2).

Test IDs EL-n are those of spec supervisor 4.2. Everything runs on the fake sysfs; the synthetic blob has one skin controller on
TEMP/509 (set point 48.0 °C, U_on 21 W, U_off 30 W, U_min 7.5 W) in front of PL1, and a slider table for PL2 (61 W on AC in
performance). No thermal actions."""
import io
import json
import os
import tempfile
import unittest

from fakesys import MMIO_ZONE, FakeSys
from helpers import LIMITS, TEMP
from test_daemon import blob_text
from test_sensor_hold import SKIN, SKIN_FILE, break_read, mend_read

from surface_power import daemon, monitor, supervisor
from surface_power.adapters import inputs as inp
from surface_power.adapters import msr
from surface_power.adapters.cpufreq import THROTTLE, ThrottleStage
from surface_power.adapters.outputs import OutputStage
from surface_power.loader.model import ChannelRef

PKG = "sys/class/powercap/intel-rapl:0"
PL1, PL2 = f"{PKG}/constraint_0_power_limit_uw", f"{PKG}/constraint_1_power_limit_uw"
PL4 = f"{PKG}/constraint_2_power_limit_uw"
FW_PL1, FW_PL2 = 28_000_000, 50_000_000          # PL1: below the controller's U_off; PL2: below the blob's 61 W
P0 = "sys/devices/system/cpu/cpufreq/policy0/scaling_max_freq"
MMIO_PL1, MMIO_PL2 = (f"{MMIO_ZONE}/constraint_{i}_power_limit_uw" for i in (0, 1))


class Base(unittest.TestCase):
    def setUp(self):
        self.fs = FakeSys()
        self.run = tempfile.TemporaryDirectory()
        self.state = tempfile.TemporaryDirectory()
        self.blob = os.path.join(self.run.name, "blob.txt")
        self.write_blob()
        self.fs.write(PL1, FW_PL1)
        self.fs.write(PL2, FW_PL2)
        self.out = io.StringIO()
        self.t = 0

    def tearDown(self):
        self.fs.cleanup()
        self.run.cleanup()
        self.state.cleanup()

    def write_blob(self, **kw):
        with open(self.blob, "w") as f:
            f.write(blob_text(**kw))

    def start(self, mode="--control"):
        args = ["--root", self.fs.root, "--blob", self.blob, "--run-dir", self.run.name, "--state-dir", self.state.name,
                "--no-ec", mode]
        return daemon.Daemon(daemon.parse_args(args), monitor.Journal(stream=self.out))

    def status(self):
        with open(os.path.join(self.run.name, "status.json")) as f:
            return json.load(f)

    def uw(self, rel: str) -> int:
        return int(self.fs.read(rel))

    def run_at(self, d, celsius: float, seconds: int, watch=(PL1,)) -> list:
        """`seconds` cycles with the skin around `celsius` (0.1 K noise); the watched values after every cycle."""
        seen = []
        for i in range(seconds):
            self.fs.write(SKIN_FILE, int(celsius * 1000) + 100 * (i % 2))
            d.cycle(self.t)
            self.t += 1000
            seen.append(tuple(self.uw(w) for w in watch))
        return seen

    def assert_never_rises(self, seen: list):
        for column in zip(*seen):
            self.assertEqual(list(column), sorted(column, reverse=True))


class HeatEmergencyTest(Base):
    def test_el1_a_hot_skin_emergency_keeps_the_throttle_and_goes_on_lowering(self):
        d = self.start()
        self.run_at(d, 50.0, 60)
        throttled = self.uw(PL1)
        self.assertLess(throttled, FW_PL1)
        seen = [(throttled,)] + self.run_at(d, 61.0, 200)
        self.assertEqual(d.state, "emergency")
        self.assert_never_rises(seen)
        self.assertEqual(self.uw(PL1), 8_500_000)                      # the blob's lowest PL1: the controller still counts
        d.stop()
        self.assertEqual((self.uw(PL1), self.uw(PL2)), (FW_PL1, FW_PL2))

    def test_el2_a_limit_above_the_firmware_value_comes_down_to_it(self):
        d = self.start()
        self.run_at(d, 40.0, 5)
        self.assertEqual((self.uw(PL1), self.uw(PL2)), (30_000_000, 61_000_000))   # the blob is above the firmware here
        self.run_at(d, 61.0, 12)
        self.assertEqual(d.state, "emergency")
        self.assertLessEqual(self.uw(PL1), FW_PL1)
        self.assertEqual(self.uw(PL2), FW_PL2)
        out = {o["channel"]: o for o in self.status()["outputs"]}
        self.assertEqual(out["0B7B5350/52"]["target"], "emergency: only lowered")
        self.assertEqual(out["0B7B5350/52"]["value_w"], 50.0)
        d.stop()

    def test_el3_cooling_down_raises_nothing_until_control_is_back(self):
        d = self.start()
        self.run_at(d, 50.0, 60)
        self.run_at(d, 61.0, 15)
        self.assertEqual(d.state, "emergency")
        low = (self.uw(PL1), self.uw(PL2))
        seen = self.run_at(d, 30.0, 59, watch=(PL1, PL2))             # the blob releases its controller here
        self.assertEqual(d.state, "emergency")
        self.assert_never_rises([low] + seen)
        self.run_at(d, 30.0, 5)
        self.assertEqual(d.state, "control")
        self.assertEqual((self.uw(PL1), self.uw(PL2)), (30_000_000, 61_000_000))
        self.assertNotIn("changed by another process", self.out.getvalue())
        d.stop()

    def test_el4_a_second_emergency_starts_from_what_is_in_force_then(self):
        d = self.start()
        self.run_at(d, 50.0, 60)
        self.run_at(d, 61.0, 200)                                      # down to the blob's lowest PL1
        self.run_at(d, 30.0, 80)                                       # recovered, released
        self.assertEqual((d.state, self.uw(PL1)), ("control", 30_000_000))
        break_read(self.fs, SKIN_FILE)                                 # a second emergency, with a cool device
        for _ in range(61):
            d.cycle(self.t)
            self.t += 1000
        self.assertEqual((d.state, self.uw(PL1)), ("emergency", FW_PL1))      # no memory of the first one
        d.stop()


class LostSensorTest(Base):
    def test_el5_a_lost_sensor_never_loosens_the_limit(self):
        d = self.start()
        self.run_at(d, 50.0, 60)
        throttled = self.uw(PL1)
        break_read(self.fs, SKIN_FILE)
        seen = [(throttled,)]
        for _ in range(200):
            d.cycle(self.t)
            self.t += 1000
            seen.append((self.uw(PL1),))
        self.assertEqual(d.state, "emergency")
        self.assert_never_rises(seen)
        self.assertLess(self.uw(PL1), throttled + 1)
        d.stop()
        self.assertEqual(self.uw(PL1), FW_PL1)

    def test_el6_a_lost_sensor_during_a_heat_emergency_does_not_end_it(self):
        """Before 29.11.2026 the skin rule recovered on no reading at all and the daemon wrote released limits for a cycle."""
        d = self.start()
        self.run_at(d, 50.0, 60)
        self.run_at(d, 61.0, 15)
        low = self.uw(PL1)
        break_read(self.fs, SKIN_FILE)
        for _ in range(300):
            d.cycle(self.t)
            self.t += 1000
            self.assertEqual(d.state, "emergency", self.t)
            self.assertLessEqual(self.uw(PL1), low)
        mend_read(self.fs, SKIN_FILE, 40000)
        self.run_at(d, 40.0, 62)
        self.assertEqual(d.state, "control")
        d.stop()


class SleepYieldForeignTest(Base):
    def enter(self, d):
        self.run_at(d, 50.0, 60)
        self.run_at(d, 61.0, 40)
        self.assertEqual(d.state, "emergency")
        return self.uw(PL1)

    def test_el7_sleep_in_an_emergency_restores_and_the_ceiling_stays(self):
        d = self.start()
        low = self.enter(d)
        d.before_sleep()
        self.assertEqual((self.uw(PL1), self.uw(PL2)), (FW_PL1, FW_PL2))        # FR-S1
        d.after_resume(self.t)
        self.run_at(d, 40.0, 3)                                                  # cool after the sleep, still in emergency
        self.assertEqual(d.state, "emergency")
        self.assertLessEqual(self.uw(PL1), low + 200_000)
        d.stop()

    def test_el8_a_foreign_raise_is_taken_back_a_foreign_cut_is_left(self):
        d = self.start()
        low = self.enter(d)
        self.fs.write(PL1, 55_000_000)
        self.run_at(d, 61.0, 1)
        self.assertLessEqual(self.uw(PL1), low)
        self.fs.write(PL1, 5_000_000)
        self.run_at(d, 61.0, 5)
        self.assertEqual(self.uw(PL1), 5_000_000)
        self.assertEqual(d.state, "emergency")
        d.stop()

    def test_el9_a_daemon_that_yielded_stays_away_when_it_gets_hot(self):
        d = self.start()
        self.run_at(d, 40.0, 2)
        for _ in range(3):
            self.fs.write(PL1, 12_000_000)
            self.run_at(d, 40.0, 1)
        self.assertEqual(d.state, "yielded")
        self.fs.write(PL1, 44_000_000)                                           # the other writer's value
        self.run_at(d, 61.0, 30)
        self.assertEqual((d.state, self.uw(PL1)), ("yielded", 44_000_000))
        self.run_at(d, 40.0, 90)
        self.assertEqual((d.state, self.uw(PL1)), ("yielded", 44_000_000))
        d.stop()

    def test_el10_dry_run_writes_nothing_in_an_emergency(self):
        d = self.start("--dry-run")
        self.run_at(d, 61.0, 20)
        self.assertEqual(d.state, "emergency")
        self.assertEqual((self.uw(PL1), self.uw(PL2)), (FW_PL1, FW_PL2))
        d.stop()


class MmioPathTest(Base):
    """EL-11: where the firmware left the MMIO copy off, its values are not in force and do not count as limits. The fake's
    disabled copy holds 5 and 6 W, below everything the blob computes."""

    def setUp(self):
        super().setUp()
        self.zone = self.fs.add_mmio_zone("module", enabled=0, pl1_uw=5_000_000, pl2_uw=6_000_000)
        self.fs.add_msr()

    def mmio(self):
        return (self.uw(MMIO_PL1), self.uw(MMIO_PL2), self.fs.read(f"{self.zone}/enabled"))

    def test_el11_a_disabled_firmware_copy_is_no_ceiling_and_stays_enabled(self):
        d = self.start()
        self.assertEqual(d.pl_path.kind, "mmio")
        self.run_at(d, 40.0, 5)
        self.assertEqual(self.mmio(), (30_000_000, 61_000_000, "1"))
        self.run_at(d, 61.0, 40)
        self.assertEqual(d.state, "emergency")
        low = self.mmio()
        self.assertGreaterEqual(low[0], 8_500_000)                       # not the disabled copy's 5 W
        self.assertEqual(low[1:], (61_000_000, "1"))                     # nor its 6 W; the copy stays in force
        d.before_sleep()
        self.assertEqual(self.mmio(), (5_000_000, 6_000_000, "0"))       # FR-S1
        d.after_resume(self.t)
        self.run_at(d, 61.0, 2)
        self.assertEqual(self.mmio(), low)                               # in force again, nothing taken from the disabled copy
        d.stop()
        self.assertEqual(self.mmio(), (5_000_000, 6_000_000, "0"))


class ThrottleCapTest(unittest.TestCase):
    """EL-13: a frequency cap can only get tighter in an emergency."""

    def setUp(self):
        self.fs = FakeSys()
        self.fs.add_cpufreq(policies=((0, "0-3"),), lo=400000, hi=4000000)
        self.park = ChannelRef(THROTTLE, 62)
        self.stage = ThrottleStage(self.fs.root, [self.park])

    def tearDown(self):
        self.fs.cleanup()

    def cap(self) -> int:
        return int(self.fs.read(P0))

    def test_el13_a_released_request_does_not_release_the_cap(self):
        self.stage.apply({self.park: 50})
        self.stage.begin_emergency()
        self.stage.lower({self.park: 100})
        self.assertEqual(self.cap(), 2000000)
        self.stage.lower({self.park: 30})
        self.assertEqual(self.cap(), 1200000)
        self.stage.lower({})                                            # no request at all
        self.assertEqual(self.cap(), 1200000)

    def test_el13_the_cap_comes_back_after_a_restore_and_a_foreign_raise_is_taken_back(self):
        self.stage.apply({self.park: 50})
        self.stage.begin_emergency()
        self.stage.lower({self.park: 50})
        for written_by_others in (4000000, 3000000):                    # the restore before a sleep, then another writer
            self.fs.write(P0, written_by_others)
            self.stage.forget()
            self.stage.lower({self.park: 100})
            self.assertEqual(self.cap(), 2000000, written_by_others)


class StageTest(unittest.TestCase):
    """EL-12: held outputs and the PL3 register in OutputStage.lower."""

    def setUp(self):
        self.fs = FakeSys()
        self.fs.add_msr({0x615: 0x8000 | 95 * 8})                       # 95 W, enable bit set
        self.stage = OutputStage(self.fs.root, {}, pl3=True, pl4=True)
        self.pl4, self.pl3 = ChannelRef(LIMITS, 53), ChannelRef(LIMITS, 59)

    def tearDown(self):
        self.fs.cleanup()

    def pl3_w(self) -> float:
        return (msr.read(self.fs.root, msr.PL3_CONTROL) & msr.PL3_LIMIT_MASK) / 8

    def test_el12_a_held_output_comes_down_to_the_firmware_value_only(self):
        snapshot = {t.snapshot_key: str(86_000_000) for r, t in self.stage.targets.items() if r == self.pl4}
        snapshot[self.stage.targets[self.pl3].snapshot_key] = f"{0x8000 | 95 * 8:#018x}"
        self.stage.apply({self.pl4: 109000, self.pl3: 130000})
        self.assertEqual((int(self.fs.read(PL4)), self.pl3_w()), (109_000_000, 130.0))
        self.stage.lower({self.pl4: 20000, self.pl3: 20000}, frozenset({self.pl4, self.pl3}), snapshot)
        self.assertEqual((int(self.fs.read(PL4)), self.pl3_w()), (86_000_000, 95.0))
        self.assertEqual(msr.read(self.fs.root, msr.PL3_CONTROL) & 0x8000, 0x8000)

    def test_el12_a_failing_write_is_logged_once(self):
        from unittest import mock
        self.stage.apply({self.pl4: 105000})
        self.stage.begin_emergency()
        self.stage.drain_events()
        with mock.patch("surface_power.adapters.outputs._write", side_effect=OSError("refused")):
            for _ in range(30):
                self.stage.lower({self.pl4: 40000}, frozenset(), {})
        self.assertEqual([p for p, text in self.stage.drain_events() if "write failed in the emergency" in text], ["error"])

    def test_el12_a_firmware_value_of_zero_means_no_firmware_limit(self):
        snapshot = {self.stage.targets[self.pl4].snapshot_key: "0"}
        self.stage.apply({self.pl4: 105000})
        self.stage.lower({self.pl4: 105000}, frozenset(), snapshot)
        self.assertEqual(int(self.fs.read(PL4)), 105_000_000)
        self.stage.lower({self.pl4: 40000}, frozenset(), snapshot)
        self.assertEqual(int(self.fs.read(PL4)), 40_000_000)


if __name__ == "__main__":
    unittest.main()
