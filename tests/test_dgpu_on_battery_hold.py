"""`1FB53D4C/31` (on battery, Laptop Studio dGPU blobs) keeps its last value too (spec inputs 7.2, plan B25).

Test IDs DB-n. Fake sysfs only."""
import os
import unittest

from fakesys import FakeSys

from surface_power.adapters import inputs as inp
from surface_power.loader.model import ChannelRef

REF = ChannelRef(inp.STATE, 31)
ONLINE = "sys/class/power_supply/ADP1/online"


class HoldTest(unittest.TestCase):
    def setUp(self):
        self.fs = FakeSys()                                      # on AC: 0
        self.src = inp.DgpuOnBattery(self.fs.root)

    def tearDown(self):
        self.fs.cleanup()

    def value(self, t):
        return self.src.read(t)[REF]

    def test_db1_an_unreadable_power_source_is_held_for_60_s(self):
        self.assertEqual((self.value(0), self.src.held), (0, set()))
        os.remove(self.fs.path(ONLINE))
        for t in (1000, 60999):
            self.assertEqual((self.value(t), self.src.held), (0, {REF}), t)
        self.assertEqual((self.value(61000), self.src.held), (None, set()))
        self.assertIsNone(self.value(62000))

    def test_db2_the_value_comes_back_with_the_source(self):
        self.value(0)
        os.remove(self.fs.path(ONLINE))
        self.assertEqual(self.value(1000), 0)
        self.fs.write(ONLINE, 0)                                 # unplugged while it was gone
        self.assertEqual((self.value(2000), self.src.held), (1, set()))
        os.remove(self.fs.path(ONLINE))
        self.assertEqual((self.value(3000), self.src.held), (1, {REF}))   # the new hold starts from the new value

    def test_db3_nothing_to_hold_before_a_first_value_or_after_a_resume(self):
        os.remove(self.fs.path(ONLINE))
        self.assertEqual((self.value(0), self.src.held), (None, set()))
        self.fs.write(ONLINE, 1)
        self.assertEqual(self.value(1000), 0)
        os.remove(self.fs.path(ONLINE))
        self.assertEqual(self.value(2000), 0)
        self.src.reset_hold()
        self.assertEqual((self.value(3000), self.src.held), (None, set()))

    def test_db4_the_hold_is_said_once_and_the_end_too(self):
        self.value(0)
        os.remove(self.fs.path(ONLINE))
        for t in (1000, 2000, 61000):
            self.value(t)
        events = self.src.drain_events()
        self.assertEqual([prio for prio, _ in events], ["warning", "warning"])
        self.assertIn("holding its last value for up to 60 s", events[0][1])
        self.assertIn("still cannot be read after 60 s", events[1][1])
        self.assertEqual(self.src.drain_events(), [])


if __name__ == "__main__":
    unittest.main()
