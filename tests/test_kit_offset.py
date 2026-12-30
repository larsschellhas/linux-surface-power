"""S6, the sensor offset test of the tester kit (spec tester-kit.md 6.6, plan F15): the frames, the verdicts, the restore, the locks."""
import io
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import helpers
from fakemachine import FakeMachine
from test_kit_run import YES, KitRun

from surface_power.adapters import fan
from surface_power.loader import parser
from surface_power.tools import check
from surface_power.tools.kit import chain, offset, result, system


class Ec:
    """A fake debug device: sensor 9 reads `base + offset` once `handles` is True; frames are recorded."""

    def __init__(self, base=2981, handles=True, mask=0x01FF, accept=True, drift=0):
        self.base, self.handles, self.mask, self.accept, self.drift = base, handles, mask, accept, drift
        self.offset_units = 0
        self.sent, self.reads = [], 0
        self.zero_ok = True

    def can_write(self):
        return True

    def read(self, tc, cid, iid=1, tid=1, capacity=64):
        if (tc, cid) == (0x03, 0x04):
            return self.mask.to_bytes(2, "little")
        self.reads += 1
        shift = self.offset_units if self.handles else 0
        return (self.base + shift + self.drift * self.reads).to_bytes(2, "little")

    def send(self, tc, cid, iid, payload, tid=1):
        self.sent.append((tc, cid, iid, bytes(payload)))
        import struct
        units = round(struct.unpack("<f", payload[1:5])[0] * 10)
        if units == 0 and not self.zero_ok:
            return False
        if not self.accept and units != 0:
            return False
        self.offset_units = units
        return True


class FakeUndo:
    def __init__(self):
        self.pending = []

    def push(self, cmd):
        self.pending.append(cmd)
        return cmd

    def drop(self, cmd):
        self.pending.remove(cmd)


def run(ec, undo=None, path=None):
    undo = undo or FakeUndo()
    path = path or offset.DebugPath(ec, "/repo/src", "/dev/surface/aggregator")
    out = offset.test(path, undo, sleep=lambda s: None, say=lambda t: None)
    return out, undo


class Frames(unittest.TestCase):
    def test_the_frames_are_the_daemons_own_and_only_for_sensor_9(self):
        ec = Ec()
        run(ec)
        spec = fan.spec_for(offset.CHANNEL)
        up, zero = fan.frame_for(spec, 20), fan.neutral_frame(spec)
        self.assertEqual(ec.sent, [(fan.TC_TMP, 0x24, 9, up.payload), (fan.TC_TMP, 0x24, 9, zero.payload)])
        self.assertEqual(up.payload[0], 9)
        self.assertEqual(spec.iid, 9)

    def test_the_test_value_is_inside_every_range_the_blobs_and_the_kernel_use(self):
        self.assertLessEqual(offset.TEST_UNITS / 10, 2.5)       # the corpus' largest table sum
        self.assertLessEqual(offset.TEST_UNITS / 10, 5.0)       # kernel#212 clamps at +-5 K


class Verdicts(unittest.TestCase):
    def test_an_offset_that_acts_passes_and_everything_is_back(self):
        ec = Ec()
        out, undo = run(ec)
        self.assertEqual(out["status"], "passed", out["summary"])
        self.assertEqual(ec.offset_units, 0)
        self.assertEqual(undo.pending, [])
        self.assertEqual(out["details"]["verdict"], "acts")

    def test_a_firmware_without_a_handler_gives_no_effect_and_is_not_an_error(self):
        out, undo = run(Ec(handles=False))
        self.assertEqual(out["status"], "not-passed")
        self.assertIn("no effect", out["summary"])
        self.assertEqual(undo.pending, [])

    def test_a_drifting_reading_gives_no_verdict(self):
        out, _ = run(Ec(handles=False, drift=3))             # +0.3 K per reading: 12 readings drift by 3.6 K
        self.assertEqual(out["status"], "not-passed")
        self.assertIn("no verdict", out["summary"])

    def test_a_shift_of_the_wrong_size_gives_no_verdict(self):
        ec = Ec()
        ec.send = lambda *a, **k: (setattr(ec, "offset_units", 0 if a[3][1:5] == bytes(4) else 45), True)[1]
        out, _ = run(ec)
        self.assertEqual(out["status"], "not-passed")
        self.assertIn("no verdict", out["summary"])

    def test_judge_borders(self):
        self.assertEqual(offset.judge(30.0, 32.0, 30.0)[0], "acts")
        self.assertEqual(offset.judge(30.0, 31.1, 30.0)[0], "unclear")
        self.assertEqual(offset.judge(30.0, 30.4, 30.0)[0], "none")
        self.assertEqual(offset.judge(30.0, 33.0, 30.0)[0], "unclear")
        self.assertEqual(offset.judge(30.0, 32.0, 32.0)[0], "unclear")


class Safety(unittest.TestCase):
    def test_a_refused_request_is_followed_by_zero_and_is_not_passed(self):
        ec = Ec(accept=False)
        out, undo = run(ec)
        self.assertEqual(out["status"], "not-passed")
        self.assertEqual(ec.offset_units, 0)
        self.assertEqual(len(ec.sent), 2)
        self.assertEqual(undo.pending, [])

    def test_a_zero_that_cannot_be_sent_fails_the_stage_and_keeps_the_undo(self):
        ec = Ec()
        ec.zero_ok = False
        out, undo = run(ec)
        self.assertEqual(out["status"], "failed")
        self.assertEqual(len(undo.pending), 1)
        self.assertEqual(len(ec.sent), 3)                      # up, zero, one retry of zero

    def test_a_controller_that_answers_nothing_and_does_not_move_is_a_result_not_a_failure(self):
        ec = Ec(accept=False, handles=False)                   # no handler: neither request is acknowledged
        ec.zero_ok = False
        out, undo = run(ec)
        self.assertEqual(out["status"], "not-passed")
        self.assertEqual(out["details"]["verdict"], "unanswered")
        self.assertEqual(undo.pending, [])
        self.assertEqual(len(ec.sent), 3)                      # up, zero, one retry of zero

    def test_no_answer_and_a_moving_reading_is_still_a_failure_with_the_undo_kept(self):
        ec = Ec(accept=False, handles=False, drift=20)         # nothing acknowledged, but the readings run away
        ec.zero_ok = False
        out, undo = run(ec)
        self.assertEqual(out["status"], "failed")
        self.assertEqual(len(undo.pending), 1)

    def test_the_undo_is_on_the_stack_before_the_first_write(self):
        ec, order = Ec(), []
        undo = FakeUndo()
        original = undo.push
        undo.push = lambda cmd: (order.append(("push", len(ec.sent))), original(cmd))[1]
        run(ec, undo)
        self.assertEqual(order, [("push", 0)])

    def test_a_kill_between_the_writes_leaves_the_undo_pending(self):
        ec, undo = Ec(), FakeUndo()

        def killed(seconds):
            if ec.offset_units:
                raise KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            offset.test(offset.DebugPath(ec, "/r/src", "/d"), undo, sleep=killed, say=lambda t: None)
        self.assertEqual(len(undo.pending), 1)

    def test_nothing_is_written_when_sensor_9_is_not_in_the_controllers_list(self):
        ec = Ec(mask=0x00FF)
        out, _ = run(ec)
        self.assertEqual(out["status"], "not-passed")
        self.assertEqual(ec.sent, [])

    def test_nothing_is_written_when_sensor_9_cannot_be_read(self):
        ec = Ec()
        ec.read = lambda tc, cid, iid=1, tid=1, capacity=64: ((0x01FF).to_bytes(2, "little") if cid == 0x04 else None)
        out, _ = run(ec)
        self.assertEqual(out["status"], "not-passed")
        self.assertEqual(ec.sent, [])

    def test_the_undo_command_is_one_fresh_interpreter_that_sends_the_neutral_frame(self):
        argv = offset.zero_command("/repo/src", "/nonexistent/cdev")
        self.assertEqual(argv[:2], [sys.executable, "-c"])
        self.assertIn("neutral_frame", argv[2])
        env = {**os.environ, "PYTHONPATH": ""}
        src = os.path.join(chain.REPO, "src")
        done = subprocess.run(offset.zero_command(src, "/nonexistent/cdev"), capture_output=True, text=True, env=env)
        self.assertEqual(done.returncode, 1)                    # no device: the frame is not sent, and nothing crashed
        self.assertEqual(done.stderr, "")


class KernelPath(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.hw = os.path.join(self.tmp.name, "sys/class/hwmon/hwmon3")
        os.makedirs(self.hw)
        for name, text in (("name", "surface_thermal"), ("temp9_input", "31500"), ("temp9_offset", "0")):
            with open(os.path.join(self.hw, name), "w") as f:
                f.write(text)

    def test_found_only_with_the_offset_attribute(self):
        self.assertEqual(offset.kernel_path(self.tmp.name), (os.path.join(self.hw, "temp9_input"), os.path.join(self.hw, "temp9_offset")))
        os.remove(os.path.join(self.hw, "temp9_offset"))
        self.assertIsNone(offset.kernel_path(self.tmp.name))

    def test_a_hwmon_of_another_name_is_not_taken(self):
        with open(os.path.join(self.hw, "name"), "w") as f:
            f.write("coretemp")
        self.assertIsNone(offset.kernel_path(self.tmp.name))

    def test_the_kernel_path_writes_millidegrees_and_sets_zero(self):
        temp, off = offset.kernel_path(self.tmp.name)
        path = offset.KernelOffsetPath(temp, off)
        self.assertIsNone(path.ready())
        self.assertEqual(path.read(), 31.5)
        self.assertTrue(path.write(20))
        with open(off) as f:
            self.assertEqual(f.read(), "2000")
        subprocess.run(path.undo(), check=True)
        with open(off) as f:
            self.assertEqual(f.read().strip(), "0")


class Locks(unittest.TestCase):
    def test_s6_locks_only_itself_and_the_module_chain_is_unchanged(self):
        with tempfile.TemporaryDirectory() as root:
            m = chain.Markers(root)
            m.failed("S6", "x")
            self.assertEqual(sorted(chain.Markers(root).locks()), ["S6"])
            m2 = chain.Markers(root)
            m2.failed("S4", "y")
            self.assertEqual(sorted(chain.Markers(root).locks()), ["S4", "S5", "S6"])

    def test_a_killed_run_during_s6_locks_it_and_a_clean_end_does_not(self):
        with tempfile.TemporaryDirectory() as root:
            m = chain.Markers(root)
            m.begin("S6")
            self.assertEqual(chain.Markers(root).locks().keys(), {"S6"})
            m.run_ended_cleanly()
            self.assertEqual(chain.Markers(root).locks(), {})

    def test_the_running_run_is_not_locked_by_its_own_marker(self):
        with tempfile.TemporaryDirectory() as root:
            m = chain.Markers(root)
            m.begin("S6")
            self.assertEqual(m.locks(), {})


class Firmware(unittest.TestCase):
    def test_the_version_is_read_from_the_serial_device(self):
        with tempfile.TemporaryDirectory() as root:
            d = os.path.join(root, "sys/bus/serial/devices/serial0-0/sam")
            os.makedirs(d)
            with open(os.path.join(d, "firmware_version"), "w") as f:
                f.write("7.100.139\n")
            self.assertEqual(system.sam_firmware(root), "7.100.139")
            with open(os.path.join(d, "firmware_version"), "w") as f:
                f.write("garbage\n")
            self.assertIsNone(system.sam_firmware(root))
            self.assertIsNone(system.sam_firmware(os.path.join(root, "none")))


class WholeRun(KitRun):
    """The kit's run on the fake machine, with a blob that has the output and a fake controller."""

    def go_with_offset(self, answers, ec):
        c = self.check_object(answers)
        c.offset_reason = lambda: None
        c.offset_path = lambda: offset.DebugPath(ec, "/r/src", "/d")
        agreed = c.ask_everything()
        interrupted = None if agreed is None else check.run_all(c, agreed)
        return c, agreed, interrupted

    def test_s6_runs_after_the_consent_word_and_leaves_nothing_behind(self):
        ec = Ec()
        for name in ("SETTLE_S", "TICK_S"):
            patcher = mock.patch.object(offset, name, 0)
            patcher.start()
            self.addCleanup(patcher.stop)
        c, agreed, interrupted = self.go_with_offset({**YES, "sensor offset": "offset"}, ec)
        self.assertTrue(agreed["offset"])
        self.assertEqual(self.statuses(c)["S6"], "passed", c.out.getvalue()[-900:])
        self.assertEqual(ec.offset_units, 0)
        self.assert_everything_undone(c)
        self.assertEqual(c.markers.locks(), {})

    def test_without_the_word_nothing_is_written(self):
        ec = Ec()
        c, agreed, _ = self.go_with_offset({**YES, "sensor offset": ""}, ec)
        self.assertFalse(agreed["offset"])
        self.assertEqual(self.statuses(c)["S6"], "skipped")
        self.assertEqual(ec.sent, [])

    def test_yes_never_answers_the_offset_question(self):
        ec = Ec()
        c = self.check_object({"I accept": "I accept"}, assume_yes=True)
        c.offset_reason = lambda: None
        c.offset_path = lambda: offset.DebugPath(ec, "/r/src", "/d")
        agreed = c.ask_everything()
        self.assertFalse(agreed["offset"])
        self.assertEqual(ec.sent, [])

    def test_the_output_is_found_in_the_controller_lines_as_the_firmware_blobs_have_it(self):
        # Real blobs name 509 only as the output of a line; the channel section lists the power limits alone.
        ref = (offset.CHANNEL.guid, offset.CHANNEL.channel)
        blob = helpers.BlobBuilder().line("026CCFCC-A52A-4DB1-8B49-D2BAAFCAD329", 1, [], [ref], [0])
        c = self.check_object(YES)
        with mock.patch.object(check.system, "blob", return_value=({}, parser.parse_text(blob.text()))):
            c.offset_reason()
        self.assertTrue(c.offset_blob)

    def test_a_blob_without_the_output_skips_with_the_reason(self):
        c = self.check_object({**YES, "sensor offset": "offset"})
        agreed = c.ask_everything()
        self.assertFalse(agreed["offset"])
        self.assertIn("no sensor offset output", c.result.stages["S6"]["summary"])
        self.assertNotIn("Sensor offset test", "".join(c.asked))

    def test_s6_does_not_run_while_programs_that_write_are_active(self):
        ec = Ec()
        c = self.check_object({**YES, "sensor offset": "offset"})
        c.offset_reason = lambda: None
        c.offset_path = lambda: offset.DebugPath(ec, "/r/src", "/d")
        agreed = c.ask_everything()
        c.writers_quiet = False
        c.offset_stage()
        self.assertEqual(c.result.stages["S6"]["status"], "skipped")
        self.assertEqual(ec.sent, [])
        self.assertTrue(agreed["offset"])


class Stages(unittest.TestCase):
    def test_s6_is_a_stage_of_the_result_and_of_the_evaluation(self):
        self.assertIn("S6", dict(result.STAGES))
