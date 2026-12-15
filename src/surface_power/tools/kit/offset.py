"""S6: does a shifted sensor 9 show in its own reading, and is it back afterwards? (spec tester-kit.md 6.6, plan F15)

The blob `A79674B4/509` moves the virtual skin sensor 9 by a small offset (TMP 0x24). Whether the firmware of a device does that
is known statically for ten SAM images (research/12 2.6) and measured on one device. This stage measures it on the tester's
device: read temp9 four times, shift it by +2.0 K, read four times, set 0, read four times.

Safety, all of it by construction, because the Surface Book 3 cannot run this stage (its blob has no channel 509):
- only sensor 9, only the value +2.0 K and then 0; the frames are the daemon's own (`adapters/fan.py`, same function);
- the restore is pushed to the undo stack and its watchdog before the first write, so a killed kit still sends 0;
- a failed write of 0 is a `failed` stage: it locks this stage on the machine until the tester reports it;
- nothing runs while the daemon or another program that sends the offset is active (the caller checks);
- the kernel's `temp9_offset` (kernel#212) is used where it exists, the debug device otherwise.
"""
import os
import shlex
import statistics
import sys
import time

from ...adapters import fan
from ...adapters import inputs as inp
from ...loader.model import ChannelRef

SENSOR = 9
CHANNEL = ChannelRef(fan.SEN_OFFSET_GUID, 500 + SENSOR)
TEST_UNITS = 20                    # +2.0 K, in the 0.1 K of the blob; inside every blob's range (-3.0 ... +2.5 K) and the kernel's +-5 K
TICK_S = 5.5                       # the EC updates its virtual sensors every 5 s [kernel#212, one tester]; wait more than one tick
READS = 4
SETTLE_S = 12.0                    # two ticks after a write before reading
EFFECT = (1.2, 2.8)                # the shift that counts as "the offset acts" (K): 60 % to 140 % of +2.0 K
NONE_MAX = 0.5                     # |shift| up to this: "no effect" (the reading's own noise is a tenth of a kelvin)
MASK_BIT = 1 << (SENSOR - 1)


def zero_command(src: str, cdev: str) -> list[str]:
    """The undo for the debug-device path: the daemon's own neutral frame, sent by a fresh interpreter (the watchdog runs it)."""
    code = ("import sys; sys.path.insert(0, %r); "
            "from surface_power.adapters import fan, inputs as inp; "
            "from surface_power.tools.kit import offset; "
            "t = inp.CdevTransport(%r); f = fan.neutral_frame(fan.spec_for(offset.CHANNEL)); "
            "sys.exit(0 if f is not None and fan.send_frame(t, f) else 1)" % (src, cdev))
    return [sys.executable, "-c", code]


def kernel_zero_command(path: str) -> list[str]:
    return ["/bin/sh", "-c", f"echo 0 > {shlex.quote(path)}"]


def kernel_path(root: str) -> tuple[str, str] | None:
    """(temp9_input, temp9_offset) of a `surface_thermal` hwmon device whose kernel offers the offset, else None."""
    hw = os.path.join(root, "sys/class/hwmon")
    if not os.path.isdir(hw):
        return None
    for d in sorted(os.listdir(hw)):
        base = os.path.join(hw, d)
        try:
            with open(os.path.join(base, "name")) as f:
                if f.read().strip() != "surface_thermal":
                    continue
        except OSError:
            continue
        offset, temp = os.path.join(base, "temp9_offset"), os.path.join(base, "temp9_input")
        if os.path.exists(offset) and os.path.exists(temp):
            return temp, offset
    return None


class DebugPath:
    """Sensor 9 through the SSAM debug device: the daemon's frames (TMP 0x24, instance 9) and TMP 0x01 for the reading."""
    name = "debug device (TMP 0x24)"

    def __init__(self, transport, src: str, cdev: str):
        self.t, self.src, self.cdev = transport, src, cdev
        self.spec = fan.spec_for(CHANNEL)

    def ready(self) -> str | None:
        if not self.t.can_write():
            return "the debug device is missing or needs root"
        mask = self.t.read(fan.TC_TMP, 0x04, 0)
        if mask is None or len(mask) < 2:
            return "the controller gave no list of its temperature sensors"
        if not int.from_bytes(mask[:2], "little") & MASK_BIT:
            return "sensor 9 is not in the controller's list of temperature sensors"
        return None

    def read(self) -> float | None:
        raw = self.t.read(fan.TC_TMP, 0x01, SENSOR)
        return None if raw is None or len(raw) < 2 else round((int.from_bytes(raw[:2], "little") - 2731) / 10, 1)

    def write(self, units: int) -> bool:
        return fan.send_frame(self.t, fan.frame_for(self.spec, units))

    def undo(self) -> list[str]:
        return zero_command(self.src, self.cdev)


class KernelOffsetPath:
    """Sensor 9 through the kernel's hwmon attribute `temp9_offset` (millidegrees)."""
    name = "kernel temp9_offset"

    def __init__(self, temp: str, offset: str):
        self.temp, self.offset = temp, offset

    def ready(self) -> str | None:
        return None if os.access(self.offset, os.W_OK) else "temp9_offset is not writable"

    def read(self) -> float | None:
        try:
            with open(self.temp) as f:
                return round(int(f.read().strip()) / 1000, 1)
        except (OSError, ValueError):
            return None

    def write(self, units: int) -> bool:
        try:
            with open(self.offset, "w") as f:
                f.write(str(units * 100))
            return True
        except OSError:
            return False

    def undo(self) -> list[str]:
        return kernel_zero_command(self.offset)


def judge(base: float, shifted: float, back: float) -> tuple[str, str]:
    """(verdict, text) from the three medians. Verdicts: acts, none, unclear."""
    up, down = shifted - base, back - shifted
    text = f"{base:.1f} °C, {shifted:.1f} °C after +2.0 K, {back:.1f} °C after 0 (shift {up:+.1f} K, then {down:+.1f} K)"
    if EFFECT[0] <= up <= EFFECT[1] and -EFFECT[1] <= down <= -EFFECT[0]:
        return "acts", text
    if abs(up) <= NONE_MAX and abs(down) <= NONE_MAX:
        return "none", text
    return "unclear", text


def test(path, undo, sleep=time.sleep, say=print) -> dict:
    """Run S6 on a ready path. Returns {status, summary, details} like every stage."""
    why = path.ready()
    if why:
        return {"status": "not-passed", "summary": f"not run: {why}.", "details": {"path": path.name}}
    details: dict = {"path": path.name, "test_k": TEST_UNITS / 10}

    def reads(label: str) -> list[float] | None:
        out = []
        for i in range(READS):
            if i:
                sleep(TICK_S)
            v = path.read()
            if v is None:
                return None
            out.append(v)
        details[label] = out
        return out

    base = reads("before")
    if base is None:
        return {"status": "not-passed", "summary": "sensor 9 could not be read; nothing was written.", "details": details}
    restore = undo.push(path.undo())                 # before the first write: a killed kit still sends 0
    say(f"Setting sensor 9 to +{TEST_UNITS / 10:.1f} K ({path.name}); it is set back to 0 within a minute.")
    sent = path.write(TEST_UNITS)
    details["write_up_sent"] = sent
    sleep(SETTLE_S)
    shifted = reads("shifted")                        # also without an acknowledgement: what the readings show decides
    zero_ok = path.write(0)                           # always, also after a failed or unclear write: the state is not known
    details["write_zero_sent"] = zero_ok
    if not zero_ok:
        zero_ok = path.write(0)                       # once more; the undo stays on the stack if this fails too
        details["write_zero_retry"] = zero_ok
    if zero_ok:
        undo.drop(restore)
    sleep(SETTLE_S)
    back = reads("restored")
    if not zero_ok:
        # No acknowledgement for 0. That is fine only where the controller does not answer this request at all and the
        # readings never moved (no handler, research/12 2.6): then there is nothing to set back.
        if not sent and shifted and back and base and all(
                abs(statistics.median(x) - statistics.median(base)) <= NONE_MAX for x in (shifted, back)):
            undo.drop(restore)
            details["verdict"] = "unanswered"
            return {"status": "not-passed", "summary": "the controller answers neither the offset nor the 0 and sensor 9 did not move "
                    f"({statistics.median(base):.1f} °C throughout): the request is not handled here.", "details": details}
        return {"status": "failed", "summary": "the offset could not be set back to 0; the undo on this machine tries again at the end.",
                "details": details}
    if not sent:
        return {"status": "not-passed", "summary": "the controller did not take the request (no acknowledgement); set to 0 again.",
                "details": details}
    if shifted is None or back is None:
        return {"status": "not-passed", "summary": "a reading failed after the write; set to 0.", "details": details}
    verdict, text = judge(statistics.median(base), statistics.median(shifted), statistics.median(back))
    details["verdict"] = verdict
    if verdict == "acts":
        return {"status": "passed", "summary": f"the offset acts on sensor 9 and is back at 0: {text}.", "details": details}
    if verdict == "none":
        return {"status": "not-passed", "summary": f"no effect on sensor 9 (expected where the firmware has no handler for TMP 0x24): "
                                                  f"{text}.", "details": details}
    return {"status": "not-passed", "summary": f"no verdict (the reading drifted or moved by another amount): {text}.", "details": details}
