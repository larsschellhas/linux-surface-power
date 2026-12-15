"""surface-powerd: the control daemon (spec supervisor 1, 7-9; monitoring).

States:
    control    engine outputs are written through the output stage
    dry-run    everything is computed and logged, nothing is written (untested devices, --dry-run)
    emergency  limits are only lowered, never raised (spec supervisor 4.2); the fans go back to the EC; the engine keeps running
    yielded    another process changes our limits: firmware values once, then hands off until restart
    paused     between "before sleep" and "after resume"

Signals: SIGTERM/SIGINT stop (restore firmware values); SIGUSR2 = before sleep; SIGUSR1 = after resume. The systemd sleep hook
sends the two USR signals. Without the hook, a jump between CLOCK_BOOTTIME and CLOCK_MONOTONIC is taken as a resume.
"""
import argparse
import datetime as dt
import faulthandler
import os
import select
import signal
import socket
import sys
import time

from . import monitor, supervisor
from .adapters import inputs as inp
from .adapters.actions import HOT, ThermalActions, hibernation_set_up, runner_for
from .adapters.cpufreq import THROTTLE, ThrottleStage
from .adapters import notneeded
from .adapters.prochot import BATT_MODE, ProchotStage
from .adapters.fan import FanStage, NullTransport, handles as fan_handles
from .adapters import gpu
from .adapters.gpu import ClockCapStandIn
from .adapters.gpuclock import ClockHelper
from .adapters import plpath, rapl_copies
from .adapters import outputs as outputs_mod
from .adapters.outputs import OutputStage, PathFailure
from .engine.engine import Engine
from .engine.graph import build_graph, feeding, outputs_reached_by
from .engine.pid import STATE_NAMES
from .engine.registry import INTERNAL_NODE
from .engine.scheduler import Scheduler
from .loader.errors import BlobError
from .loader.model import ChannelRef

# Inputs whose absence is a documented deviation with a Windows fallback (spec deviations): they never block control.
ACCEPTED_ABSENT = frozenset({ChannelRef(inp.STATE, 41)})  # display brightness, DV-3
from .loader.source import EFIVAR, NoBlob, load

LIMITS_GUID = "0B7B5350-BB8C-4459-8D4A-A75C57073801"
DGPU = ChannelRef(LIMITS_GUID, 201)    # dGPU limit; written only through the opt-in stand-in (DO-1)
OUTPUT_NAMES = {51: "PL1", 52: "PL2", 53: "PL4", 54: "psys PL1", 55: "psys PL2", 59: "PL3", 70: "battery mode", 201: "dGPU"}


class Idle(Exception):
    """Nothing to do on this device (FR-D2). The daemon exits without writing anything."""


class _NoTransport:
    def request(self, tid, cid, iid=1):
        return None


def parse_args(argv=None):
    ap = argparse.ArgumentParser(prog="surface-powerd", description="Surface SMF power management daemon.")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="compute and log, write nothing")
    mode.add_argument("--control", action="store_true", help="write limits even on an untested device")
    ap.add_argument("--blob", help="blob file (default: the UEFI variable)")
    ap.add_argument("--variant", choices=("classic", "direct"), help="override the controller variant")
    ap.add_argument("--root", default="/", help=argparse.SUPPRESS)          # fake sysfs root for tests
    ap.add_argument("--run-dir", default="/run/surface-power")
    ap.add_argument("--state-dir", default="/var/lib/surface-power")
    ap.add_argument("--gpu-clock-socket", help="socket of the clock helper surface-gpu-clockd "
                                              "(default /run/surface-gpu-clock/sock)")
    ap.add_argument("--dgpu-clock-cap", action="store_true",
                    help="enable the dGPU clock-cap stand-in (deviation DO-1) even if the profile does not")
    ap.add_argument("--allow-partial-outputs", action="store_true",
                    help="control even if some outputs of the blob have no Linux path (field tests only)")
    ap.add_argument("--no-ec", action="store_true", help="do not send EC requests (platform power data stays invalid)")
    ap.add_argument("--no-dptf-fds", action="store_true",
                    help="open the battery DPTF attributes at every read instead of keeping them open")
    ap.add_argument("--no-lid-evdev", action="store_true",
                    help="read the lid from ACPI at every cycle instead of the kernel lid switch")
    # Both paths were opt-in under these names until 13.12.2026; still accepted, so that units which pass them keep starting.
    ap.add_argument("--experimental-dptf-fds", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--experimental-lid-evdev", action="store_true", help=argparse.SUPPRESS)
    return ap.parse_args(argv)


def _sd_notify(message: str) -> None:
    addr = os.environ.get("NOTIFY_SOCKET")
    if not addr:
        return
    if addr.startswith("@"):
        addr = "\0" + addr[1:]
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
            s.sendto(message.encode(), addr)
    except OSError:
        pass


def _watchdog(armed: bool) -> None:
    """Switch the systemd watchdog off for a system sleep and on again after it (spec supervisor 8). systemd measures the
    deadline on CLOCK_MONOTONIC, which can run on during s2idle while the daemon is frozen (283 s once, and the watchdog
    killed the daemon right after the resume [M, SB3, 29.11.2026]; that the deadline passed during the sleep is [H]).
    WATCHDOG=1 in the same message starts the new deadline from now."""
    interval = os.environ.get("WATCHDOG_USEC")                  # set by systemd for a unit with WatchdogSec=
    if interval:
        _sd_notify(f"WATCHDOG=1\nWATCHDOG_USEC={interval if armed else 0}")


_sleep, _clock = time.sleep, time.monotonic      # replaced in tests


def _foreign_text(c) -> str:
    """One foreign change for the log: a limit in W, a window in s, the MMIO enable bit, or the MSR copy on the mmio path."""
    if c.ref == "enabled":
        return f"MMIO enabled ({c.expected_uw} -> {c.found_uw})"
    if isinstance(c.ref, str):
        name, window = f"MSR copy {c.ref}", c.ref.endswith("window")
    else:
        name = OUTPUT_NAMES.get(c.ref.channel, str(c.ref)) if c.ref.guid == LIMITS_GUID else str(c.ref)
        window = c.ref.guid != LIMITS_GUID
        if window and c.ref.channel == 61:
            name = "PL1 window"
    unit = "s" if window else "W"
    return f"{name} ({(c.expected_uw or 0) / 1e6:g} -> {(c.found_uw or 0) / 1e6:g} {unit})"


def _celsius(dk: float) -> float:
    return round((dk - 2731) / 10, 1)


class Daemon:
    def __init__(self, args, journal: monitor.Journal | None = None, fan_transport=None, ec_transport=None):
        self.args = args
        self.journal = journal or monitor.Journal()
        self.log = self.journal.log
        root = args.root
        self.device = supervisor.detect(root)
        if not self.device.supported:
            raise Idle(f"not a Surface SMF device (vendor {self.device.vendor!r}, SMF {self.device.smf})")
        self.profile = supervisor.find_profile(self.device)
        blob_path = args.blob or (EFIVAR if root == "/" else os.path.join(root, EFIVAR.lstrip("/")))
        try:
            self.loaded = load(blob_path if (args.blob or root != "/") else None)
        except NoBlob as e:
            raise Idle(str(e)) from None
        except BlobError as e:
            raise Idle(f"blob not usable: {e}") from None
        variant = args.variant or (self.profile.variant if self.profile else "direct")
        try:
            self.graph = build_graph(self.loaded.parsed, variant)
        except BlobError as e:
            raise Idle(f"blob not usable: {e}") from None
        self.engine = Engine(self.graph)
        self.sched = Scheduler(self.engine)

        # Mode (spec supervisor 2, FR-D3).
        if args.dry_run:
            self.mode = "dry-run"
        elif args.control or (self.profile and self.profile.tested):
            self.mode = "control"
        else:
            self.mode = "dry-run"
        if self.mode == "control" and supervisor.thermald_running(root):
            raise Idle("thermald is running and would fight over PL1; stop it (systemd: Conflicts=) or use --dry-run")
        if not self.graph.usable_for_control and self.mode == "control":
            self.log("warning", "blob has unsupported blocks on an output path; dry-run only")
            self.mode = "dry-run"
        self.state = self.mode
        self.emergency_writes = False         # an emergency that started from control: limits are lowered (supervisor 4.2)
        self.dgpu_ceiling_w: float | None = None

        # Inputs.
        transport = _NoTransport() if args.no_ec else ec_transport
        dtx = (lambda: None) if root != "/" else inp.dtx_device_mode
        self.platform = inp.PlatformPower(root, transport=transport, dptf_fds=not args.no_dptf_fds)
        self.posture = inp.Posture(root, dtx, lid_evdev=not args.no_lid_evdev)
        self.battery_ec = inp.BatteryEcState(root, transport=transport)
        if not args.no_ec:
            self.platform.log = self.battery_ec.log = self.log
        self.gpu_gate = gpu.GpuGate(root, gpu.find_nvidia_gpu(root))      # one idle gate for every NVML user
        sources = [inp.HwmonTemperatures(root), inp.SliderState(root), inp.Batteries(root), self.posture,
                   self.platform, inp.DisplayBrightness(root), inp.PlatformEvents(root), inp.BatteryCurrent(root),
                   self.battery_ec, inp.StandbyPhase(root), inp.UsbSourcePower(root),
                   inp.DgpuOnBattery(root), inp.ProximitySensor(root), inp.XboxController(root),
                   inp.DgpuSensors(root, gate=self.gpu_gate), inp.CpuTempAverage(root)]
        self.cpu_ref = ChannelRef(inp.TEMP, 102)
        # The temperatures behind the controllers' process values: some blobs regulate on a computed value (Pro 8: a skin sensor
        # plus offsets), so the way back through the internal nodes counts, not only a direct input (spec supervisor 4).
        process = [c.line.inputs[0] for c in self.graph.controllers]
        lines_in = self.loaded.parsed.algorithms
        self.process_temps = sorted({s for ref in process for s in feeding(ref, lines_in) if s.guid == inp.TEMP})
        # The emergency rules and the backstop watch every skin sensor the blob reads, also one that only reaches the thermal
        # actions.
        self.skin_refs = sorted({r for r in self.graph.inputs if inp.is_skin_channel(r)} | set(self.process_temps))
        # The blob's validity range of every input line: a reading outside it is a failed read (FR-I2, spec inputs 2).
        ranges = {c.ref: (c.min, c.max) for c in self.loaded.parsed.input_channels}
        self.reader = inp.InputReader(set(self.graph.inputs) | {self.cpu_ref}, sources, ranges)
        self.slider = next(s for s in sources if isinstance(s, inp.SliderState))

        # Outputs. PL path first (spec kernel-mmio-daemon 2): once at start, before the snapshot.
        p = self.profile
        self.pl_path = plpath.choose(root, args.run_dir, p.mmio if p else None)
        # Spec 2.5: watch for a writable zone that appears later only where none was there at start (not after a switch-off).
        self.mmio_later_watch = plpath.writable_zone(root)[0] is None
        kw = dict(narrow=p.narrow if p else None, pl3=p.pl3 if p else None, pl4=p.pl4 if p else None,
                  mmio_zone=self.pl_path.zone)
        self.outputs = OutputStage(root, self.graph.output_ranges, dry_run=(self.mode != "control"), **kw)
        self.preview = OutputStage(root, self.graph.output_ranges, dry_run=True, **kw)
        # Throttle requests (spec outputs 8): frequency caps for CPU policies and the GPU, where this machine has them.
        throttle_refs = [r for r in self.graph.outputs if r.guid == THROTTLE]
        self.throttle = ThrottleStage(root, throttle_refs, dry_run=(self.mode != "control"))
        self.throttle_preview = ThrottleStage(root, throttle_refs, dry_run=True)

        # Fan and charging outputs (spec outputs 9): SAM requests through the debug device, or the kernel's own path.
        fan_refs = [r for r in self.graph.outputs if fan_handles(r)]
        if fan_transport is None:
            fan_transport = NullTransport() if args.no_ec else None
        fkw = dict(transport=fan_transport, thresholds=bool(p and p.fan_thresholds),
                   kernel_fan_profiles=p.kernel_fan_profiles if p else 1)
        self.fan = FanStage(root, fan_refs, self.graph.output_ranges, dry_run=(self.mode != "control"),
                            on_touch=self._fan_touch, **fkw)
        self.fan_preview = FanStage(root, fan_refs, self.graph.output_ranges, dry_run=True, **fkw)
        # Battery mode (70): one EC request when it turns 1 (spec outputs 10); shares the debug device with the fan stage.
        batt_refs = [r for r in self.graph.outputs if r == BATT_MODE]
        self.prochot = ProchotStage(root, batt_refs, transport=self.fan.transport, dry_run=(self.mode != "control"))
        self.prochot_preview = ProchotStage(root, batt_refs, transport=self.fan.transport, dry_run=True)

        # dGPU stand-in (DO-1, per profile): with it, the dGPU limit counts as a written output.
        self.dgpu = None
        self.dgpu_pending = None          # the stand-in waits for an absent input (base detached at start), spec supervisor 4.1
        self.dgpu_wait: set = set()
        self.dgpu_note = ""
        written = set(self.outputs.targets)
        # Thermal-policy actions (hibernate / power off, spec outputs 7): handled wherever the blob has them.
        hibernate = hibernation_set_up(root, args.run_dir)
        self.actions = ThermalActions(runner=runner_for(root), hibernate=hibernate)
        self.log("notice", "thermal actions: a hot request starts with hibernate" if hibernate else
                 "thermal actions: hibernation is not set up (no resume device at boot): a hot request starts with suspend")
        written |= self.actions.channels & set(self.graph.outputs)
        written |= {r for r in throttle_refs if self.throttle.has_target(r)}
        written |= {r for r in fan_refs if self.fan.has_path(r)}
        written |= {r for r in batt_refs if self.prochot.has_path(r)}
        # Outputs with documented evidence that Linux needs nothing for them (spec outputs 10): covered, but shown as such.
        self.not_needed = {r: notneeded.reason(r, root) for r in self.graph.outputs if notneeded.reason(r, root)}
        written |= set(self.not_needed)
        # PL4 and PL3 keep their value while an EC input on their path is invalid: their fallback would be far below the
        # firmware value (Pro 10: the blob's PL4 fallback is 20 W) [D].
        lines_ = self.loaded.parsed.algorithms
        ec_inputs = [r for r in self.graph.inputs if r.guid == inp.POWER and r.channel % 100 not in (1, 10, 12, 13, 16)]
        self.ec_guard = {out: [r for r in ec_inputs if out in outputs_reached_by(r, lines_)]
                         for out in (ChannelRef(LIMITS_GUID, 53), ChannelRef(LIMITS_GUID, 59)) if out in self.outputs.targets}
        # Profile option dgpu_clock_cap_dry_run (spec outputs 6.2): observe only. The stand-in computes and logs the cap it would
        # set, in control mode too, and the dGPU limit stays a log-only output (it does not count as written).
        self.dgpu_observe = bool(p and p.dgpu_clock_cap_dry_run) and not (args.dgpu_clock_cap or (p and p.dgpu_clock_cap))
        if (args.dgpu_clock_cap or (p and (p.dgpu_clock_cap or p.dgpu_clock_cap_dry_run))) and DGPU in self.graph.outputs:
            self.dgpu = ClockCapStandIn(root, dry_run=(self.mode != "control") or self.dgpu_observe, gate=self.gpu_gate,
                                        setter=ClockHelper(args.gpu_clock_socket or
                                                           os.path.join(root, "run/surface-gpu-clock/sock")),
                                        marker=os.path.join(args.run_dir, "gpu-cap"))
            if self.dgpu.pci is None:
                # A model variant without an NVIDIA dGPU (e.g. a Surface Book 3 13" i5): the dGPU limit has nothing to act on. It
                # counts as not needed instead of as a written output whose stand-in does nothing (found in the report review, 25.11.2026).
                self.not_needed[DGPU] = "no NVIDIA dGPU in this machine: the dGPU limit has nothing to act on"
                self.dgpu = None
                written.add(DGPU)
            elif not self.dgpu_observe:
                written.add(DGPU)

        # Inputs this system never provides (spec supervisor 2). They are fine as long as they only reach log-only outputs
        # (SB3: base sensors 605/609 -> dGPU limit). If one reaches a limit that Linux writes, the blob would run on a
        # fallback the designers did not intend for normal operation: then control is not allowed, only dry-run.
        self.mode_reason = ""
        lines = self.loaded.parsed.algorithms
        # An output that Linux does not need (spec outputs 10) is covered, not written: a missing input that reaches only such an
        # output does not block control (found in the report review, 25.11.2026: 110DF2A4/3 blocked the Laptop 7 and others).
        blocking = {ref: [o for o in outputs_reached_by(ref, lines) if o in written and o not in self.not_needed]
                    for ref in self.reader.unavailable if ref not in ACCEPTED_ABSENT}
        blocking = {ref: outs for ref, outs in blocking.items() if outs}
        # A missing input of the dGPU limit only switches the stand-in off; the other limits are still controlled
        # (SB3 without the base sensor nodes: no dGPU parity, but CPU and psys as on Windows).
        if self.dgpu and any(DGPU in outs for outs in blocking.values()):
            missing = sorted(str(r) for r, outs in blocking.items() if DGPU in outs)
            self.dgpu_note = f"dGPU stand-in off: input {', '.join(missing)} missing"
            self.dgpu = None
            blocking = {r: [o for o in outs if o != DGPU] for r, outs in blocking.items()}
            blocking = {r: outs for r, outs in blocking.items() if outs}
        # Absent inputs (spec supervisor 4.1): a source that is not present now (SB3: base detached). Like an unavailable input they
        # block control only where they reach a written limit; unlike it, the thermal actions do not count, because the base part of
        # the hibernate/shutdown criteria falls to its block default (window comparator 1, no request), as on Windows, where the base
        # thermal client is removed with the base [C, raw note b13-basis-sensoren-2026-11-24.md 1, 2]. The dGPU stand-in waits.
        limit_outputs = written - self.actions.channels - {DGPU} - set(self.not_needed)
        detachable = {r for r in self.graph.inputs if inp.is_base_channel(r) and r not in self.reader.unavailable}
        self.absent_reach = {ref: [o for o in outputs_reached_by(ref, lines) if o in limit_outputs] for ref in detachable}
        absent_start = self.reader.absent
        for ref in sorted(absent_start):
            if self.absent_reach.get(ref):
                blocking[ref] = self.absent_reach[ref]
        if self.dgpu and any(DGPU in outputs_reached_by(r, lines) for r in absent_start):
            self.dgpu_wait = {r for r in absent_start if DGPU in outputs_reached_by(r, lines)}
            self.dgpu_pending, self.dgpu = self.dgpu, None
            self.dgpu_note = (f"dGPU stand-in waits for input {', '.join(map(str, sorted(self.dgpu_wait)))} "
                              "(absent: base detached?); it starts when the input is back")
        # Every output must have a Linux path before the blob may control (spec supervisor 2.6) [D].
        if not self.dgpu and not self.dgpu_pending and DGPU not in self.not_needed:
            written.discard(DGPU)
        self.unwritten = sorted(set(self.graph.outputs) - written)
        reasons = []
        if blocking:
            reasons.append("; ".join(f"input {r} missing, reaches {', '.join(map(str, o))}" for r, o in sorted(blocking.items())))
        self.cdev_wait = [r for r in self.unwritten if self.fan.needs_cdev(r) or self.prochot.needs_cdev(r)]
        no_path = [r for r in self.unwritten if r not in self.cdev_wait]

        def names(refs):
            return ", ".join(OUTPUT_NAMES.get(r.channel, str(r)) if r.guid == LIMITS_GUID else str(r) for r in refs)
        if self.unwritten and not args.allow_partial_outputs:
            if self.cdev_wait:
                reasons.append("outputs need root and surface_aggregator_cdev: " + names(self.cdev_wait))
            if no_path:
                reasons.append("outputs without a Linux path: " + names(no_path))
        # Profile option pl4_requires_ec (Pro 10: PL4 also limits the iGPU): without valid EC inputs on the PL4 path in time,
        # no control at all. The hold below keeps PL4 out of every write meanwhile; this keeps the rest from running half-blind.
        pl4_refs = self.ec_guard.get(ChannelRef(LIMITS_GUID, 53))
        if self.mode == "control" and p and p.pl4_requires_ec and pl4_refs:
            missing = self._wait_for_ec(pl4_refs, p.pl4_ec_wait_s)
            if missing:
                reasons.append(f"PL4 needs valid EC inputs ({', '.join(str(r) for r in missing)}) within {p.pl4_ec_wait_s:g} s "
                               "after start and they are still invalid (profile option pl4_requires_ec; needs root and "
                               "surface_aggregator_cdev, or the kernel's dptf attributes)")
        # What blocks control on this machine, whatever the mode (the report shows it, spec tools 3).
        self.control_reasons = list(reasons)
        self.blocking_inputs = dict(blocking)
        if reasons and self.mode == "control":
            self.mode_reason = "; ".join(reasons)
            self.mode = self.state = "dry-run"
            self.outputs.dry_run = True
            self.throttle.dry_run = True
            self.fan.dry_run = True
            self.prochot.dry_run = True
            for g in (self.dgpu, self.dgpu_pending):
                if g:
                    g.dry_run = True
        # Without the clock helper only the stand-in is off (spec dgpu-standin-service 6, decision O3): it stays the output's
        # path, says why it does not act, and the other limits are controlled.
        for g in (self.dgpu, self.dgpu_pending):
            if g and self.mode == "control" and not g.dry_run:
                os.makedirs(args.run_dir, exist_ok=True)
                g.check_helper()
                for prio, text in g.drain_events():
                    self.log(prio, text)
        self.snapshot = None
        if self.mode == "control":
            keys = [k for k in self.outputs.snapshot_keys() + self.throttle.snapshot_keys()
                    if k.startswith("msr:") or os.path.exists(k)]
            info = {}
            if self.pl_path.kind == "mmio":                # spec kernel-mmio-daemon 5.1: the raw register, for the report and DS-5
                unit = rapl_copies.msr.power_unit_w(root)
                copy, _why = rapl_copies.read_mmio(root, unit) if unit else (None, None)
                if copy is not None:
                    info["mmio-raw@0x59a0"] = f"{copy.raw:#018x}"
            self.snapshot, inherited = supervisor.Snapshot.take(args.run_dir, keys, info)
            self.snapshot.transport = self.fan.transport
            self.throttle.set_baseline(self.snapshot.values)
            self.outputs.set_enable_owner(self.snapshot.values)
            if inherited:
                self.log("warning", "kept the firmware snapshot of a predecessor that did not stop cleanly")

        self.guard = supervisor.Guard(self.skin_refs, self.cpu_ref)
        self.foreign = supervisor.ForeignWatch()
        self.unit_start_ms = supervisor.unit_start_ms if args.root == "/" else supervisor.no_unit_start   # plan L8
        self.series = monitor.Series(args.state_dir, self._series_columns())
        self.ctl_states = {c.line.id: c.state for c in self.graph.controllers}
        self.last_slider = None
        self.recorded_last: dict = {}           # telemetry-only outputs: the last value logged
        self.results = {}
        self.values = {}
        self.before_pause = None
        self.restore_failed = False           # the last restore for a pause or a yield reported errors
        self.writers_next_ms = 0
        self.rapl_next_ms = 0
        self.rapl = None                      # last read of the PL1/PL2 copies (status), spec outputs 3.3
        self.mmio_capped: dict[str, float] = {}
        self.msr_capped: dict[str, float] = {}     # on the mmio path: the MSR copy below the computed value (spec 9)
        self.residual_logged = False               # DS-5, spec kernel-mmio-daemon 5.2
        self.msr_copy_checked = False         # spec kernel-mmio-daemon 3: MSR copy back at its snapshot value before the first write
        self.mmio_unreadable_logged = False   # the reason is logged once per run (spec kernel-mmio-daemon 8.3 E)

        # Product, SKU and profile file, so that the log says which profile runs (a SKU profile and a name profile can share the
        # product name, plan C4/C5).
        prof = f"profile {p.file} ({'tested' if p.tested else 'untested'})" if p else "no profile"
        self.log("notice", f"device {self.device.product!r}, SKU {self.device.sku!r}, {prof}, blob form {self.loaded.form}, "
                           f"{len(self.loaded.parsed.algorithms)} lines, variant {variant}, mode {self.mode}")
        for note in (p.notes if p else ()):
            self.log("info", note)
        for ref in self.reader.unavailable:
            self.log("warning", f"input {ref} unavailable on this system; it stays invalid")
        for ref in sorted(self.reader.absent):
            self.log("notice", f"input {ref} absent: its source device is not present (base detached?); it is looked for again "
                               "every 5 s, controllers on it stay OFF meanwhile (spec supervisor 4.1)")
        self.log("notice", self.pl_path.describe())
        if self.mode_reason:
            self.log("warning", f"dry-run only: {self.mode_reason}")
        if self.dgpu_note:
            self.log("warning", self.dgpu_note)
        # The EC power data come through the SSAM debug device for now (NFR-11). Without it they stay invalid and the
        # blob falls back (SB3: psys 23/34.5 W), so say clearly what is missing.
        available = getattr(self.platform.transport, "available", None)
        if (self.platform.needs_cdev and available and not available()
                and any(r.guid == inp.POWER for r in self.graph.inputs)):
            self.log("warning", f"{self.platform.transport.path} missing and no kernel DPTF attributes: load the module "
                                "surface_aggregator_cdev; until then the EC power data are invalid")
        ec_inputs_wait = len(self.platform.cdev_channels() & set(self.graph.inputs)) + \
            len(set(self.graph.inputs) & {inp.ChannelRef(inp.POWER, ch) for ch, _ in self.battery_ec.queries})
        if not self.fan.transport.can_write():
            hint = inp.cdev_hint(len(self.cdev_wait), ec_inputs_wait)
            if hint:
                self.log("notice", hint)
        self.writers = supervisor.limit_writers(root)
        self._warn_writers()
        for note in self.outputs.notes + self.throttle.notes + self.fan.notes + self.prochot.notes:
            self.log("info", note)
        for r, why in self.not_needed.items():
            self.log("info", f"output {r}: not needed on Linux: {why}")

    # --- helpers ---
    def _wait_for_ec(self, refs, wait_s: float) -> list:
        """Poll the EC power data until every channel of `refs` is valid or `wait_s` has passed; the channels still invalid.
        Each poll asks the EC again (a closed request gate is reopened), at most every 2 s."""
        t0 = _clock()
        while True:
            self.platform.request_refresh()
            values = self.platform.read(int(_clock() * 1000))
            missing = [r for r in refs if values.get(r) is None]
            if not missing or _clock() - t0 >= wait_s:
                return missing
            _sleep(min(2.0, max(0.0, wait_s - (_clock() - t0))))

    def _warn_writers(self) -> None:
        if self.writers:
            self.log("warning", supervisor.describe_writers(self.writers)
                     + (" (this run writes nothing)" if self.mode != "control" else ""))

    def _check_mmio(self, now_ms: int) -> None:
        """Every 60 s: read the copies of PL1/PL2 (spec outputs 3.3, DV-8; kernel-mmio-daemon 8.3, 9). The MMIO copy comes from the
        register where it is readable, else from an MMIO zone. On the msr path, say when the MMIO copy is enabled and below the
        value computed here; on the mmio path the same for the MSR copy (the lower enabled copy is in force). Reads only."""
        if now_ms < self.rapl_next_ms:
            return
        self.rapl_next_ms = now_ms + 60000
        if self.mmio_later_watch:
            zone, _source, why = plpath.writable_zone(self.args.root)
            if zone:                                      # spec 2.5: noticed, not switched at run time
                self.mmio_later_watch = False
                self.log("notice", f"a writable MMIO zone appeared after the start ({why}): restart the daemon to use it")
        zone = self.pl_path.zone or plpath.find_mmio_zone(self.args.root)
        self.rapl = rapl_copies.read_all(self.args.root, zone)
        why = self.rapl.get("mmio_unreadable") if self.rapl else None
        if why and not self.mmio_unreadable_logged:
            self.mmio_unreadable_logged = True
            self.log("notice", f"the MMIO copy of PL1/PL2 is not readable ({why}): no warning about a lower MMIO copy in this run; "
                               "surface-power-report run as root shows the copy")
        written = {}
        for ref, res in self.results.items():
            t = self.outputs.targets.get(ref)
            if t is not None and t.name in ("pl1", "pl2") and res.value_uw is not None:
                written[t.name] = res.value_uw
        if self.pl_path.kind == "mmio":
            if self.rapl is not None and self.rapl.get("msr") is None:
                msr_zone = outputs_mod.find_zone(self.args.root, "package-0")
                self.rapl["msr"] = rapl_copies.read_zone(msr_zone) if msr_zone else None
            self.msr_capped = self._report_caps("msr", "MSR", self.msr_capped, written,
                                                "the lower enabled copy is in force (DV-8); the daemon writes the MMIO copy")
        else:
            self.mmio_capped = self._report_caps("mmio", "MMIO", self.mmio_capped, written,
                                                 "it limits on top of the MSR value written here (Windows writes the MMIO copy)")

    def _report_caps(self, which: str, label: str, before: dict, written: dict, why: str) -> dict:
        caps = rapl_copies.mmio_caps(self.rapl, written, which)
        now = {n: mm for n, mm, _ours in caps}
        if now != before:
            for n, mm, ours in caps:
                if before.get(n) != mm:
                    self.log("warning", f"the {label} copy of {n.upper()} is {mm:g} W (enabled), below the computed {ours:g} W: {why}")
            for n in before.keys() - now.keys():
                self.log("info", f"the {label} copy of {n.upper()} no longer limits below the computed value")
        return now

    def _residual_clamp(self) -> None:
        """DS-5 (spec kernel-mmio-daemon 5.2, accepted 24.11.2026): enabled=0 also clears a PL1 clamp the firmware had set; the zone
        cannot set it again. Logged once where the register is readable."""
        raw = self.snapshot.info.get("mmio-raw@0x59a0") if self.snapshot else None
        if raw is None or self.residual_logged:
            return
        unit = rapl_copies.msr.power_unit_w(self.args.root)
        copy, _why = rapl_copies.read_mmio(self.args.root, unit) if unit else (None, None)
        if copy is None:
            return
        was = rapl_copies.Copy(int(raw, 16), unit)
        if was.pl1[2] and not copy.pl1[2] and not copy.pl1[1]:
            self.residual_logged = True
            self.log("notice", "MMIO copy after the restore: PL1 enable 0, PL1 clamp 0 instead of 1 (enabled=0 also clears the "
                               "firmware's clamp; same effect on the SB3, back after unloading the module or a cold boot; DS-5)")

    def _msr_copy_back(self) -> None:
        """Spec kernel-mmio-daemon 3: before the first MMIO write, the MSR copy's PL1, PL2 and window go back to the snapshot (a
        previous run on the msr path may have crashed without restore); afterwards they are never written on this path."""
        self.msr_copy_checked = True
        try:
            done = self.outputs.restore_msr_copy(self.snapshot.values)
        except OSError as e:
            self.log("error", f"MSR copy could not be set back to the snapshot ({e.strerror or e}); the lower copy is in force")
            return
        if done:
            self.log("notice", "MSR copy set back to its snapshot value before the first MMIO write: " + ", ".join(done))

    def _path_failed(self, e: PathFailure) -> None:
        """Spec kernel-mmio-daemon 4.1, 2.6: log, mark the path unusable for this boot where it failed on a present zone; the
        caller restores the snapshot (stop) and exits with an error; systemd restarts the daemon, which chooses again."""
        tail = "the restart chooses msr for the rest of this boot" if e.marker else "the restart chooses the path again"
        self.log("error", f"MMIO path failed: {e}; restoring the snapshot and exiting ({tail})")
        if e.marker:
            try:
                os.makedirs(self.args.run_dir, exist_ok=True)
                with open(os.path.join(self.args.run_dir, plpath.MARKER), "w") as f:
                    f.write(f"{e}\n")
            except OSError as err:
                self.log("error", f"cannot create the marker {plpath.MARKER}: {err.strerror or err}")

    def _fan_touch(self, key: str, frame) -> None:
        """Before the first send of a fan channel: put its neutral frame into the snapshot (restore without read-back)."""
        if self.snapshot is None:
            raise OSError("no snapshot")
        self.snapshot.record_fan(key, frame)

    def _series_columns(self) -> list[str]:
        cols = ["t_ms", "kind", "state"] + [str(r) for r in sorted(self.graph.inputs)]
        for c in self.graph.controllers:
            cols += [f"ctl{c.line.id}.state", f"ctl{c.line.id}.set", f"ctl{c.line.id}.u"]
        cols += [str(r) for r in sorted(self.graph.outputs)]
        if self.dgpu or self.dgpu_pending:             # whether the dGPU limit acts (spec dgpu-standin-service 7)
            cols += ["dgpu.gate", "dgpu.cap_mhz", "dgpu.power_w"]
        return cols

    def _core_invalid(self) -> bool:
        """True if a core input this system provides is invalid (spec supervisor 4, "core inputs lost").

        Inputs that are unavailable from the start (SB3: base sensors 605/609) are logged once at start and do not count:
        their controllers stay OFF, as on Windows when a sensor is missing. Power inputs from the EC do not count either.
        Internal nodes (e.g. a smoothed battery current on the Pro 10) are not device inputs: the reader never has them,
        and their validity follows the device inputs that are checked here.
        """
        refs = [c.line.inputs[0] for c in self.graph.controllers] + self.process_temps
        slider = ChannelRef(inp.SYSTEM, 1)
        if slider in self.graph.inputs:
            refs.append(slider)
        # Spec supervisor 4.1: an absent input (source device gone) does not count, unless it reaches a written limit; then it counts
        # as lost even if no controller reads it.
        now_absent = self.reader.absent
        counting = {r for r in now_absent if self.absent_reach.get(r)}
        refs += sorted(counting)
        absent = set(self.reader.unavailable) | (now_absent - counting)
        held = self.reader.held                       # a held value (spec inputs 7.1) is a lost input to this rule
        return any(self.values.get(r) is None or r in held for r in refs
                   if r.guid not in (inp.POWER, INTERNAL_NODE) and r not in absent)

    def _by_known_writer(self, c, now_ms: int) -> bool:
        """PL4 set to 0 shortly after `surface-rapl.service` started: that unit's write (plan L8, spec supervisor 5)."""
        if c.ref != ChannelRef(LIMITS_GUID, 53) or c.found_uw != 0:
            return False
        started = self.unit_start_ms(supervisor.KNOWN_PL4_UNIT)
        return started is not None and 0 <= now_ms - started <= supervisor.KNOWN_WRITER_MS

    def _enter(self, state: str, reason: str) -> None:
        if state == self.state:
            return
        prio = "warning" if state in ("emergency", "yielded") else "notice"
        self.log(prio, f"state {self.state} -> {state}: {reason}")
        errors = []
        if state == "emergency" and self.state == "control" and self.snapshot:
            # Not the firmware values: they can be above what is in force now. Limits are only lowered from here (4.2).
            self.emergency_writes = True
            self.outputs.begin_emergency()
            self.throttle.begin_emergency()
            self.dgpu_ceiling_w = self.dgpu.target if self.dgpu else None
            errors = self.snapshot.restore_fans()
            self.fan.forget()
            self.prochot.forget()
            self.log("notice", "emergency: limits are only lowered, never raised, until control is back; the fans are the EC's")
        elif (state in ("yielded", "paused") and self.snapshot
              and (self.state == "control" or (self.state == "emergency" and self.emergency_writes))):
            errors = self.snapshot.restore()
            self.restore_failed = bool(errors)
            self.outputs.forget()
            self.throttle.forget()
            self.fan.forget()
            self.prochot.forget()
            self._residual_clamp()
        if state in ("control", "dry-run", "yielded"):
            self.emergency_writes = False
        for e in errors:
            self.log("error", f"restore failed: {e}")
        self.state = state

    def _log_changes(self) -> None:
        s = self.values.get(ChannelRef(inp.SYSTEM, 1))
        if s != self.last_slider:
            self.log("info", f"slider {self.last_slider} -> {s} ({self.slider.profile}, {'AC' if self.slider.ac else 'battery'})")
            self.last_slider = s
        for c in self.graph.controllers:
            old = self.ctl_states.get(c.line.id)
            if old != c.state:
                x = c.inputs[0]
                xs = f"{_celsius(x.value)} °C" if c.line.inputs[0].guid == inp.TEMP else f"{x.value:g}"
                self.log("info", f"controller {c.line.id}: {STATE_NAMES.get(old, old)} -> {STATE_NAMES.get(c.state)} "
                                 f"(x {xs}, U {c.u / 1000:.2f} W)")
                self.ctl_states[c.line.id] = c.state

    def _log_recorded(self, rounded) -> None:
        """Outputs that Windows only records (spec outputs 10): one journal line per change. Local only, nothing is sent."""
        for ref, (what, _, _) in notneeded.TELEMETRY_ONLY.items():
            if ref not in self.not_needed or ref not in rounded:
                continue
            old, new = self.recorded_last.get(ref, 0), rounded[ref]
            if new != old:
                self.log("info", f"output {ref} ({what}): {old} -> {new}")
                self.recorded_last[ref] = new

    # --- one cycle (spec supervisor 9) ---
    def cycle(self, now_ms: int) -> None:
        if self.state == "paused":
            _sd_notify("WATCHDOG=1")               # freezing tasks can take 20 s; the watchdog must not fire meanwhile
            return
        if now_ms >= self.writers_next_ms:
            self.writers_next_ms = now_ms + 60000
            now_writers = supervisor.limit_writers(self.args.root)
            if now_writers != self.writers:
                self.writers = now_writers
                self._warn_writers()
        self.values = self.reader.read(now_ms)
        for prio, text in self.reader.drain_events():
            self.log(prio, text)
        if self.dgpu_pending and not (self.dgpu_wait & self.reader.absent):
            self.dgpu, self.dgpu_pending = self.dgpu_pending, None
            self.log("notice", f"dGPU stand-in on: input {', '.join(map(str, sorted(self.dgpu_wait)))} is back")
        runs = self.sched.step(now_ms, self.values)
        rounded = self.engine.rounded_outputs()

        reason = self.guard.check(now_ms, self.values, self._core_invalid(), self.reader.held)
        # Before anything is written: a failing or hanging output must not keep a hibernate or shutdown from being started.
        self._thermal_actions(now_ms, rounded)
        if reason and self.state != "yielded":          # yielded: hands off until restart, also when it gets hot
            self._enter("emergency", reason)
        elif self.state == "emergency" and not self.guard.emergency:
            self._enter(self.mode, "emergency condition cleared")

        mmio = self.pl_path.kind == "mmio"
        if self.state == "control":
            if mmio:
                try:
                    self.outputs.check_zone()
                except PathFailure as e:
                    self._path_failed(e)
                    raise
            changed = self.outputs.foreign_changes()
            msr_changed = self.outputs.msr_copy_changes(self.snapshot.values) if mmio and self.msr_copy_checked else []
            changed += msr_changed
            known = [c for c in changed if self._by_known_writer(c, now_ms)]
            if known:
                self.log("warning", f"limit changed by {supervisor.KNOWN_PL4_UNIT} (package surface-control): "
                                    + ", ".join(map(_foreign_text, known)) + "; written again, not counted as a foreign change "
                                    "(plan L8)")
            changed = [c for c in changed if c not in known]
            if changed:
                self.log("warning", "limit changed by another process: " + ", ".join(map(_foreign_text, changed)))
                if self.foreign.record(now_ms):
                    self._enter("yielded", "three foreign changes within 60 s")
                elif msr_changed:
                    # Spec kernel-mmio-daemon 10: through the lower-copy rule a lower MSR copy lowers the limit in force; overwritten
                    # with the snapshot value like an owned target.
                    try:
                        self.outputs.restore_msr_copy(self.snapshot.values)
                    except OSError as e:
                        self.log("error", f"MSR copy could not be set back ({e.strerror or e})")
        if self.state == "control":
            for f in self.throttle.foreign_changes():
                self.log("warning", f"throttle target changed by another process: {f.target} ({f.expected} -> {f.found}); "
                                    "thermald, power-profiles-daemon or a user tool also writes it")
                if self.foreign.record(now_ms):
                    self._enter("yielded", "three foreign changes within 60 s")
        hold = frozenset(out for out, refs in self.ec_guard.items() if any(self.values.get(r) is None for r in refs))
        lowering = self.state == "emergency" and self.emergency_writes
        stage = self.outputs if self.state == "control" or lowering else self.preview
        try:
            if self.state == "control" and self.pl_path.kind == "mmio" and not self.msr_copy_checked:
                self._msr_copy_back()
            self.results = stage.lower(rounded, hold, self.snapshot.values) if lowering else stage.apply(rounded, hold)
        except PathFailure as e:
            self._path_failed(e)
            raise
        for prio, text in stage.drain_events():
            self.log(prio, text)
        self._check_mmio(now_ms)
        if lowering:
            self.results.update(self.throttle.lower(rounded))
        else:
            self.results.update((self.throttle if self.state == "control" else self.throttle_preview).apply(rounded, hold))
        fan = self.fan if self.state == "control" else self.fan_preview
        self.results.update(fan.apply(rounded, now_ms))
        for prio, text in fan.drain_events():
            self.log(prio, text)
        prochot = self.prochot if self.state == "control" else self.prochot_preview
        self.results.update(prochot.apply(rounded, now_ms))
        for prio, text in prochot.drain_events():
            self.log(prio, text)
        if self.dgpu:
            target = rounded[DGPU] / 1000 if DGPU in rounded else None
            if self.state in ("control", "dry-run"):
                self.dgpu.step(now_ms, target)
            elif lowering:                          # the target only goes down; releasing the cap would raise the limit
                known = [w for w in (self.dgpu_ceiling_w, target) if w is not None]
                self.dgpu_ceiling_w = min(known) if known else None
                self.dgpu.step(now_ms, self.dgpu_ceiling_w)
            else:
                self.dgpu.release()                 # yielded (and an emergency of a dry-run): firmware state = no cap
            self._log_dgpu()

        self._log_changes()
        self._log_recorded(rounded)
        for r in runs:
            self._series_row(r)
        self._write_status()
        _sd_notify("WATCHDOG=1")

    def _thermal_actions(self, now_ms: int, rounded: dict) -> None:
        requests, why = rounded, {}
        if self.guard.backstop and round(rounded.get(HOT, 0)) != 2:
            requests = {**rounded, HOT: 2}
            why[HOT] = f"daemon backstop (skin >= {supervisor.BACKSTOP_C} °C for {supervisor.BACKSTOP_MS // 1000} s)"
        for prio, text in self.actions.step(now_ms, requests, armed=(self.mode == "control"), why=why):
            self.log(prio, text)

    def slept(self) -> None:
        """The system has really been asleep (the clock that counts sleep has run ahead)."""
        self.actions.slept()
        self.guard.slept()
        self.platform.close()
        self.posture.close()

    def _series_row(self, run) -> None:
        row = [run.t_ms, run.kind, self.state]
        row += ["" if self.values.get(r) is None else self.values[r] for r in sorted(self.graph.inputs)]
        for c in self.graph.controllers:
            row += [STATE_NAMES.get(c.state), c.cur, round(c.u, 3)]
        rounded = self.engine.rounded_outputs()
        row += [rounded.get(r, "") for r in sorted(self.graph.outputs)]
        if "dgpu.gate" in self.series.columns:
            st = self.dgpu.status() if self.dgpu else None
            # Power only from a live sample: the pause and the sleep have no reading.
            live = st is not None and st["gate"] == "sampling"
            row += ["" if st is None else st["gate"], "" if st is None or st["cap_mhz"] is None else st["cap_mhz"],
                    st["power_w"] if live and st["power_w"] is not None else ""]
        self.series.write(row)

    def _write_status(self) -> None:
        lowering = self.state == "emergency" and self.emergency_writes

        def target(ref):
            if ref in self.not_needed:
                return "not needed on Linux: " + self.not_needed[ref]
            if ref in self.actions.channels:
                return "thermal action" if self.mode == "control" else "thermal action (not armed)"
            if ref == DGPU and self.dgpu:
                if not self.dgpu.enabled:
                    return f"clock-cap stand-in, off: {self.dgpu.error}"
                if self.dgpu_observe:
                    return "clock-cap stand-in (observe only)"
                if lowering:
                    return "clock-cap stand-in (emergency: only lowered)"
                return "clock-cap stand-in" if self.state == "control" else "clock-cap stand-in (dry-run)"
            if ref.guid == THROTTLE:
                what = self.throttle.describe(ref)
                if what == "no Linux path":
                    return what
                if self.state == "control":
                    return what
                if lowering:
                    return f"{what} (emergency: only lowered)"
                return "firmware" if self.state in ("emergency", "yielded", "paused") else f"{what} (dry-run)"
            if self.prochot.handles(ref):
                what = self.prochot.describe(ref)
                if not self.prochot.sends(ref):
                    return what
                if self.state == "control":
                    return what
                return "firmware" if self.state in ("emergency", "yielded", "paused") else f"would send {what}"
            if fan_handles(ref):
                what = self.fan.describe(ref)
                if not self.fan.sends(ref):
                    return what                                  # kernel path, disabled or no path: the same in every state
                if self.state == "control":
                    return what
                return "firmware" if self.state in ("emergency", "yielded", "paused") else f"would send {what}"
            res = self.results.get(ref)
            if res is not None and res.kind == "held":
                t = self.outputs.targets.get(ref)
                return ("held at firmware value" if t is None or t.last_uw is None else "held at last written value") \
                    + " (EC inputs invalid)"
            if self.state == "control":
                return self.outputs.kind(ref)
            if lowering and ref in self.outputs.targets:
                return "emergency: only lowered"
            if self.state in ("emergency", "yielded", "paused") and ref in self.outputs.targets:
                return "firmware"
            return self.preview.kind(ref)

        p = self.profile
        status = {
            "schema": 1,
            "time": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
            "device": {"product": self.device.product, "sku": self.device.sku, "tested": bool(p and p.tested)},
            "blob": {"source": self.loaded.source, "form": self.loaded.form, "lines": len(self.loaded.parsed.algorithms),
                     "variant": self.graph.variant},
            "state": self.state,
            "pl_path": self.pl_path.kind,
            "pl_path_reason": self.pl_path.reason,
            "slider": {"state": self.values.get(ChannelRef(inp.SYSTEM, 1)), "profile": self.slider.profile,
                       "ac": self.slider.ac},
            "controllers": [{"line": c.line.id, "input": str(c.line.inputs[0]), "state": STATE_NAMES.get(c.state),
                             "set": c.cur, "x": c.inputs[0].value if c.inputs[0].valid else None,
                             "setpoint": c.sets[c.cur].w, "u_w": round(c.u / 1000, 3)} for c in self.graph.controllers],
            "outputs": [self._output_status(ref, v, target(ref)) for ref, v in sorted(self.engine.rounded_outputs().items())],
            "inputs": [{"channel": str(r), "value": v, "valid": v is not None} for r, v in sorted(self.values.items())],
            "events": list(self.journal.events),
        }
        if self.writers:
            status["competing_writers"] = self.writers
        if self.reader.absent:
            status["inputs_absent"] = sorted(str(r) for r in self.reader.absent)
        if self.reader.held:
            status["inputs_held"] = sorted(str(r) for r in self.reader.held)
        status["input_paths"] = {"dptf_open_fds": sum(len(g.fds) for g in self.platform.dptf_attributes.values()),
                                 "lid_evdev_open": self.posture.lid_fd is not None}
        if self.rapl:
            status["rapl_copies"] = {k: (v.describe() if isinstance(v, (rapl_copies.Copy, rapl_copies.ZoneCopy)) else v) for k, v in self.rapl.items()
                                     if k != "unit_w"}
            if self.mmio_capped:
                status["rapl_copies"]["mmio_below_computed"] = {n.upper(): w for n, w in self.mmio_capped.items()}
            if self.msr_capped:
                status["rapl_copies"]["msr_below_computed"] = {n.upper(): w for n, w in self.msr_capped.items()}
        if self.dgpu:
            status["dgpu"] = self.dgpu.status()
        status["thermal_actions"] = self.actions.status()
        if self.throttle.targets:
            status["throttle"] = (self.throttle if self.state == "control" else self.throttle_preview).status()
        if self.fan.chans:
            status["fan"] = (self.fan if self.state == "control" else self.fan_preview).status()
        if self.prochot.refs:
            status["battery_mode"] = (self.prochot if self.state == "control" else self.prochot_preview).status()
        if self.unwritten:
            status["outputs_without_linux_path"] = [str(r) for r in self.unwritten]
        monitor.write_status(self.args.run_dir, status)

    def _output_status(self, ref: ChannelRef, value: int, target: str) -> dict:
        """Power limits in W; other outputs (thermal policy, ...) as raw blob values."""
        entry = {"channel": str(ref), "name": OUTPUT_NAMES.get(ref.channel, str(ref)) if ref.guid == LIMITS_GUID else str(ref),
                 "target": target}
        if ref.guid == LIMITS_GUID:
            t = self.outputs.targets.get(ref)
            res = self.results.get(ref)
            hw_w = t.last_uw / 1e6 if t and t.last_uw else None
            if res is not None and res.kind == "held":
                # Nothing is written: the limit stays at the firmware value. value_w is that value, computed_w the engine's.
                cur = t.read_uw() if t else None
                entry.update(value_w=round(cur / 1e6, 3) if cur else None, hw_w=hw_w, computed_w=round(value / 1000, 3))
            else:
                # What is (control) or would be (dry-run) written: the value after clamping to the range and the hardware limits.
                uw = getattr(res, "value_uw", None)
                w = uw / 1e6 if uw is not None else value / 1000
                entry.update(value_w=round(w, 3), hw_w=hw_w)
                if res is not None and res.kind == "emergency":
                    entry.update(computed_w=round(value / 1000, 3))
        else:
            entry["value"] = value
        return entry

    # --- sleep, stop ---
    def _log_dgpu(self) -> None:
        for prio, text in self.dgpu.drain_events():
            self.log(prio, text)

    def _release_dgpu(self) -> None:
        """Release the clock cap and log what went wrong (a cap may stay set)."""
        if self.dgpu:
            self.dgpu.release()
            self._log_dgpu()

    def before_sleep(self, signalled: float | None = None) -> None:
        # The GPU is left alone: this runs after nvidia-suspend.service, where an NVML call hangs until the resume and would
        # hold up the restore of every other output (spec dgpu-standin-service 6) [M, SB3].
        if self.state != "paused":                   # a second signal must not make "paused" the state to return to
            self.before_pause = self.state
            self.restore_failed = False              # set again below if this pause has something to restore and fails
        self._enter("paused", "system goes to sleep")
        self.platform.close()
        self.posture.close()
        # Only when the restore worked: then the firmware values are in force and a hang in the pause does no harm. After a
        # failed restore the watchdog stays on, so that a kill lets surface-power-reset try again. Sent after the restore, so
        # that a hanging restore is still caught, and before the status, which lets the sleep go on (spec supervisor 8).
        if self.restore_failed:
            self.log("warning", "the restore before sleep failed: the watchdog stays on")
        else:
            _watchdog(False)
        # The sleep hook waits for this: the status says "paused" only after the restore (spec supervisor 7).
        self._write_status()
        if signalled is not None:
            self.log("notice", f"paused: firmware values restored, {(time.monotonic() - signalled) * 1000:.0f} ms "
                               "after the sleep signal")

    def after_resume(self, now_ms: int) -> None:
        _watchdog(True)                              # first: the first cycle after the sleep is watched again
        if self.state != "paused":
            self.before_pause = self.state
        self.log("notice", "resume: engine reset")
        self.sched.reset(now_ms)
        self.reader.reset_hold()                    # no sensor value from before the sleep is held
        self.gpu_gate.reset()
        if self.dgpu:
            self.dgpu.after_sleep()
        self.platform.request_refresh()
        self.posture.close()
        self.battery_ec.request_refresh()
        self.state = self.before_pause or self.mode
        self.fan.forget()                           # everything is sent again on the first cycle after resume
        self.fan_preview.forget()
        self.prochot.forget()                       # a battery mode of 1 is sent again after resume
        self.prochot_preview.forget()
        if self.state == "control" or (self.state == "emergency" and self.emergency_writes):
            self.outputs.forget()                    # the ceilings of a running emergency stay
            self.throttle.forget()

    def stop(self) -> None:
        self.platform.close()
        self.posture.close()
        self._release_dgpu()
        if self.snapshot:
            if self.snapshot.fan_unrestorable:
                self.log("warning", "fan or charging thresholds were sent that have no neutral value: "
                                    + ", ".join(sorted(self.snapshot.fan_unrestorable)) + "; only a reboot undoes them")
            errors = self.snapshot.restore()
            for e in errors:
                self.log("error", f"restore failed: {e}")
            self._residual_clamp()
            if not errors:
                self.snapshot.remove()
        self.series.close()
        self.log("notice", "stopped; firmware values restored" if self.snapshot else "stopped")


class Wakeup:
    """The wait between two cycles, ended at once by a signal. time.sleep() goes on after a signal handler, so the sleep
    signal waited for the next tick while the sleep hook let the system suspend (plan B16)."""

    def __init__(self):
        self.read_fd, self.write_fd = os.pipe()
        os.set_blocking(self.read_fd, False)
        os.set_blocking(self.write_fd, False)
        self.previous = None

    def install(self) -> None:
        self.previous = signal.set_wakeup_fd(self.write_fd, warn_on_full_buffer=False)

    def wait(self, seconds: float) -> None:
        if select.select([self.read_fd], [], [], max(0.0, seconds))[0]:
            try:
                while os.read(self.read_fd, 512):
                    pass
            except BlockingIOError:
                pass

    def close(self) -> None:
        if self.previous is not None:
            signal.set_wakeup_fd(self.previous)
            self.previous = None
        os.close(self.read_fd)
        os.close(self.write_fd)


def run(argv=None) -> int:
    faulthandler.enable()          # a hang killed by the watchdog (SIGABRT) leaves the Python stacks in the journal
    args = parse_args(argv)
    journal = monitor.Journal()
    try:
        d = Daemon(args, journal)
    except Idle as e:
        journal.log("notice", f"idle: {e}")
        return 0
    stop = {"flag": False}
    pending = {"sleep": None, "resume": False}
    signal.signal(signal.SIGTERM, lambda *_: stop.update(flag=True))
    signal.signal(signal.SIGINT, lambda *_: stop.update(flag=True))
    signal.signal(signal.SIGUSR2, lambda *_: pending.update(sleep=time.monotonic()))
    signal.signal(signal.SIGUSR1, lambda *_: pending.update(resume=True))
    wake = Wakeup()
    wake.install()
    _sd_notify("READY=1")
    offset = time.clock_gettime(time.CLOCK_BOOTTIME) - time.monotonic()
    try:
        while not stop["flag"]:
            now = int(time.monotonic() * 1000)
            new_offset = time.clock_gettime(time.CLOCK_BOOTTIME) - time.monotonic()
            if pending["sleep"] is not None:
                signalled, pending["sleep"] = pending["sleep"], None
                d.before_sleep(signalled)
            if new_offset - offset > 1:                   # the clocks differ only by time asleep
                d.slept()
            if pending["resume"] or new_offset - offset > 5:
                pending["resume"] = False
                d.after_resume(now)
            offset = new_offset
            d.cycle(now)
            if pending["sleep"] is None:                  # a signal during the cycle is handled at once
                wake.wait(1 - (time.monotonic() % 1))
    except PathFailure:     # logged by the daemon; restore and exit with an error, systemd restarts (spec kernel-mmio-daemon 4.1)
        d.stop()
        return 1
    except Exception as e:  # restore on any unhandled error (FR-S1)
        journal.log("error", f"unhandled error: {e!r}")
        d.stop()
        raise
    _sd_notify("STOPPING=1")
    d.stop()
    return 0


def main() -> None:
    sys.exit(run())


if __name__ == "__main__":
    main()
