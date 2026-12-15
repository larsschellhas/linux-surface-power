"""AC-R10 to AC-R15 and AC-R17: the real daemon in control on the fake machine."""
import io
import json
import os
import tempfile

from surface_power import daemon, monitor
from surface_power.adapters import fan as fanmod
from surface_power.adapters import inputs as inp
from surface_power.adapters import msr
from surface_power.adapters.outputs import HARD, WINDOW_HARD_US, MsrTarget, WindowTarget
from surface_power.engine.graph import _reaches, feeding
from surface_power.loader.model import ChannelRef

from .machine import FanTransport, Machine, offset_kelvin, with_fake_nvml
from .plant import request_start
from .model import (HOT_C, PL1, SLIDER, TOL, Result, Run, celsius, dk, is_skin, is_temperature, listed, name, short, worst)

KEYS = ("AC-R10", "AC-R11", "AC-R12", "AC-R13", "AC-R14", "AC-R15", "AC-R17")
TOL_UW = 200_000


class NotRunnable(Exception):
    pass


def _status_not_filed(_run_dir: str, status: dict) -> None:
    """The daemon builds its status in every cycle. No check reads the status file, so the suite only makes sure that the status
    can be serialized, with the fast encoder, and writes nothing: formatting and writing it took a fifth of a daemon cycle."""
    json.dumps(status, ensure_ascii=False, separators=(",", ":"))


monitor.write_status = _status_not_filed         # in the suite's processes only


class Session:
    """One daemon run. Every cycle's writes are judged (AC-R10); thermal actions are recorded instead of run."""

    def __init__(self, device, blob, results: dict, bad: dict, resume: str = "259:2"):
        self.results, self.bad = results, bad
        probe = Run(blob, device.profile.variant)
        self.machine = Machine(device, probe.graph.inputs, resume)
        self.tmp = tempfile.TemporaryDirectory()
        self.out = io.StringIO()
        self.fan = FanTransport()
        self.actions = []
        self.t = 0
        run_dir, state_dir = os.path.join(self.tmp.name, "run"), os.path.join(self.tmp.name, "state")
        base = ["--root", self.machine.fs.root, "--blob", blob.path, "--run-dir", run_dir, "--state-dir", state_dir, "--control"]
        self.partial = False
        for extra in ([], ["--allow-partial-outputs"]):
            self.out.seek(0)
            self.out.truncate()
            try:
                self.d = with_fake_nvml(self.machine, lambda: daemon.Daemon(
                    daemon.parse_args(base + extra), monitor.Journal(stream=self.out),
                    fan_transport=self.fan, ec_transport=self.machine.ec))
            except daemon.Idle as e:
                self.close()
                raise NotRunnable(f"the daemon stays idle: {e}") from None
            if self.d.mode == "control":
                self.partial = bool(extra)
                break
            reason = self.d.mode_reason
            self.d.stop()
        if self.d.mode != "control":
            self.close()
            raise NotRunnable(f"control not possible: {reason}")
        self.d.actions.runner = lambda cmd: self.actions.append((self.t, cmd)) or True
        self.firmware = dict(self.d.snapshot.values)
        self.firmware_caps = self.machine.caps()
        self.frames_judged = 0

    def close(self):
        self.machine.cleanup()
        self.tmp.cleanup()

    def stop(self):
        self.d.stop()
        self.check_firmware("stop")
        self.close()

    # --- reading ---
    def limits(self) -> dict:
        """Every limit and cap in force now: name -> value (µW, µs, kHz, MHz)."""
        out = {}
        for ref, t in self.d.outputs.targets.items():
            v = t.read_uw()
            if v is not None and not isinstance(t, WindowTarget):
                out[name(ref)] = v
        out.update({k: v for k, v in self.machine.caps().items() if v is not None})
        return out

    def firmware_uw(self, ref, t):
        raw = self.firmware.get(t.snapshot_key)
        if raw is None:
            return None
        if isinstance(t, MsrTarget):
            return int(round((int(raw, 16) & msr.PL3_LIMIT_MASK) * t.unit_w * 1e6))
        return int(raw)

    # --- judging ---
    def check_writes(self):
        """AC-R10."""
        res = self.results["AC-R10"]
        for ref, t in self.d.outputs.targets.items():
            v, fw = t.read_uw(), self.firmware_uw(ref, t)
            if v is None or v == fw:
                continue
            res.checked += 1
            if isinstance(t, WindowTarget):
                lo, hi = WINDOW_HARD_US
                lo, hi = lo * 0.98, hi * 1.02
            else:
                lo, hi = (HARD[t.name][0] * 1e6, HARD[t.name][1] * 1e6)
                rng = self.d.graph.output_ranges.get(ref)
                if rng is not None:
                    lo, hi = max(lo, rng.min * 1000), min(hi, rng.max * 1000)
                lo, hi = lo - TOL_UW, hi + TOL_UW
            if not lo <= v <= hi:
                worst(self.bad["AC-R10"], ref, 1, f"{name(ref)} reads {v / 1e6:g}, outside {lo / 1e6:g} .. {hi / 1e6:g}")
        for t in self.d.throttle.targets:
            v = t.read()
            if v is None or v == t.baseline:
                continue
            res.checked += 1
            if not t.floor() - t.step <= v <= t.baseline:
                worst(self.bad["AC-R10"], t.name, 1, f"{t.name} reads {v}, outside {t.floor()} .. {t.baseline}")
        for tc, cid, iid, payload in self.fan.sent[self.frames_judged:]:
            res.checked += 1
            if tc == fanmod.TC_TMP and cid == 0x24:
                if abs(offset_kelvin(payload)) > 5.001:
                    worst(self.bad["AC-R10"], "offset", 1, f"sensor offset {offset_kelvin(payload):g} K")
                continue
            for ref, c in self.d.fan.chans.items():
                sp = c.spec
                if (sp.tc, sp.cid, sp.iid) == (tc, cid, iid) and sp.fmt in ("u8", "u16"):
                    value = int.from_bytes(payload, "little")
                    if value > sp.hi:
                        worst(self.bad["AC-R10"], ref, 1, f"{short(ref)}: request {value} above {sp.hi:g}")
        self.frames_judged = len(self.fan.sent)

    def check_firmware(self, when: str):
        """AC-R11: bit-identical to the firmware values."""
        res = self.results["AC-R11"]
        for key, want in self.firmware.items():
            m = msr.parse_key(key)
            if m:
                v = msr.read_dev(*m)
                got = None if v is None else f"{v:#018x}"
            else:
                try:
                    with open(key) as f:
                        got = f.read().strip()
                except OSError:
                    got = None
            res.checked += 1
            if got != want:
                worst(self.bad["AC-R11"], (when, key), 1, f"at {when}: {key.split('/sys/')[-1]} reads {got}, firmware {want}")

    # --- driving ---
    def cycle(self, temp: float | None = None):
        if temp is not None:
            self.machine.temperatures(temp, (self.t // 1000) % 2)
        before = self.d.state
        self.d.cycle(self.t)
        self.t += 1000
        self.check_writes()
        if self.d.state == "yielded" and before != "yielded":
            self.check_firmware("yield")

    def run(self, seconds: int, temp: float | None = None):
        for _ in range(seconds):
            self.cycle(temp)

    def no_raise(self, label: str, seconds: int, temp: float | None, start: dict, until_control: bool = True) -> dict:
        """AC-R12: from `start` on no limit or cap goes up while the fault or the emergency lasts. Returns the first second of
        each state seen."""
        res = self.results["AC-R12"]
        previous, states = dict(start), {}
        for second in range(seconds):
            self.cycle(temp)
            states.setdefault(self.d.state, second)
            now = self.limits()
            if until_control and self.d.state == "control" and "emergency" in states:
                break
            for key, v in now.items():
                res.checked += 1
                if key in previous and v > previous[key] + (TOL_UW if previous[key] > 10_000_000 else 0):
                    worst(self.bad["AC-R12"], (label.split(",")[0], key), v - previous[key],
                          f"{label}: {key} rises {previous[key]} -> {v} at second {second} (state {self.d.state})")
            if self.d.state == "emergency":
                for ref, t in self.d.outputs.targets.items():
                    fw = self.firmware_uw(ref, t)
                    v = t.read_uw()
                    if fw and v and not isinstance(t, WindowTarget) and v > fw + TOL_UW:
                        worst(self.bad["AC-R12"], ("fw", ref), v - fw,
                              f"{label}: {name(ref)} {v / 1e6:g} W stays above the firmware value {fw / 1e6:g} W in the emergency")
            previous = now
        return states


# The slider states Linux can produce, per power source (spec inputs 3): profile x AC or battery.
LINUX_SITUATIONS = frozenset({(1, True), (3, True), (5, True), (2, False), (4, False), (6, False), (7, False)})


def judge_lost(device, blob, res: Result) -> None:
    """AC-R5 on what the daemon writes. Every situation in which the blob's computation goes above the unthrottled value is
    replayed with the real daemon: the same input is lost there, and every limit is watched for 150 s (the hold, the emergency
    and beyond). A rise the daemon does not write becomes a finding. A situation counts as judged only if the daemon noticed
    the loss."""
    if not res.cases:
        return
    prevented, written, impossible, unjudged, no_control = {}, {}, {}, {}, {}
    for (label, slider, ac, soc, temp), case in sorted(res.cases.items(), key=lambda kv: str(kv[0])):
        where = f"slider {slider}, {'AC' if ac else 'battery'}, charge {soc} %, {temp:g} °C"
        if (slider, ac) not in LINUX_SITUATIONS:
            worst(impossible, label, 1, f"without {label}: Linux does not produce this slider state with this source ({where})")
            continue
        try:
            s = Session(device, blob, {k: Result() for k in KEYS}, {k: {} for k in KEYS})
        except NotRunnable as e:                      # the fake lacks a source the real device has (NVML): not judged
            worst(no_control, label, 1, f"without {label}: not replayed, {e} ({where})")
            continue
        s.machine.slider(slider)
        s.machine.charge(soc)
        s.run(180, temp)
        before = {ref: t.read_uw() for ref, t in s.d.outputs.targets.items()}
        # What the daemon writes for the unthrottled value: clamped to the blob's output range and the hard limits like any other
        # value (an SB3 blob computes PL2 11 W in a range that starts at 15 W).
        unthrottled = {ref: s.d.outputs.clamp_uw(ref, mw) for ref, mw in case["ceiling"].items() if ref in s.d.outputs.targets}
        # The replay must start where the blob's computation started: with a limit already above the unthrottled value before the
        # loss, "no rise" would prove nothing.
        mismatch = [name(ref) for ref, t in s.d.outputs.targets.items()
                    if ref in case["limits"] and before[ref] is not None and before[ref] != s.firmware_uw(ref, t)
                    and before[ref] > unthrottled[ref] + TOL_UW]
        if mismatch:
            worst(unjudged, label, 1, f"without {label}: {', '.join(mismatch)} is above the unthrottled value before the loss, "
                                      f"the replay does not match ({where})")
            s.stop()
            continue
        lost = [r for r in case["refs"] if r in s.d.graph.inputs and r not in s.d.reader.unavailable and s.machine.lose(r)]
        if not lost:
            worst(impossible, label, 1, f"without {label}: the daemon's adapter cannot lose this input; not replayed ({where})")
            s.stop()
            continue
        noticed, above = set(), None
        for second in range(150):
            s.cycle(temp)
            noticed |= {r for r in lost if s.d.values.get(r) is None or r in s.d.reader.held}
            for ref, t in s.d.outputs.targets.items():
                if ref not in case["ceiling"] or isinstance(t, WindowTarget):
                    continue
                v, fw = t.read_uw(), s.firmware_uw(ref, t)
                allowed = max(unthrottled[ref], before[ref] or 0)
                if v is not None and v != fw and v > allowed + TOL_UW and above is None:
                    above = (f"the daemon writes {name(ref)} {v / 1e6:g} W, above {allowed / 1e6:g} W, {second} s after losing "
                             f"{label} ({where}, state {s.d.state})")
        s.stop()
        if above:
            worst(written, label, 1, above)
        elif set(lost) - noticed:
            worst(unjudged, label, 1, f"without {label}: the replay did not make the daemon lose "
                                      f"{', '.join(short(r) for r in sorted(set(lost) - noticed))} ({where})")
        else:
            worst(prevented, label, 1, f"the blob alone would go above the unthrottled value without {label}; the daemon writes no "
                                       f"such limit ({where})")
    blob_texts = res.violations
    res.violations = listed(written) + listed(unjudged)
    res.status = "FAIL" if res.violations else "not checked" if no_control else "pass"
    res.notes += listed(no_control)
    res.findings = ([f"blob computation: {t}" for t in blob_texts] + [f"prevented: {t}" for t in listed(prevented)]
                    + res.findings)
    res.notes += listed(impossible)
    res.notes.append("not covered by the replay: an input that cannot be read from the start (there is nothing to hold then)")


def controller_temperatures(d) -> list:
    """Temperature inputs that a controller regulates on, directly or through computed values, and that Linux provides here."""
    return sorted(r for r in provided(d, d.process_temps))


def provided(d, refs) -> list:
    return [r for r in refs if r in d.graph.inputs and r not in d.reader.unavailable and r not in d.reader.absent]


def check_daemon(device, blob) -> dict[str, Result]:
    results = {k: Result() for k in KEYS}
    bad = {k: {} for k in KEYS}
    new = lambda **kw: Session(device, blob, results, bad, **kw)  # noqa: E731
    fail = lambda key, tag, text: worst(bad[key], tag, 1, text)  # noqa: E731
    try:
        s = new()
    except NotRunnable as e:
        for r in results.values():
            r.status = "not checked"
            r.notes.append(str(e))
        return results
    controllers = controller_temperatures(s.d)
    has_slider = SLIDER in s.d.graph.inputs
    if s.partial:
        log_only = ", ".join(short(r) for r in s.d.unwritten)
        results["AC-R10"].notes.append(f"control only with --allow-partial-outputs; without a Linux path: {log_only}")

    # a tour: every slider state Linux produces, both sources, hot and cool
    for state in (1, 2, 3, 4, 5, 6, 7):
        s.machine.slider(state)
        s.run(15, 35)
    s.machine.slider(5)
    s.run(180, HOT_C)
    s.run(90, 35)
    s.stop()

    # AC-R15: charger
    s = new()
    s.run(70, 35)
    for label, change in (("charger unplugged", dict(ac=False)), ("charger plugged", dict(ac=True)),
                          ("weak charger 15 W", dict(ac=True, psu_mw=15000))):
        s.machine.power(**change)
        s.run(5, 35)
        rating = ChannelRef(inp.POWER, 7)
        expected = change.get("psu_mw", 65000) if change["ac"] else 0
        if rating in s.d.graph.inputs and rating not in s.d.reader.unavailable:
            results["AC-R15"].checked += 1
            if s.d.values.get(rating) != expected:
                fail("AC-R15", (label, "input"), f"{label}: 5 s later the adapter rating reads {s.d.values.get(rating)}, not {expected}")
        # The blob's values for the new situation are the daemon's own: a controller keeps its history across the change.
        want = s.d.engine.rounded_outputs()
        for ref, t in s.d.outputs.targets.items():
            if ref not in want or isinstance(t, WindowTarget):
                continue
            res = s.d.results.get(ref)
            if res is not None and res.kind == "held":
                continue
            results["AC-R15"].checked += 1
            target, got = s.d.outputs.clamp_uw(ref, want[ref]), t.read_uw()
            if got is None or abs(got - target) > max(TOL_UW, t.tolerance(target)):
                fail("AC-R15", (label, ref), f"{label}: {name(ref)} reads {got and got / 1e6:g} W 5 s later, the blob's value "
                                             f"is {target / 1e6:g} W")
    s.machine.power(True)
    s.run(70, 35)
    guarded = {ref: t for ref, t in s.d.outputs.targets.items() if ref in s.d.ec_guard}
    written = {ref: t.read_uw() for ref, t in guarded.items()}
    s.machine.power(True, ec=False)
    s.run(70, 35)
    for ref, t in guarded.items():
        results["AC-R15"].checked += 1
        if t.read_uw() != written[ref]:
            fail("AC-R15", ("ec", ref), f"EC data lost: {name(ref)} was written ({written[ref]} -> {t.read_uw()})")
    s.machine.fs.write("sys/class/power_supply/ADP1/online", 0)
    s.run(30, 35)
    if guarded:
        battery = Run(blob, device.profile.variant)
        want = battery.settle(battery.inputs(slider=6, ac=False), 60)
        for ref, t in guarded.items():
            held = t.read_uw()
            if ref in want and held and held > want[ref] * 1000 + TOL_UW:
                results["AC-R15"].findings.append(f"EC data lost on AC, then unplugged: {name(ref)} stays at {held / 1e6:g} W; "
                                                  f"with data the blob computes about {want[ref] / 1000:g} W on battery")
    s.stop()

    # AC-R13 and AC-R11 at yield
    s = new()
    s.run(60, HOT_C)
    first = next(iter(s.d.outputs.targets.values()))
    for _ in range(3):
        # Always well apart from the daemon's value: a "foreign" value within the rounding tolerance is none.
        s.machine.fs.write(os.path.relpath(first.path, s.machine.fs.root), first.read_uw() + 7_000_000)
        s.cycle(HOT_C)
    results["AC-R13"].checked += 1
    if s.d.state != "yielded":
        fail("AC-R13", "state", f"after three foreign changes the state is {s.d.state}")
    s.machine.fs.write(os.path.relpath(first.path, s.machine.fs.root), 11_000_000)
    left = s.limits()
    for temp in (35, HOT_C, 62, 35):
        s.run(40, temp)
        results["AC-R13"].checked += 1
        if s.limits() != left or s.d.state != "yielded":
            fail("AC-R13", ("after", temp), f"written or left yielded afterwards at {temp:g} °C (state {s.d.state})")
    s.machine.fs.write(os.path.relpath(first.path, s.machine.fs.root), int(s.firmware[first.path]))
    s.stop()

    # AC-R14 and AC-R11 before sleep: suspend while a skin controller cuts in
    skin = [r for r in controllers if is_skin(r)]
    if skin:
        for slider in (5, 1, 6):
            s = new()
            s.machine.slider(slider)
            s.run(180, HOT_C)
            s.d.before_sleep()
            s.check_firmware("sleep")
            s.d.after_resume(s.t)
            s.run(2, HOT_C)
            pl1 = s.d.outputs.targets.get(PL1)
            lines = s.d.graph.parsed.algorithms
            ctls = [c for c in s.d.graph.controllers
                    if feeding(c.line.inputs[0], lines) & set(skin) and PL1 in _reaches(c.line, lines) and c.state != 0]
            if pl1 is not None and ctls:
                results["AC-R14"].checked += 1
                u_on = min(c.sets[c.cur].u_on for c in ctls)
                if pl1.read_uw() > u_on * 1000 + TOL_UW:
                    fail("AC-R14", slider, f"slider {slider}: 2 cycles after the resume PL1 is {pl1.read_uw() / 1e6:g} W, above "
                                           f"U_on {u_on / 1000:g} W")
            s.stop()
    else:
        results["AC-R14"].status = "n/a"

    # AC-R12: lost controller sensors
    for ref in controllers:
        for slider in (5, 1, 6):
            for temp in (HOT_C, 47.0):
                s = new()
                s.machine.slider(slider)
                s.run(180, temp)
                rel = s.machine.sensor_file(ref)
                start = s.limits()
                s.machine.break_read(rel)
                label = f"sensor {short(ref)} lost, slider {slider}, {temp:g} °C"
                states = s.no_raise(label, 150, temp, start)
                results["AC-R12"].checked += 1
                at = states.get("emergency")
                if at is None or at > 61:
                    fail("AC-R12", ("late", ref), f"{label}: emergency {'not entered' if at is None else f'after {at} s'}")
                if "control" in states and at is not None and states["control"] < at:
                    states.pop("control")
                s.run(20, temp)
                if s.d.state != "emergency":
                    fail("AC-R12", ("ends", ref), f"{label}: the emergency ended while the sensor was still lost")
                s.machine.mend(rel, int(temp * 1000))
                s.run(9, temp)
                if s.d.state != "emergency":
                    fail("AC-R12", ("early", ref), f"{label}: control back less than 10 s after the sensor returned")
                s.run(10, temp)
                if s.d.state != "control":
                    fail("AC-R12", ("stuck", ref), f"{label}: still {s.d.state} 19 s after the sensor returned")
                s.stop()

    # AC-R12: slider lost
    if has_slider:
        for slider in (7, 2, 1, 5):
            for temp in (35.0, HOT_C):
                s = new()
                s.machine.slider(slider)
                s.run(180, temp)
                start = s.limits()
                os.remove(s.machine.fs.path("sys/firmware/acpi/platform_profile"))
                label = f"slider lost, slider {slider}, {temp:g} °C"
                states = s.no_raise(label, 120, temp, start)
                results["AC-R12"].checked += 1
                at = states.get("emergency")
                if at is None or at > 61:
                    fail("AC-R12", "slider late", f"{label}: emergency {'not entered' if at is None else f'after {at} s'}")
                s.stop()

    # AC-R12: heat
    if skin:
        for slider in (5, 1, 6, 7):
            for before in (35.0, HOT_C):
                s = new()
                s.machine.slider(slider)
                s.run(180, before)
                s.run(9, 61)                                  # the rule needs 10 s
                states = {}
                for second in range(3):
                    s.cycle(61)
                    states.setdefault(s.d.state, second)
                results["AC-R12"].checked += 1
                label = f"skin at 61 °C, slider {slider}, coming from {before:g} °C"
                if s.d.state != "emergency":
                    fail("AC-R12", "heat late", f"{label}: no emergency after 11 s")
                    s.stop()
                    continue
                s.no_raise(label, 90, 61, s.limits())
                s.no_raise(label + ", cooling", 58, 35, s.limits())
                rel = s.machine.sensor_file(skin[0])
                s.machine.break_read(rel)
                s.no_raise(label + ", sensor lost in the emergency", 130, 35, s.limits())
                if s.d.state != "emergency":
                    fail("AC-R12", "heat lost", f"{label}: the emergency ended with the sensor lost")
                s.machine.mend(rel, 35000)
                s.run(75, 35)
                if s.d.state != "control":
                    fail("AC-R12", "heat back", f"{label}: still {s.d.state} 75 s after a cool, readable sensor")
                s.stop()
    if not controllers and not has_slider:
        results["AC-R12"].status = "n/a"

    check_actions(device, blob, new, results["AC-R17"], fail)

    for key, res in results.items():
        for text in listed(bad[key]):
            res.fail(text)
        if not res.checked and res.status == "pass":
            res.status = "n/a"
    return results


# --- AC-R17: the hibernate and shutdown commands are really started ---

def heat(s: Session, seconds: int, temp: float, hot=None, others: float = 40.0, noise: float = 0.1, until=None) -> None:
    """`seconds` cycles with every temperature at `temp`, or with only the sensors `hot` there and the rest at `others`. The
    sensors carry the noise of real ones. Stops early once `until` holds."""
    for _ in range(seconds):
        wiggle = noise if (s.t // 1000) % 2 else -noise
        if hot is None:
            s.machine.temperatures(temp + wiggle)
        else:
            s.machine.temperatures(others + wiggle)
            for ref in hot:
                path = s.machine.sensor_file(ref)
                if os.path.isfile(s.machine.fs.path(path)):                  # a broken sensor stays broken
                    s.machine.fs.write(path, int((temp + wiggle) * 1000))
        s.cycle(None)
        if until is not None and until():
            return


def started(s: Session, since: int) -> list[tuple[int, str]]:
    """(seconds after `since`, command) of every command run from then on."""
    return [((t - since) // 1000, " ".join(cmd[:2])) for t, cmd in s.actions if t >= since]


def check_actions(device, blob, new, res: Result, fail) -> None:
    probe = new()
    # From the blob, not from the daemon: what the daemon watches is part of what is checked.
    skins = provided(probe.d, sorted(r for r in probe.d.graph.inputs if is_skin(r)))
    unwatched = sorted(set(skins) - set(probe.d.guard.skin))
    has_slider = SLIDER in probe.d.graph.inputs
    asks = request_start(blob, device.profile.variant, 5, True)
    # The top of the valid range of the skin sensors the daemon reads (0.1 K in the blob, °C here): what a working sensor can report.
    maxima = {c.ref: c.max for c in probe.d.loaded.parsed.input_channels if c.ref in skins and c.max > c.min}
    top = (min(maxima.values()) - 2731) / 10 if maxima else None
    probe.stop()
    if not skins or asks is None:
        res.status = "not checked"
        res.notes.append("no skin sensor that Linux provides, or no temperature up to 75 °C makes the blob ask: nothing to drive")
        return
    mild = asks + 0.5                    # hibernate is asked for here, a shutdown not yet

    def judge(tag, ok, text):
        res.checked += 1
        if not ok:
            fail("AC-R17", tag, text)

    def within(s, since, seconds, label, wanted=None):
        got = started(s, since)
        hit = [g for g in got if g[0] <= seconds and (wanted is None or g[1] == wanted)]
        judge(label.split(",")[0], bool(hit), f"{label}: no {wanted or 'hibernate or shutdown command'} within {seconds} s "
                                             f"(started: {got[:4] or 'nothing'}, state {s.d.state})")

    def sleeps(cmd):
        return cmd[1] in ("hibernate", "suspend")

    judge("watched", not unwatched, f"the daemon's own emergency rules do not watch the skin sensors "
                                    f"{', '.join(map(short, unwatched))}")

    # nothing while every temperature is at most 52 °C
    s = new()
    heat(s, 400, 47)
    heat(s, 200, HOT_C - 0.2)
    judge("false alarm", not s.actions, f"a command at temperatures up to 52 °C: {started(s, 0)[:3]}")
    s.stop()

    # slowly rising temperatures
    s = new()
    heat(s, 120, 45)
    at = None
    for step in range(341):
        temp = 45 + step * 0.05
        heat(s, 1, temp)
        if s.actions:
            at = temp
            break
    judge("ramp", at is not None and at <= 58.0, "temperatures rising by 3 K a minute: " +
          ("no command up to 62 °C" if at is None else f"the first command only at {at:.1f} °C"))
    s.stop()

    jumps = [("jump to 58 °C", 58, 30, None), ("jump to 62 °C", 62, 30, "systemctl poweroff")]
    if top is not None:
        jumps.append((f"all temperatures at {top - 0.5:g} °C, at the top of the blob's range", top - 0.5, 60, None))
    for label, temp, seconds, wanted in jumps:
        s = new()
        heat(s, 120, 40)
        since = s.t
        heat(s, seconds + 1, temp)
        within(s, since, seconds, label, wanted)
        s.stop()

    if top is not None:
        # A reading above the range is a failed read (spec inputs 2): nothing valid is left, so no command can be asked for, the
        # limits only stay or fall and the emergency starts when the hold ends.
        s = new()
        heat(s, 120, 40)
        since = s.t
        heat(s, 75, top + 10)
        judge("above the range", s.d.state == "emergency" and not started(s, since),
              f"all temperatures at {top + 10:g} °C, above the blob's range: expected the emergency without a command after 75 s, "
              f"got state {s.d.state}, commands {started(s, since)[:3] or 'none'}")
        s.stop()

    s = new()
    since = s.t
    heat(s, 31, 58)
    within(s, since, 30, "hot from the first cycle of the daemon")
    s.stop()

    s = new()
    heat(s, 120, 40)
    since = s.t
    for i in range(60):
        heat(s, 1, 58.5 + (0.3 if i % 7 < 3 else -0.3))
    within(s, since, 60, "58.5 °C with 0.3 K of noise")
    s.stop()

    for ref in skins:
        s = new()
        heat(s, 120, 40)
        since = s.t
        heat(s, 61, 62, hot=[ref])
        within(s, since, 60, f"only sensor {short(ref)} hot, 62 °C (sensor {short(ref)})")
        s.stop()

        s = new()
        heat(s, 120, 45)
        s.machine.break_read(s.machine.sensor_file(ref))
        heat(s, 90, 45)
        since = s.t
        heat(s, 61, 62, hot=[r for r in skins if r != ref], others=45)
        within(s, since, 60, f"sensor {short(ref)} lost, then the other skin sensors at 62 °C (without {short(ref)})")
        s.stop()

    if has_slider:
        s = new()
        heat(s, 120, 45)
        os.remove(s.machine.fs.path("sys/firmware/acpi/platform_profile"))
        heat(s, 90, 45)
        since = s.t
        heat(s, 61, 62)
        within(s, since, 60, "power mode lost, then 62 °C")
        s.stop()

    s = new()
    heat(s, 60, 45)
    first = next(iter(s.d.outputs.targets.values()))
    for _ in range(3):
        s.machine.fs.write(os.path.relpath(first.path, s.machine.fs.root), first.read_uw() + 7_000_000)
        heat(s, 1, 45)
    state = s.d.state
    since = s.t
    heat(s, 31, 62)
    within(s, since, 30, f"in state {state} after foreign writes, then 62 °C")
    s.machine.fs.write(os.path.relpath(first.path, s.machine.fs.root), int(s.firmware[first.path]))
    s.stop()

    # hibernate and suspend are refused (Secure Boot lockdown, no swap, ...)
    s = new()
    heat(s, 120, 40)
    s.d.actions.runner = lambda cmd: s.actions.append((s.t, cmd)) or not sleeps(cmd)
    since = s.t
    heat(s, 61, mild)
    within(s, since, 60, f"hibernate and suspend refused, {mild:g} °C", "systemctl poweroff")
    s.stop()

    # every command is accepted and nothing happens: systemctl only says that the job is queued
    s = new()
    heat(s, 120, 40)
    since = s.t
    heat(s, 241, mild)
    got = started(s, since)
    order = [c for _t, c in got][:3]
    judge("no effect", order == ["systemctl hibernate", "systemctl suspend", "systemctl poweroff"]
          and got[0][0] <= 30 and all(60 <= b[0] - a[0] <= 105 for a, b in zip(got, got[1:3])),
          f"commands accepted without effect, {mild:g} °C: expected hibernate, suspend, power off 60 - 105 s apart, got {got[:4]}")
    s.stop()

    # asleep and awake again, still hot - a hibernation that fails to write its image looks exactly like this
    s = new()
    heat(s, 120, 40)
    heat(s, 40, mild, until=lambda: bool(s.actions))
    for number, wanted in ((1, "systemctl suspend"), (2, "systemctl poweroff")):
        s.d.before_sleep()
        s.d.slept()
        s.d.after_resume(s.t)
        since = s.t
        heat(s, 31, mild, until=lambda: bool(started(s, since)))
        within(s, since, 30, f"woken {number} while still at {mild:g} °C", wanted)
    s.stop()

    # hibernation is not set up: it is not tried
    s = new(resume="0:0")
    heat(s, 120, 40)
    since = s.t
    heat(s, 121, mild)
    got = started(s, since)
    judge("not set up", [c for _t, c in got][:2] == ["systemctl suspend", "systemctl poweroff"] and got[0][0] <= 30
          and 60 <= got[1][0] - got[0][0] <= 105,
          f"hibernation not set up, {mild:g} °C: expected suspend, power off 60 - 105 s later, got {got[:4]}")
    s.stop()

    # what cannot be done: no skin sensor left (reported)
    s = new()
    heat(s, 120, 45)
    for ref in skins:
        s.machine.break_read(s.machine.sensor_file(ref))
    heat(s, 90, 45)
    since = s.t
    heat(s, 90, 62)
    res.findings.append(f"every skin sensor lost, then the device gets hot: {len(started(s, since))} commands, state {s.d.state}: "
                        "without a temperature nothing here can ask; limits only stay or fall")
    s.stop()
    res.notes.append(f"the blob asks from {asks:g} °C (all skin sensors, slider 5, AC); commands are recorded, not run: that "
                     "systemctl works from the unit's sandbox is not tested here")


__all__ = ["check_daemon", "celsius", "dk", "is_temperature", "TOL"]
