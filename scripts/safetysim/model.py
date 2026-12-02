"""What the checks share: which blobs belong to a profile, the nominal inputs, and how an engine is run and judged.

All limits come from the blob (G-2). The numbers here are inputs of the scenarios, not limits."""
import copy
import glob
import importlib.util
import os
import pickle
from dataclasses import dataclass, field

from surface_power import supervisor
from surface_power.adapters import inputs as inp
from surface_power.adapters.cpufreq import THROTTLE
from surface_power.engine.engine import Engine
from surface_power.engine.graph import build_graph, feeding
from surface_power.engine.scheduler import Scheduler
from surface_power.loader.model import ChannelRef
from surface_power.loader.source import load

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CORPUS = os.path.join(REPO, "docs", "research", "raw", "tools", "fw")

LIMITS = "0B7B5350-BB8C-4459-8D4A-A75C57073801"
ACTIONS = "110DF2A4-5995-473C-92FD-3CAC40EE2E6C"
POWER_CHANNELS = {51: "PL1", 52: "PL2", 53: "PL4", 54: "psys PL1", 55: "psys PL2", 59: "PL3", 201: "dGPU", 205: "CPU+dGPU budget"}
PL1 = ChannelRef(LIMITS, 51)
HOT, CRT = ChannelRef(ACTIONS, 1), ChannelRef(ACTIONS, 2)
SLIDER = ChannelRef(inp.SYSTEM, 1)
SLIDERS = range(1, 11)
SOURCES = (("AC", True), ("battery", False))
TOL = 100.0                      # 0.1 W in blob units (mW); 0.1 point for throttle requests is TOL_PCT
TOL_PCT = 0.1
COOL_C, HOT_C = 35.0, 52.0


def dk(celsius: float) -> float:
    return 2731 + celsius * 10


def celsius(value_dk: float) -> float:
    return (value_dk - 2731) / 10


def short(ref: ChannelRef) -> str:
    return f"{ref.guid[:8]}/{ref.channel}"


def name(ref: ChannelRef) -> str:
    if ref.guid == LIMITS and ref.channel in POWER_CHANNELS:
        return POWER_CHANNELS[ref.channel]
    if ref == HOT:
        return "O_HOT"
    if ref == CRT:
        return "O_CRT"
    return short(ref)


def fmt(ref: ChannelRef, value) -> str:
    if value is None:
        return "-"
    return f"{value / 1000:g} W" if ref.guid == LIMITS and ref.channel in POWER_CHANNELS else f"{value:g}"


def is_limit(ref: ChannelRef) -> bool:
    return ref.guid == LIMITS and ref.channel in POWER_CHANNELS


def is_temperature(ref: ChannelRef) -> bool:
    return ref.guid == inp.TEMP or ref == ChannelRef(inp.COMPOSITE, 112)


def is_skin(ref: ChannelRef) -> bool:
    return ref.guid == inp.TEMP and 500 < ref.channel < 700


def nominal(ref: ChannelRef, slider: int = 5, ac: bool = True, soc: float = 75, temp_c: float = COOL_C, posture: int = 1,
            psu: float | None = None, peak: float | None = None) -> float | None:
    """The value of a device input in a nominal situation, in blob units. None: Linux does not provide it."""
    g, c = ref.guid, ref.channel
    if g == inp.TEMP:
        return dk(temp_c)
    if g == inp.SYSTEM:
        return slider if c == 1 else None
    if g == inp.POSTURE:
        return posture if c == 1 else 0
    if g == inp.LID:
        return 1
    if g == inp.POWER:
        if c in (1, 101):
            return soc
        # On the supply a battery that is not full charges (negative current; a Pro 10 reported -4044 mA). A current of 0 with
        # "not at max charge" is not a nominal state: the Pro 10 blob reads it as "the supply does not charge the battery" and
        # lowers PL1 to 8 W.
        full = soc >= 100
        table = {2: 100000, 3: 60000, 4: 100, 5: 8000, 6: 10000, 7: 65000 if ac else 0, 8: 60000 if ac else 0,
                 10: 0 if ac else 15000, 12: (0 if full else -2000) if ac else 1500, 13: 20, 16: 1 if full and ac else 0}
        if c == 7 and psu is not None and ac:
            return psu
        if c in (8, 108) and psu is not None and ac:
            return min(psu, 60000)
        if c in (2, 102) and peak is not None:
            return peak
        return table.get(c % 100)
    if g == inp.STATE:
        return {3: 10000, 31: 0 if ac else 1, 42: 50}.get(c)
    if g == inp.MS_NOTIFY:
        return 4
    if g == inp.SPT:
        return 0 if c == 9 else None
    if g == inp.COMPOSITE:
        if c == 112:
            return dk(max(temp_c, 50.0))
        return {5: 0, 113: 0}.get(c)
    return None


# --- the corpus ---

@dataclass
class Blob:
    label: str
    path: str
    parsed: object


@dataclass
class Device:
    profile: supervisor.Profile
    platform: str
    blobs: list = field(default_factory=list)


def _device_table() -> tuple[dict, dict]:
    """Package folder -> profile file, and the platform per folder: the table of scripts/device-docs.py."""
    spec = importlib.util.spec_from_file_location("device_docs", os.path.join(REPO, "scripts", "device-docs.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.DEVICES, mod.PLATFORM


def devices(corpus: str = CORPUS) -> tuple[list[Device], list[str]]:
    """Every profile with all blobs of its devices, and what could not be assigned (a profile without a blob cannot pass)."""
    table, platforms = _device_table()
    profiles = {p.file: p for p in supervisor.load_profiles()}
    found: dict[str, Device] = {}
    problems = []

    def blobs_of(folder, only=None):
        files = sorted(glob.glob(os.path.join(corpus, folder, "keep", "SurfaceUpdate", "*", "*.bin")))
        return [f for f in files if "mptf" not in f.lower() and "sstd" not in f.lower() and (only is None or only in os.path.basename(f))]

    def add(profile_file, folder, files, platform):
        p = profiles.get(profile_file)
        if p is None:
            problems.append(f"{folder}: profile {profile_file} does not exist")
            return
        d = found.setdefault(profile_file, Device(p, platform))
        for f in files:
            d.blobs.append(Blob(os.path.basename(f), f, load(f).parsed))

    for folder, entry in table.items():
        if folder == "sb3":
            add("surface-book-3-15.toml", folder, blobs_of(folder, "15in"), "intel")
            add("surface-book-3.toml", folder, blobs_of(folder), "intel")        # the 13" and every unknown variant
            continue
        if entry[2] is not None:
            add(entry[2], folder, blobs_of(folder), platforms.get(folder, "intel"))
    for file in sorted(profiles):
        if not found.get(file) or not found[file].blobs:
            problems.append(f"{file}: no blob of this device in the corpus")
    return [found[f] for f in sorted(found) if found[f].blobs], problems


# --- running the engine ---

class Run:
    """An engine with its scheduler and a clock. Inputs get a tiny wiggle on one channel, as real sensors do: with perfectly
    constant inputs a `direct` controller that went from OFF to ACTIVE never gets its timer (spec controller 4.2)."""

    def __init__(self, blob: Blob, variant: str):
        self.graph = build_graph(blob.parsed, variant)
        self.engine = Engine(self.graph)
        self.sched = Scheduler(self.engine)
        self.t = 0
        self.refs = sorted(self.graph.inputs)
        wiggle = [r for r in self.refs if is_temperature(r)] or [r for r in self.refs if r.guid == inp.POWER]
        self.wiggle = wiggle[0] if wiggle else None

    def inputs(self, **situation) -> dict:
        return {r: nominal(r, **situation) for r in self.refs}

    def step(self, values: dict, wiggle: bool = True) -> dict:
        if wiggle and self.wiggle is not None and values.get(self.wiggle) is not None and (self.t // 1000) % 2:
            values = dict(values)
            values[self.wiggle] += 0.001
        self.sched.step(self.t, values)
        self.t += 1000
        return self.engine.rounded_outputs()

    def settle(self, values: dict, seconds: int) -> dict:
        out = {}
        for _ in range(seconds):
            out = self.step(values)
        return out

    def fork(self) -> "Run":
        """A copy that runs on by itself. A pickle round trip does what copy.deepcopy does, in a fraction of the time (most of
        AC-R5 was spent copying). An engine with computed expressions holds functions that pickle cannot take (the blobs of the
        Laptop 7, among others); deepcopy shares such functions between the copies and is used there."""
        try:
            return pickle.loads(pickle.dumps(self, pickle.HIGHEST_PROTOCOL))
        except (pickle.PicklingError, AttributeError, TypeError):
            return copy.deepcopy(self)

    def skin_controllers(self) -> list:
        """Controllers with a skin sensor behind their process value, directly or through computed values."""
        return [c for c in self.graph.controllers if behind_skin(self.graph, c)]


def behind_skin(graph, controller) -> set:
    return {s for s in feeding(controller.line.inputs[0], graph.parsed.algorithms) if is_skin(s)}


def skin_offset(blob, variant: str, index: int, slider: int = 5, ac: bool = True) -> float | None:
    """Process value minus skin temperature (blob units) of controller `index`: 0 for a controller on a sensor, the blob's own
    offsets where it regulates on a computed value (Pro 8: posture and power mode). None: the value does not follow the skin
    one to one, so the suite cannot translate its set point."""
    run = Run(blob, variant)
    ctl = run.graph.controllers[index]
    if ctl.line.inputs[0] in run.graph.inputs:
        return 0
    seen = []
    for temp in (45, 47):
        run.settle(run.inputs(slider=slider, ac=ac, temp_c=temp), 120)
        seen.append(ctl.inputs[0].value - dk(temp))
    return seen[0] if abs(seen[1] - seen[0]) <= 1.5 else None


@dataclass
class Result:
    """The outcome of one criterion for one blob."""
    status: str = "pass"                       # "pass", "FAIL", "n/a", "not checked", "report"
    violations: list = field(default_factory=list)
    findings: list = field(default_factory=list)
    notes: list = field(default_factory=list)
    checked: int = 0
    cases: dict = field(default_factory=dict)      # AC-R5: the situations the blob's computation violates, for the daemon replay

    def fail(self, text: str) -> None:
        self.status = "FAIL"
        self.violations.append(text)


def worst(entries: dict, key, amount: float, text: str) -> None:
    """Keep the worst case per key: {key: (amount, text, count)}."""
    old = entries.get(key)
    count = 1 if old is None else old[2] + 1
    if old is None or amount > old[0]:
        entries[key] = (amount, text, count)
    else:
        entries[key] = (old[0], old[1], count)


def listed(entries: dict) -> list[str]:
    return [f"{text} (in {count} cases; the worst one is shown)" if count > 1 else text
            for _amount, text, count in sorted(entries.values(), key=lambda e: -e[0])]


__all__ = [n for n in dir() if not n.startswith("__")] + ["THROTTLE"]
