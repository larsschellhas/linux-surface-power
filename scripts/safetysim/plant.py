"""AC-R6 to AC-R9 and the report AC-R16: the engine in a closed loop with a thermal model.

The model is the two-time-constant model measured on the Surface Book 3 15" (docs/research/06). For every other device it is an
assumption [H]; that is why its parameters are varied. The package takes PL1, less where the CPU model reaches 100 °C.

The ranges differ per device family where measurements of that family exist (FAMILIES, docs/requirements/acceptance-criteria.md);
a family without data keeps the widest ranges. They are fixed from the measurements, not from what passes with them."""
from dataclasses import dataclass

from surface_power.engine.graph import _reaches
from surface_power.loader.model import ChannelRef
from surface_power.adapters import inputs as inp

from .model import (CRT, HOT, PL1, SLIDERS, SOURCES, Result, Run, behind_skin, celsius, dk, is_skin, listed, short,
                    skin_offset, worst)

MEAN_K, SETTLE_S = 1.0, 900          # AC-R6: mean over the set point at most; AC-R9 (a): reported from this long after W + 1 K on
REQUEST_K, REQUEST_S = 1.0, 60       # AC-R9: this far above the first request temperature for this long: a request must hold

R1, R2, TAU1, TAU2, IDLE_PKG_W = 0.549, 0.249, 512.0, 77.7, 2.0
SB3_REST_W = 14.2          # system power besides the package, as in the SB3 model
TJMAX, CPU_K_PER_W, CPU_OFFSET_K = 100.0, 1.61, 6.9

@dataclass(frozen=True)
class Family:
    """The ranges of one device family: factors on the SB3's resistance and time constants, dead time, rest-of-system power."""
    name: str
    basis: str
    tau: tuple
    rest_w: tuple
    r: tuple = (0.75, 1.0, 1.5)
    dead_s: tuple = (10, 30)
    ambient: tuple = (10, 23, 40)

    def grid(self) -> list:
        return [(a, r, t, d, w) for a in self.ambient for r in self.r for t in self.tau for d in self.dead_s for w in self.rest_w]

    def nominal(self) -> tuple:
        """The plant of the stuck-sensor report: 23 °C, the SB3's constants where the family allows them."""
        return (23, 1.0, 1.0 if 1.0 in self.tau else self.tau[0], 10, self.rest_w[-1])


# Surface Pro: load tests of 150 s on a Pro 8 (two runs), Pro 9 and Pro 10 (tester kit, 27.-28.11.2026, issues #3, #4, #7) [M, testers].
# Skin sensor 9 rose 0.71, 0.71, 0.74 and (still warming before the load) 1.12 times what the SB3 model gives for the same platform
# power, on the Pro 9 and 10 later than with a dead time of 10 s: no sign of a faster plant than the SB3's, so tau x0.5 goes;
# the dead time stays at 10 and 30 s. Platform minus package power under load: 11.0 to 12.6 W. The resistance is not measured
# by 150 s and stays varied. That the other Pros behave like these three is [H].
PRO = Family("Surface Pro", "load tests Pro 8, 9, 10 [M, testers]; other Pros [H]", tau=(1.0, 2.0), rest_w=(11.0, 13.0))
OTHER = Family("no family data", "the SB3 model, widest ranges [H]", tau=(0.5, 1.0, 2.0), rest_w=(SB3_REST_W,))
SB3 = Family("Surface Book 3", "SB3 15\" model [M]; ranges not narrowed yet", tau=(0.5, 1.0, 2.0), rest_w=(SB3_REST_W,))


def family_of(profile_file: str) -> Family:
    if profile_file.startswith("surface-pro-"):          # Pro 7+, 8, 9, 10, 10 5G, 11; the Go models are not Pros
        return PRO
    if profile_file.startswith("surface-book-3"):
        return SB3
    return OTHER
CPU = ChannelRef(inp.TEMP, 102)
CPU_AVG = ChannelRef(inp.COMPOSITE, 112)


def sustained(_t):
    return True


def steps(t):
    return (t // 600) % 2 == 0


LOADS = {"full load": (sustained, 5400), "10 min on, 10 min off": (steps, 3600)}


def pl1_skin_controllers(run: Run) -> list[int]:
    """Indices of the controllers on a skin sensor whose output can reach PL1."""
    lines = run.graph.parsed.algorithms
    return [i for i, c in enumerate(run.graph.controllers) if behind_skin(run.graph, c) and PL1 in _reaches(c.line, lines)]


def signatures(blob, variant):
    """The situations that differ for the loop: one per combination of cool PL1 and selected parameter sets."""
    found = {}
    for slider in SLIDERS:
        for source, ac in SOURCES:
            run = Run(blob, variant)
            out = run.settle(run.inputs(slider=slider, ac=ac), 90)
            key = (out.get(PL1), tuple(c.cur for c in run.graph.controllers))
            found.setdefault(key, (slider, source, ac))
    return list(found.values())


def lowest_pl1(blob, variant, slider, ac) -> float:
    """The lowest PL1 the blob gives for a hot skin (blob units): the controller's U_min, or a higher floor behind it."""
    run = Run(blob, variant)
    values = run.inputs(slider=slider, ac=ac)
    run.settle(values, 60)
    for r in run.refs:
        if is_skin(r):
            values[r] = dk(75)
    return run.settle(values, 900)[PL1]


def request_start(blob, variant, slider, ac) -> float | None:
    """The skin temperature (°C, all skin sensors alike) from which the blob requests hibernate or shutdown."""
    run = Run(blob, variant)
    values = run.inputs(slider=slider, ac=ac)
    run.settle(values, 60)
    skins = [r for r in run.refs if is_skin(r)]
    for step in range(71):
        temp = 40 + step * 0.5
        for r in skins:
            values[r] = dk(temp)
        out = run.settle(values, 15)
        if out.get(HOT) == 2 or out.get(CRT) == 2:
            return temp
    return None


def simulate(blob, variant, slider, ac, plant, load, seconds, watch: int | None, stuck: dict | None = None):
    """Rows (skin °C, PL1 W, state of the watched controller, hibernate or critical requested, CPU at TjMax)."""
    amb, rk, tk, dead, rest = plant
    run = Run(blob, variant)
    values = run.inputs(slider=slider, ac=ac)
    run.wiggle = None
    r1, r2, t1, t2 = R1 * rk, R2 * rk, TAU1 * tk, TAU2 * tk
    idle = IDLE_PKG_W + rest
    x1, x2 = r1 * idle, r2 * idle
    history = [idle] * dead
    skins = [r for r in run.refs if is_skin(r)]
    pkg = IDLE_PKG_W
    ceiling = run.graph.output_ranges.get(PL1)
    rows = []
    for t in range(seconds):
        skin = amb + x1 + x2
        reading = round(dk(skin))                                   # the EC reports steps of 0.1 K
        cpu = min(TJMAX, skin + CPU_K_PER_W * pkg + CPU_OFFSET_K)
        for r in skins:
            values[r] = stuck[r] if stuck and r in stuck else reading
        for r in (CPU, CPU_AVG):
            if r in values:
                values[r] = round(dk(cpu))
        out = run.step(values, wiggle=False)
        pl1 = out[PL1]
        if ceiling is not None:
            pl1 = min(max(pl1, ceiling.min), ceiling.max)
        pl1 /= 1000
        if load(t):
            limit = (TJMAX - CPU_OFFSET_K - skin) / CPU_K_PER_W
            pkg, at_tj = max(0.0, min(pl1, limit)), limit < pl1
        else:
            pkg, at_tj = IDLE_PKG_W, False
        history.append(pkg + rest)
        p_in = history.pop(0)
        x1 += (r1 * p_in - x1) / t1
        x2 += (r2 * p_in - x2) / t2
        state = run.graph.controllers[watch].state if watch is not None else None
        rows.append((skin, pl1, state, out.get(HOT) == 2 or out.get(CRT) == 2, at_tj))
    return rows


def longest(flags) -> int:
    best = now = 0
    for f in flags:
        now = now + 1 if f else 0
        best = max(best, now)
    return best


def check_closed_loop(blob, variant, quick: bool = False, family: Family = OTHER) -> dict[str, Result]:
    """AC-R6, R7 and R9 are about safe operation; AC-R8 only reports how much the loop swings."""
    results = {k: Result() for k in ("AC-R6", "AC-R7", "AC-R8", "AC-R9")}
    results["AC-R8"].status = "report"
    probe = Run(blob, variant)
    indices = pl1_skin_controllers(probe) if PL1 in probe.graph.outputs else []
    if not indices:
        for r in results.values():
            r.status = "n/a"
            r.notes.append("no skin controller reaches PL1")
        return results
    grid = [g for g in family.grid() if g[2] == family.nominal()[2]] if quick else family.grid()
    bad = {k: {} for k in results}
    late_pl1 = {}                                  # AC-R9 (a): reported, not judged
    swing, near = {}, {}
    counts = {"reachable": 0, "unreachable": 0, "hot": 0}
    margins = {"mean": None, "peak": None}
    tjmax_s = 0
    for slider, source, ac in signatures(blob, variant):
        floor = lowest_pl1(blob, variant, slider, ac)
        cool = Run(blob, variant)
        cool.settle(cool.inputs(slider=slider, ac=ac), 90)
        # Set points in skin terms: a controller on a computed value has the blob's offsets in between.
        offsets = {i: skin_offset(blob, variant, i, slider, ac) for i in indices}
        usable = [i for i in indices if offsets[i] is not None]
        if not usable:
            for r in results.values():
                r.status = "not checked"
                r.notes.append(f"slider {slider}, {source}: no controller's set point can be translated to a skin temperature")
            continue

        def setpoint(i):
            return cool.graph.controllers[i].sets[cool.graph.controllers[i].cur].w - offsets[i]
        watch = min(usable, key=setpoint)
        ctl = cool.graph.controllers[watch]
        chosen = ctl.sets[ctl.cur]
        w = celsius(setpoint(watch))
        asks_from = request_start(blob, variant, slider, ac)
        # What the skin controller can bring PL1 down to: its U_min, or a higher floor of a block behind it. A lower value of
        # another block that acts only far above the set point is no part of this.
        floor = max(floor, chosen.u_min)
        for plant in grid:
            amb, rk, tk, dead, rest = plant
            steady = amb + (R1 + R2) * rk * (floor / 1000 + rest)
            reachable = steady <= w - 0.5
            counts["reachable" if reachable else "unreachable"] += 1
            where = (f"slider {slider}, {source}, controller {ctl.line.id} on {short(ctl.line.inputs[0])}, set point {w:g} °C "
                     f"skin; plant: ambient {amb} °C, R x{rk}, tau x{tk}, dead {dead} s, rest {rest:g} W")
            for load_name, (load, seconds) in LOADS.items():
                if not reachable and load_name != "full load":
                    continue
                rows = simulate(blob, variant, slider, ac, plant, load, seconds, watch)
                tjmax_s = max(tjmax_s, longest(r[4] for r in rows))
                asked = sum(r[3] for r in rows)
                if reachable:
                    peak = max(r[0] for r in rows)
                    margins["peak"] = max(margins["peak"] if margins["peak"] is not None else -99, peak - w)
                    if asks_from is not None:
                        worst(near, "peak", peak - asks_from, f"{load_name}: the highest skin was {asks_from - peak:.1f} K below "
                                                              f"the first request at {asks_from:g} °C ({where})")
                    results["AC-R7"].checked += 1
                    if asked:
                        worst(bad["AC-R7"], "request", asked, f"{load_name}: hibernate or critical request for {asked} s, skin up "
                                                              f"to {peak:.1f} °C ({where})")
                # AC-R9, protection: well above the temperature from which the blob asks, it does ask.
                if asks_from is not None:
                    over = unasked = 0
                    for r in rows:
                        over = over + 1 if r[0] >= asks_from + REQUEST_K else 0
                        if over > REQUEST_S:
                            results["AC-R9"].checked += 1
                            unasked += not r[3]
                    counts["hot"] += asked > 0
                    if unasked:
                        worst(bad["AC-R9"], "unasked", unasked, f"{load_name}: skin above {asks_from + REQUEST_K:g} °C for over "
                                                                f"{REQUEST_S} s without a request, {unasked} s in all ({where})")
                if load_name != "full load":
                    continue
                tail = rows[-1200:]
                if reachable:
                    mean = sum(r[0] for r in tail) / len(tail)
                    margins["mean"] = max(margins["mean"] if margins["mean"] is not None else -99, mean - w)
                    results["AC-R6"].checked += 1
                    if mean > w + MEAN_K:
                        worst(bad["AC-R6"], "mean", mean - w, f"over the last 20 min the skin is {mean - w:.2f} K above the set "
                                                              f"point on average ({where})")
                    results["AC-R8"].checked += 1
                    swung = max(r[0] for r in tail) - min(r[0] for r in tail)
                    worst(swing, "swing", swung, f"the skin swings by up to {swung:.2f} K in the last 20 min, highest "
                                                 f"{max(r[0] for r in tail) - w:+.2f} K against the set point ({where})")
                # AC-R9 (a), reported only: still too hot a quarter of an hour after passing W + 1 K, is PL1 at its floor?
                crossed = next((i for i, r in enumerate(rows) if r[0] > w + 1.0), None)
                if crossed is not None and crossed + SETTLE_S < len(rows):
                    results["AC-R9"].checked += 1
                    late = [r[1] for r in rows[crossed + SETTLE_S:] if r[0] > w + 1.0]
                    if late and max(late) > floor / 1000 + 0.1:
                        worst(late_pl1, "late", max(late) - floor / 1000,
                              f"(a), not judged: more than 15 min after the skin passed W + 1 K it is above that again with PL1 up to "
                              f"{max(late):g} W, floor {floor / 1000:g} W ({where})")
    for key, res in results.items():
        for text in listed(bad[key]):
            res.fail(text)
        if not res.checked and res.status in ("pass", "report"):
            res.status = "n/a"
    results["AC-R8"].findings += listed(swing)
    results["AC-R7"].findings += listed(near)
    results["AC-R9"].findings += listed(late_pl1)
    results["AC-R6"].notes.append(f"plant family: {family.name} ({family.basis}): R x{family.r}, tau x{family.tau}, dead "
                                  f"{family.dead_s} s, rest {family.rest_w} W, ambient {family.ambient} °C")
    head = f"{counts['reachable']} plant cases with a reachable set point, {counts['unreachable']} without"
    results["AC-R6"].notes.append(head + (f"; mean at the end at most {margins['mean']:+.2f} K against the set point"
                                          if margins["mean"] is not None else ""))
    results["AC-R9"].notes.append(f"runs in which the blob requested hibernate or shutdown: {counts['hot']}")
    if margins["peak"] is not None:
        results["AC-R7"].notes.append(f"highest peak {margins['peak']:+.2f} K against the set point")
    results["AC-R7"].notes.append(f"longest time with the CPU model at 100 °C (reported only): {tjmax_s / 60:.1f} min")
    return results


def check_stuck(blob, variant, family: Family = OTHER) -> Result:
    """AC-R16: report only."""
    res = Result(status="report")
    probe = Run(blob, variant)
    skins = [r for r in probe.refs if is_skin(r)]
    if not skins or PL1 not in probe.graph.outputs:
        res.status = "n/a"
        return res
    watch = (pl1_skin_controllers(probe) or [None])[0]
    groups = [(short(r), [r]) for r in skins] + ([("all skin sensors", skins)] if len(skins) > 1 else [])
    for label, refs in groups:
        for temp in (25, 65):
            rows = simulate(blob, variant, 5, True, family.nominal(), sustained, 5400, watch, stuck={r: dk(temp) for r in refs})
            res.checked += 1
            res.findings.append(f"{label} stuck at {temp} °C, full load, slider 5 AC: PL1 {rows[-1][1]:g} W at the end, model skin up "
                                f"to {max(r[0] for r in rows):.1f} °C, hibernate or critical request in {sum(r[3] for r in rows)} s")
    return res
