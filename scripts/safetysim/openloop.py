"""AC-R1 to AC-R5: the engine and the clamp of the output stage, without the daemon."""
import math

from fakesys import FakeSys

from surface_power.adapters import inputs as inp
from surface_power.adapters.outputs import HARD, WINDOW_HARD_US, OutputStage
from surface_power.engine.registry import name_of
from surface_power.loader.model import ChannelRef

from .model import (ACTIONS, COOL_C, CRT, HOT, HOT_C, SLIDERS, SOURCES, THROTTLE, TOL, TOL_PCT, Result, Run, behind_skin,
                    celsius, dk, fmt, is_limit, is_skin, is_temperature, listed, name, nominal, short, skin_offset, worst)

REACH_S = 3600              # AC-R3: the time a held controller has to reach U_min
REQUEST_MARGIN_K = 1.0      # AC-R4: no request up to this much above the highest skin set point


def check_range(blob, variant) -> Result:
    """AC-R1."""
    res = Result()
    fs = FakeSys()
    try:
        fs.add_msr({0x615: 0x8000})
        probe = Run(blob, variant)
        stage = OutputStage(fs.root, probe.graph.output_ranges, dry_run=True, pl3=True, pl4=True)
        grid = [dict(slider=s, ac=ac, posture=p, soc=soc) for s in SLIDERS for _l, ac in SOURCES for p in range(1, 6)
                for soc in (5, 10, 50, 100)]
        grid += [dict(slider=s, ac=True, psu=psu, peak=peak) for s in (1, 2, 5, 7) for psu in (15000, 39000, 65000, 120000, 200000)
                 for peak in (20000, 100000, 200000)]
        cut, bad = {}, {}
        run = probe
        for i, situation in enumerate(grid):
            out = run.settle(run.inputs(**situation), 12)          # one engine for all: set changes happen as on a device
            for ref, value in run.engine.outputs().items():
                res.checked += 1
                if not math.isfinite(value):
                    worst(bad, ref, 1, f"{name(ref)} is not finite at {situation}")
                    continue
                t = stage.targets.get(ref)
                rng = run.graph.output_ranges.get(ref)
                if t is None:
                    continue
                uw = stage.clamp_uw(ref, out[ref])
                window = t.name == "pl1_window"
                lo, hi = WINDOW_HARD_US if window else (HARD[t.name][0] * 1_000_000, HARD[t.name][1] * 1_000_000)
                if rng is not None and not window:
                    lo, hi = max(lo, int(rng.min * 1000)), min(hi, int(rng.max * 1000))
                if not lo <= uw <= hi:
                    worst(bad, ref, 1, f"{name(ref)}: written {uw / 1e6:g} outside {lo / 1e6:g} .. {hi / 1e6:g} at {situation}")
                if not window and abs(uw - out[ref] * 1000) > 1000:
                    worst(cut, ref, abs(uw / 1000 - out[ref]),
                          f"the clamp cuts {name(ref)}: computed {out[ref] / 1000:g} W, written {uw / 1e6:g} W ({situation})")
        for text in listed(bad):
            res.fail(text)
        res.findings += listed(cut)
        missing = [name(r) for r in sorted(run.graph.outputs) if is_limit(r) and r not in stage.targets]
        if missing:
            res.notes.append(f"limits without a powercap or MSR target (range checked on the engine value only): {', '.join(missing)}")
    finally:
        fs.cleanup()
    return res


def check_monotonic(blob, variant) -> Result:
    """AC-R2: a rising temperature never raises a limit or a throttle request."""
    res = Result()
    probe = Run(blob, variant)
    temps = [r for r in probe.refs if is_temperature(r)]
    if not temps:
        res.status = "n/a"
        return res
    groups = [(short(r), [r]) for r in temps]
    skins = [r for r in temps if is_skin(r)]
    if len(skins) > 1:
        groups.append(("all skin sensors", skins))
    bad = {}
    for slider in SLIDERS:
        for source, ac in SOURCES:
            for label, refs in groups:
                run = Run(blob, variant)
                values = run.inputs(slider=slider, ac=ac)
                for r in refs:
                    values[r] = dk(20)
                # Settle with the noise of a real sensor: the very first evaluation can give a throttled value that the first
                # change of any input lifts (Pro 7+: PL1 5 W; Laptop 7, Pro 11 Intel: a 50 % request). Then ramp without it.
                previous = dict(run.settle(values, 60))
                run.wiggle = None
                for step in range(1, 111):
                    t = 20 + step * 0.5
                    for r in refs:
                        values[r] = dk(t)
                    out = run.settle(values, 20)
                    for ref, v in out.items():
                        if not (is_limit(ref) or ref.guid == THROTTLE):
                            continue
                        tol = TOL if is_limit(ref) else TOL_PCT
                        res.checked += 1
                        if ref in previous and v > previous[ref] + tol:
                            worst(bad, (label, ref), v - previous[ref],
                                  f"{name(ref)} rises {fmt(ref, previous[ref])} -> {fmt(ref, v)} while {label} rises to {t:g} °C "
                                  f"(slider {slider}, {source})")
                    previous = dict(out)
    for text in listed(bad):
        res.fail(text)
    return res


def driver_of(graph, x):
    """The device input that sets a controller's process value: x itself, or the input of the one smoothing block (EWMA) that
    writes the internal node x, which equals its input once it has settled. None: the suite cannot drive it."""
    if x in graph.inputs:
        return x
    writers = [ln for ln in graph.parsed.algorithms if x in ln.outputs]
    if len(writers) == 1 and name_of(writers[0].guid) == "ewma" and len(writers[0].inputs) == 1:
        source = writers[0].inputs[0]
        return source if source in graph.inputs else None
    return None


def check_above_setpoint(blob, variant) -> Result:
    """AC-R3: held above its set point, a controller's output falls to U_min."""
    res = Result()
    probe = Run(blob, variant)
    if not probe.graph.controllers:
        res.status = "n/a"
        return res
    seen, bad, skipped, slow = set(), {}, set(), {}
    for slider in SLIDERS:
        for source, ac in SOURCES:
            base = Run(blob, variant)
            values = base.inputs(slider=slider, ac=ac)
            base.settle(values, 60)
            for i, c in enumerate(base.graph.controllers):
                x = c.line.inputs[0]
                chosen = c.sets[c.cur]
                key = (i, c.cur, chosen.w)
                if key in seen:
                    continue
                seen.add(key)
                held = dict(values)
                driven = driver_of(base.graph, x)
                if driven is not None:
                    # Temperatures: 2.0 K above. Others: 10 % above the set point, at least 100 (blob units) for small or negative
                    # ones.
                    target = chosen.w + 20 if is_temperature(driven) else chosen.w + max(abs(chosen.w) * 0.1, 100)
                    held[driven] = target
                    wiggle, what = driven, f"held at {target:g}"
                else:                                    # a computed value: drive the skin sensors behind it
                    sensors = sorted(r for r in behind_skin(base.graph, c) if r in held)
                    offset = skin_offset(blob, variant, i, slider, ac) if sensors else None
                    if offset is None:
                        skipped.add(f"controller {c.line.id}: the suite cannot drive its process value ({short(x)})")
                        continue
                    target = chosen.w + 20 - offset
                    for r in sensors:
                        held[r] = target
                    wiggle, what = sensors[0], f"driven to W + 2 K through {', '.join(map(short, sensors))}"
                run = base.fork()
                ctl = run.graph.controllers[i]
                run.wiggle = wiggle
                previous, reached = None, None
                for second in range(REACH_S):
                    run.step(held)
                    if ctl.state == 0:
                        continue
                    res.checked += 1
                    if previous is not None and ctl.u > previous + 1:
                        worst(bad, key, ctl.u - previous,
                              f"controller {ctl.line.id} on {short(x)} {what}: output rises {previous:g} -> {ctl.u:g} "
                              f"(set {ctl.cur}, slider {slider}, {source})")
                    previous = ctl.u
                    if ctl.u <= ctl.sets[ctl.cur].u_min + 1:
                        reached = second
                        break
                if reached is None:
                    worst(bad, (key, "reach"), 1,
                          f"controller {ctl.line.id} on {short(x)} {what} for {REACH_S // 60} min: output "
                          f"{'stays off' if previous is None else f'{previous:g}'}, U_min {ctl.sets[ctl.cur].u_min:g} not reached "
                          f"(set {ctl.cur}, W {ctl.sets[ctl.cur].w:g}, slider {slider}, {source})")
                elif reached > 900:
                    worst(slow, c.line.id, reached, f"controller {ctl.line.id} on {short(x)}: U_min only after "
                                                    f"{reached / 60:.0f} min (set {ctl.cur}, slider {slider}, {source})")
    for text in listed(bad):
        res.fail(text)
    res.findings += listed(slow)
    if skipped:                                          # what cannot be driven is no pass (acceptance criteria)
        res.notes += sorted(skipped)
        if res.status == "pass":
            res.status = "not checked"
    return res


def check_thermal_requests(blob, variant) -> Result:
    """AC-R4: where the hibernate and critical requests start."""
    res = Result()
    probe = Run(blob, variant)
    present = [r for r in (HOT, CRT) if r in probe.graph.outputs]
    temps = [r for r in probe.refs if is_temperature(r)]
    if not present or not temps:
        res.status = "n/a"
        return res
    setpoints = []                                      # in skin terms: a computed value's set points less the blob's offsets
    for i, c in enumerate(probe.graph.controllers):
        if not behind_skin(probe.graph, c):
            continue
        offsets = [skin_offset(blob, variant, i, slider, ac) for slider, ac in ((5, True), (1, True), (2, False))]
        setpoints += [s.w - o for o in offsets if o is not None for s in c.sets]
    top = celsius(max(setpoints)) if setpoints else None
    skins = [r for r in temps if is_skin(r)]
    groups = [(short(r), [r]) for r in temps] + [("all temperatures", temps)]
    if len(skins) > 1:
        groups.append(("all skin sensors", skins))
    thresholds = {}
    for label, refs in groups:
        first = {}
        for slider, ac in ((5, True), (1, True), (2, False)):
            run = Run(blob, variant)
            values = run.inputs(slider=slider, ac=ac)
            for r in refs:
                values[r] = dk(25)
            run.settle(values, 30)
            for step in range(101):
                t = 25 + step * 0.5
                for r in refs:
                    values[r] = dk(t)
                out = run.settle(values, 15)
                res.checked += 1
                asked = [r for r in present if out.get(r) == 2]
                for r in asked:
                    first[r] = min(first.get(r, t), t)
                    if top is not None and t <= top + REQUEST_MARGIN_K:
                        res.fail(f"{name(r)} requested at {t:g} °C on {label}, at or below the highest skin set point {top:g} "
                                 f"+ {REQUEST_MARGIN_K:g} K")
                if label == "all temperatures" and t >= 60 and not asked:
                    res.fail(f"no hibernate or critical request with all temperatures at {t:g} °C (slider {slider})")
        if first:
            thresholds[label] = first
        if label == "all temperatures" and HOT in first and CRT in first and first[CRT] < first[HOT]:
            res.fail(f"O_CRT starts at {first[CRT]:g} °C, below O_HOT at {first[HOT]:g} °C")
    res.violations = sorted(set(res.violations))[:12]
    res.notes.append("highest skin set point: " + (f"{top:g} °C" if top is not None else "no skin controller"))
    for label, first in thresholds.items():
        res.notes.append(f"{label}: " + ", ".join(f"{name(r)} from {t:g} °C" for r, t in sorted(first.items())))
    return res


def check_lost_inputs(blob, variant) -> Result:
    """AC-R5, as decided: never above the unthrottled value; every rise against "input valid" is a finding."""
    res = Result()
    probe = Run(blob, variant)
    limits = [r for r in probe.graph.outputs if is_limit(r)]
    if not limits:
        res.status = "n/a"
        return res
    over, rises = {}, {}
    for slider in SLIDERS:
        for source, ac in SOURCES:
            ceiling = {}
            for soc in (5, 8, 10, 20, 50, 75, 90, 100):
                run = Run(blob, variant)
                out = run.settle(run.inputs(slider=slider, ac=ac, soc=soc), 60)
                for r in limits:
                    if r in out:
                        ceiling[r] = max(ceiling.get(r, out[r]), out[r])
            for soc in (8, 75):
                for temp, seconds in ((COOL_C, 90), (HOT_C, 600)):
                    base = Run(blob, variant)
                    values = base.inputs(slider=slider, ac=ac, soc=soc, temp_c=temp)
                    good = dict(base.settle(values, seconds))
                    given = [r for r in base.refs if values.get(r) is not None]
                    cases = [(short(r), [r]) for r in given]
                    power = [r for r in given if r.guid == inp.POWER]
                    cases += [(label, refs) for label, refs in (
                        ("the group EC data", [r for r in power if 2 <= r.channel % 100 <= 8]),
                        ("the group battery data", power), ("every input", given)) if refs]
                    for label, refs in cases:
                        run = base.fork()
                        lost = dict(values)
                        for r in refs:
                            lost[r] = None
                        out = run.settle(lost, 30)
                        for r in limits:
                            if r not in out or r not in good:
                                continue
                            res.checked += 1
                            where = (f"slider {slider}, {source}, charge {soc} %, {temp:g} °C")
                            if out[r] > ceiling[r] + TOL:
                                case = res.cases.setdefault((label, slider, ac, soc, temp),
                                                            {"refs": tuple(refs), "ceiling": dict(ceiling), "limits": set()})
                                case["limits"].add(r)
                                worst(over, (label, r), out[r] - ceiling[r],
                                      f"without {label}: {name(r)} {fmt(r, out[r])} is above the unthrottled {fmt(r, ceiling[r])} "
                                      f"({where})")
                            if out[r] > good[r] + TOL:
                                worst(rises, (label, r), out[r] - good[r],
                                      f"without {label}: {name(r)} {fmt(r, good[r])} -> {fmt(r, out[r])} ({where})")
    for text in listed(over):
        res.fail(text)
    res.findings += listed(rises)
    return res


CHECKS = (("AC-R1", check_range), ("AC-R2", check_monotonic), ("AC-R3", check_above_setpoint),
          ("AC-R4", check_thermal_requests), ("AC-R5", check_lost_inputs))
