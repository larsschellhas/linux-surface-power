"""Thermal actions (spec outputs 7) and the daemon's backstop (spec supervisor 4.3): that a hibernate or shutdown request is really
carried out. Test IDs TA-n are those of spec outputs 7. No real command is run: the runner is a list."""
import io
import os
import tempfile
import unittest

from fakesys import FakeSys
from helpers import SYSTEM, TEMP, VN, BlobBuilder, G
from test_daemon import LIMITS, blob_text

from surface_power import daemon, monitor
from surface_power.adapters import actions
from surface_power.engine.graph import build_graph, feeding
from surface_power.loader import parser
from surface_power.loader.model import ChannelRef

HIB, SUS = "systemctl hibernate --check-inhibitors=no", "systemctl suspend --check-inhibitors=no"
OFF, FORCE = "systemctl poweroff --check-inhibitors=no", "systemctl poweroff --force"
HOT, CRT = {actions.HOT: 2, actions.CRT: 1}, {actions.HOT: 2, actions.CRT: 2}
CALM = {actions.HOT: 1, actions.CRT: 1}


class ChainTest(unittest.TestCase):
    def setUp(self):
        self.calls, self.refused, self.now = [], set(), 0
        self.t = actions.ThermalActions(runner=self.run_command)
        self.times = []

    def run_command(self, cmd):
        self.calls.append(" ".join(cmd))
        self.times.append(self.now)
        return self.calls[-1] not in self.refused

    def run_for(self, seconds, values, armed=True):
        events = []
        for _ in range(seconds):
            events += self.t.step(self.now, values, armed=armed)
            self.now += 1000
        return events

    def test_ta1_a_request_held_for_5_s_runs_the_first_command(self):
        self.run_for(5, HOT)
        self.assertEqual(self.calls, [])
        self.run_for(1, HOT)
        self.assertEqual((self.calls, self.times), ([HIB], [5000]))

    def test_ta2_a_command_without_effect_is_followed_by_the_next_one(self):
        """systemctl returns once the job is queued: accepted does not mean asleep."""
        events = self.run_for(200, HOT)
        self.assertEqual(self.calls[:5], [HIB, SUS, OFF, FORCE, FORCE])
        self.assertEqual(self.times[:5], [5000, 35000, 65000, 95000, 125000])
        self.assertTrue(any("had no effect" in text for _p, text in events))

    def test_ta3_a_refused_command_is_followed_in_the_next_cycle(self):
        self.refused = {HIB}
        self.run_for(10, HOT)
        self.assertEqual((self.calls, self.times), ([HIB, SUS], [5000, 6000]))

    def test_ta4_when_everything_is_refused_the_last_command_is_repeated_every_30_s(self):
        self.refused = {HIB, SUS, OFF, FORCE}
        self.run_for(100, HOT)
        self.assertEqual(self.calls, [HIB, SUS, OFF, FORCE, FORCE, FORCE, FORCE])
        self.assertEqual(self.times, [5000, 6000, 7000, 8000, 38000, 68000, 98000])

    def test_ta5_after_real_sleep_a_request_that_still_holds_starts_again(self):
        self.run_for(8, HOT)
        self.t.slept()
        self.run_for(8, HOT)
        self.assertEqual((self.calls, self.times), ([HIB, HIB], [5000, 13000]))

    def test_ta6_a_short_gap_in_the_request_does_not_restart_the_chain_a_long_one_does(self):
        self.run_for(8, HOT)
        self.run_for(50, CALM)
        self.run_for(8, HOT)
        self.assertEqual(self.calls, [HIB, SUS])
        self.run_for(61, CALM)
        self.run_for(8, HOT)
        self.assertEqual(self.calls, [HIB, SUS, HIB])

    def test_ta7_critical_wins_and_powers_off(self):
        self.run_for(130, CRT)
        self.assertEqual(self.calls[:3], [OFF, FORCE, FORCE])
        self.assertEqual(self.times[:3], [5000, 65000, 125000])
        self.assertNotIn(HIB, self.calls)

    def test_ta8_a_critical_request_during_a_hot_one_powers_off_at_once(self):
        self.run_for(8, HOT)
        self.run_for(6, CRT)
        self.assertEqual((self.calls, self.times), ([HIB, OFF], [5000, 13000]))

    def test_ta9_unarmed_only_says_it_once(self):
        events = self.run_for(100, CRT, armed=False)
        self.assertEqual(self.calls, [])
        self.assertEqual(len([e for e in events if "not armed" in e[1]]), 1, events)

    def test_ta10_a_command_may_not_outlast_the_watchdog(self):
        with open(os.path.join(os.path.dirname(__file__), "..", "packaging", "systemd", "surface-powerd.service")) as f:
            watchdog = int(next(x for x in f if x.startswith("WatchdogSec=")).split("=")[1])
        self.assertLess(actions.TIMEOUT_S, watchdog / 2)


def computed_blob():
    """Like the Pro 8: the controller regulates on a computed value (here a copy of TEMP/509), not on the sensor itself."""
    b = BlobBuilder()
    b.input_channel(TEMP, 509, 3681, 2731)
    b.output_channel(LIMITS, 51, 25000, 31000, 7500)
    b.line(G["pass_through"], 20, [(TEMP, 509)], [(VN, 20)], [3000])
    b.line(G["pid_sets"], 21, [(VN, 20), (SYSTEM, 1)], [(VN, 1)], [20, 7, 15, 4, 0], divider=1, stage=1)
    for st in range(7):
        b.line(G["pid_parameter_set"], 21, [], [], [21, st, st, 30000, 30001, 7500, 21000, 3211, 10, 40, 100, 0.4])
    b.line(G["min_max"], 3, [(VN, 1)], [(LIMITS, 51)], [30000, 8500, 15000, 0], stage=2)
    return b.text()


class DaemonTest(unittest.TestCase):
    PL1 = "sys/class/powercap/intel-rapl:0/constraint_0_power_limit_uw"
    S509 = "sys/class/hwmon/hwmon2/temp9_input"

    def setUp(self):
        self.fs = FakeSys()
        self.run = tempfile.TemporaryDirectory()
        self.state = tempfile.TemporaryDirectory()
        self.blob = os.path.join(self.run.name, "blob.txt")
        self.calls = []
        self.t = 0
        self.fs.write(self.S509, 30000)

    def tearDown(self):
        self.fs.cleanup()
        self.run.cleanup()
        self.state.cleanup()

    def start(self, text, flag="--control"):
        with open(self.blob, "w") as f:
            f.write(text)
        args = ["--root", self.fs.root, "--blob", self.blob, "--run-dir", self.run.name, "--state-dir", self.state.name,
                "--no-ec", flag]
        d = daemon.Daemon(daemon.parse_args(args), monitor.Journal(stream=io.StringIO()))
        d.actions.runner = lambda cmd: self.calls.append((self.t, " ".join(cmd))) or True
        return d

    def go(self, d, seconds, celsius=None):
        if celsius is not None:
            self.fs.write(self.S509, int(celsius * 1000))
        for _ in range(seconds):
            d.cycle(self.t)
            self.t += 1000

    def test_ta11_the_sensor_behind_a_computed_process_value_is_watched(self):
        d = self.start(computed_blob())
        self.assertEqual([r.channel for r in d.guard.skin], [509])
        self.go(d, 20, 61)
        self.assertEqual(d.state, "emergency")
        d.stop()

    def test_ta12_losing_that_sensor_raises_nothing_and_ends_in_an_emergency(self):
        """Before 29.11.2026: the limit was released after 60 s and the daemon stayed in control."""
        d = self.start(computed_blob())
        self.go(d, 400, 52)
        low = int(self.fs.read(self.PL1))
        self.assertLess(low, 25_000_000)
        os.remove(self.fs.path(self.S509))
        for _ in range(180):
            self.go(d, 1)
            self.assertLessEqual(int(self.fs.read(self.PL1)), low, self.t)
        self.assertEqual(d.state, "emergency")
        d.stop()

    def test_ta13_without_a_request_of_the_blob_the_backstop_hibernates_hot_skin(self):
        d = self.start(blob_text())                      # this blob has no thermal outputs
        self.go(d, 29, 61)
        self.assertEqual(self.calls, [])
        self.go(d, 10)
        self.assertEqual([c for _t, c in self.calls], [HIB])
        self.assertLessEqual(self.calls[0][0], 36000)
        self.go(d, 60)                                   # the fake does not sleep: the chain goes on
        self.assertEqual([c for _t, c in self.calls], [HIB, SUS, OFF])
        d.stop()

    def test_ta14_the_backstop_stays_quiet_below_60_degrees_and_for_a_reading_no_skin_has(self):
        d = self.start(blob_text())
        self.go(d, 120, 59)
        self.go(d, 120, 200)
        self.assertEqual(self.calls, [])
        d.stop()

    def test_ta15_the_backstop_is_not_armed_in_a_dry_run(self):
        d = self.start(blob_text(), flag="--dry-run")
        self.go(d, 120, 61)
        self.assertEqual(self.calls, [])
        d.stop()

    def test_ta16_after_real_sleep_hot_skin_is_acted_on_again(self):
        d = self.start(blob_text())
        self.go(d, 40, 61)
        d.before_sleep()
        d.slept()
        d.after_resume(self.t)
        self.go(d, 29)
        self.assertEqual(len(self.calls), 1)             # the 30 s of the backstop start anew
        self.go(d, 10)
        self.assertEqual([c for _t, c in self.calls], [HIB, HIB])
        d.stop()

    def test_ta17_a_failing_write_does_not_keep_the_action_from_starting(self):
        d = self.start(blob_text())
        self.go(d, 40, 61)
        self.calls.clear()

        def broken(*_a, **_k):
            raise RuntimeError("a write that fails")
        d.outputs.apply = d.outputs.lower = broken
        d.actions.slept()
        with self.assertRaises(RuntimeError):
            for _ in range(10):
                self.go(d, 1)
        d.actions.runner = lambda cmd: self.calls.append((self.t, " ".join(cmd))) or True
        for _ in range(8):
            with self.assertRaises(RuntimeError):
                d.cycle(self.t)
            self.t += 1000
        self.assertIn(HIB, [c for _t, c in self.calls])


class FeedingTest(unittest.TestCase):
    def test_the_way_back_goes_through_internal_nodes(self):
        graph = build_graph(parser.parse_text(computed_blob()), "classic")
        process = graph.controllers[0].line.inputs[0]
        self.assertTrue(process.internal)
        self.assertEqual(feeding(process, graph.parsed.algorithms), {ChannelRef(TEMP, 509)})


if __name__ == "__main__":
    unittest.main()
