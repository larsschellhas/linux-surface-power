#!/usr/bin/env python3
"""Read-only observation of the power source on the Surface Book 3 with a Surface Dock 2 (plan G8, specs/inputs.md 8.2).

Writes nothing to the machine: no sudo, no sysfs write, no signal to the daemon. It samples once a second what the kernel and the
running daemon already show, and guides the maintainer through plugging steps. Every change of a watched value is written to
changes.log with the time since the start of the step, so the order and the delay of the effects can be read afterwards.

What is recorded per sample (samples.csv):
  - ADP1 online and adapter rating; BAT1 (display) and BAT2 (base): status, capacity, the dptf values of the EC (available input
    power, max platform power, max steady state power, rest of platform power), power_now, voltage_now
  - Surface Dock hubs as the daemon counts them (045e: 0900, 0857, 09a9), the dock itself (045e:09ac), external DRM connectors
  - RAPL limits of the MSR zone, the MMIO zone and psys (constraint files)
  - from /run/surface-power/status.json: state, slider, what the daemon wants written (PL1, PL2, PL4, psys, PL3), the dGPU
    stand-in target, cap, power and gate, and the inputs 28B7BD85/2,3,6,7,8,10,103,110 and the skin sensors 2E8B14C2/509, /609

Steps (each: instruction, wait until the state is reached or Enter is pressed, then hold):
  0 baseline    the dock's supply through Surface Connect, as it is now
  1 off         pull Surface Connect from the Book (the dock stays on its mains; its USB devices go away with the cable)
  2 dock        plug Surface Connect from the dock in again
  3 off         as 1
  4 own-psu     plug the Book's own Surface power supply in (dock not connected)
  5 off         as 1
  6 dock        plug Surface Connect from the dock in again

Press Enter with the Book's own keyboard: the dock's keyboard goes away with the cable.

Usage (as the normal user, in a terminal):
    gnome-session-inhibit --inhibit idle:suspend python3 scripts/dock-observe.py [--out DIR]
    python3 scripts/dock-observe.py --once      # one sample to the console, nothing else (check of the readers)
"""
import argparse
import csv
import glob
import json
import os
import select
import statistics
import subprocess
import sys
import threading
import time

PS = "/sys/class/power_supply"
STATUS = "/run/surface-power/status.json"
DOCK_HUBS = {("045e", "0900"), ("045e", "0857"), ("045e", "09a9")}
DOCK2 = ("045e", "09ac")
INPUTS = ["28B7BD85/2", "28B7BD85/3", "28B7BD85/6", "28B7BD85/7", "28B7BD85/8", "28B7BD85/10", "28B7BD85/103", "28B7BD85/110",
          "2E8B14C2/509", "2E8B14C2/609"]
OUTPUTS = {"0B7B5350/51": "PL1", "0B7B5350/52": "PL2", "0B7B5350/53": "PL4", "0B7B5350/54": "psys_PL1",
           "0B7B5350/55": "psys_PL2", "0B7B5350/59": "PL3"}
ZONES = {"msr": "intel-rapl:0", "mmio": "intel-rapl-mmio:0", "psys": "intel-rapl:1"}
BAT_KEYS = ["available_input_power_mw", "max_platform_power_mw", "max_steady_state_power_mw", "rest_of_platform_power_mw"]
# columns whose change is written to changes.log
WATCH_NOT = {"t_iso", "t_mono", "phase", "st_time", "bat1_power_now_uw", "bat1_voltage_uv", "bat2_power_now_uw", "bat2_voltage_uv",
             "dgpu_power_w", "in_28B7BD85_10", "in_28B7BD85_110", "in_2E8B14C2_509", "in_2E8B14C2_609", "dgpu_clock_mhz"}


def rd(path):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return ""


def usb_ids():
    out = []
    for d in glob.glob("/sys/bus/usb/devices/*"):
        out.append((rd(d + "/idVendor"), rd(d + "/idProduct")))
    return out


def rapl_files():
    """{column: path} of the constraint limits, named by the constraint's own name file."""
    cols = {}
    for tag, zone in ZONES.items():
        base = "/sys/class/powercap/" + zone
        for n in glob.glob(base + "/constraint_*_name"):
            idx = n.rsplit("_name", 1)[0].rsplit("_", 1)[1]
            cols[f"rapl_{tag}_{rd(n)}_uw"] = f"{base}/constraint_{idx}_power_limit_uw"
    return dict(sorted(cols.items()))


def status_json():
    try:
        with open(STATUS) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def sample(phase, rapl):
    now = time.time()
    s = {"t_iso": time.strftime("%H:%M:%S", time.localtime(now)) + f".{int(now % 1 * 1000):03d}",
         "t_mono": f"{time.monotonic():.3f}", "phase": phase}
    s["adp_online"] = rd(PS + "/ADP1/online")
    s["adp_rating_mw"] = rd(PS + "/ADP1/dptf/adapter_rating_mw")
    for b, tag in (("BAT1", "bat1"), ("BAT2", "bat2")):
        s[tag + "_status"] = rd(f"{PS}/{b}/status")
        s[tag + "_capacity"] = rd(f"{PS}/{b}/capacity")
        for k in BAT_KEYS:
            s[f"{tag}_{k}"] = rd(f"{PS}/{b}/dptf/{k}")
        s[tag + "_power_now_uw"] = rd(f"{PS}/{b}/power_now")
        s[tag + "_voltage_uv"] = rd(f"{PS}/{b}/voltage_now")
    ids = usb_ids()
    s["usb_dock_hubs"] = sum(i in DOCK_HUBS for i in ids)
    s["usb_dock2"] = sum(i == DOCK2 for i in ids)
    s["usb_microsoft"] = sum(i[0] == "045e" for i in ids)
    s["drm_external"] = sum(1 for p in glob.glob("/sys/class/drm/card*-*/status")
                            if not any(t in p for t in ("-eDP-", "-LVDS-", "-DSI-")) and rd(p) == "connected")
    for col, path in rapl.items():
        s[col] = rd(path)
    st = status_json()
    s["st_time"] = st.get("time", "")
    s["st_state"] = st.get("state", "")
    sl = st.get("slider") or {}
    s["slider_state"], s["slider_profile"], s["slider_ac"] = sl.get("state", ""), sl.get("profile", ""), sl.get("ac", "")
    outs = {o.get("channel"): o for o in st.get("outputs", [])}
    for ch, name in OUTPUTS.items():
        s["out_" + name] = outs.get(ch, {}).get("value_w", "")
    g = st.get("dgpu") or {}
    s["dgpu_target_w"], s["dgpu_cap_mhz"] = g.get("target_w", ""), g.get("cap_mhz", "")
    s["dgpu_power_w"], s["dgpu_clock_mhz"], s["dgpu_gate"] = g.get("power_w", ""), g.get("clock_mhz", ""), g.get("gate", "")
    inp = {i.get("channel"): i for i in st.get("inputs", [])}
    for ch in INPUTS:
        i = inp.get(ch)
        s["in_" + ch.replace("/", "_")] = "" if i is None else (i.get("value") if i.get("valid") else "invalid")
    return s


# ---- steps ---------------------------------------------------------------------------------------------------------------
def on_mains(s): return str(s["adp_online"]) == "1"
def off_mains(s): return str(s["adp_online"]) == "0"


STEPS = [
    ("baseline", "Nichts tun: Das Dock versorgt das Book ueber Surface Connect, wie jetzt.", lambda s: s["usb_dock_hubs"] >= 1 and on_mains(s), 60),
    ("off-1", "Surface Connect vom BOOK abziehen (Dock bleibt am Netz).", off_mains, 45),
    ("dock-1", "Surface Connect vom DOCK wieder am Book einstecken.", lambda s: s["usb_dock_hubs"] >= 1 and on_mains(s), 90),
    ("off-2", "Surface Connect wieder abziehen.", off_mains, 45),
    ("own-psu", "Das EIGENE Surface-Netzteil des Books einstecken (Dock nicht angeschlossen).", lambda s: s["usb_dock_hubs"] == 0 and on_mains(s), 90),
    ("off-3", "Das Netzteil abziehen.", off_mains, 45),
    ("dock-2", "Surface Connect vom DOCK wieder einstecken.", lambda s: s["usb_dock_hubs"] >= 1 and on_mains(s), 90),
]


class Recorder(threading.Thread):
    def __init__(self, outdir):
        super().__init__(daemon=True)
        self.outdir, self.phase, self.last, self.stop = outdir, "start", None, False
        self.rapl = rapl_files()
        self.t0 = time.monotonic()
        self.phase_t0 = self.t0
        self.prev = None
        self.lock = threading.Lock()

    def set_phase(self, name):
        with self.lock:
            self.phase, self.phase_t0 = name, time.monotonic()

    def run(self):
        csvf = open(os.path.join(self.outdir, "samples.csv"), "w", newline="")
        chg = open(os.path.join(self.outdir, "changes.log"), "w")
        w = None
        nxt = time.monotonic()
        while not self.stop:
            with self.lock:
                phase, pt0 = self.phase, self.phase_t0
            s = sample(phase, self.rapl)
            if w is None:
                w = csv.DictWriter(csvf, fieldnames=list(s))
                w.writeheader()
            w.writerow(s)
            csvf.flush()
            if self.prev is not None:
                for k, v in s.items():
                    if k not in WATCH_NOT and k != "t_mono" and self.prev.get(k) != v:
                        chg.write(f"{s['t_iso']}  step {phase:9s} +{time.monotonic() - pt0:6.1f}s  {k}: {self.prev.get(k)!r} -> {v!r}\n")
                chg.flush()
            self.prev = self.last = s
            nxt += 1.0
            time.sleep(max(0.0, nxt - time.monotonic()))
        csvf.close()
        chg.close()


def wait_enter(timeout, cond=None, rec=None):
    """Wait for Enter, for cond(latest sample) or for the timeout; returns the reason."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if select.select([sys.stdin], [], [], 0.25)[0]:
            sys.stdin.readline()
            return "enter"
        if cond and rec.last and cond(rec.last):
            return "state"
    return "timeout"


def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def summary(outdir, events):
    """Per step: median / min / max of the held part of the step for the columns that matter."""
    with open(os.path.join(outdir, "samples.csv")) as f:
        rows = list(csv.DictReader(f))
    cols = ["adp_online", "adp_rating_mw", "bat1_available_input_power_mw", "bat2_available_input_power_mw", "bat1_max_platform_power_mw",
            "bat2_max_platform_power_mw", "in_28B7BD85_7", "in_28B7BD85_8", "in_28B7BD85_103", "usb_dock_hubs", "usb_dock2", "slider_ac",
            "out_PL1", "out_PL2", "out_PL4", "out_psys_PL1", "out_psys_PL2", "out_PL3", "dgpu_target_w", "dgpu_cap_mhz"]
    lines = ["Median (min .. max) over the last 3/4 of each hold (first quarter skipped: the values settle)", ""]
    for name in [e[0] for e in events]:
        part = [r for r in rows if r["phase"] == name + ":hold"]
        part = part[len(part) // 4:]
        lines.append(f"== {name}  ({len(part)} samples)")
        for c in cols:
            vals = [r[c] for r in part]
            nums = [num(v) for v in vals]
            if vals and all(n is not None for n in nums):
                med, lo, hi = statistics.median(nums), min(nums), max(nums)
                lines.append(f"  {c:34s} {med:g}" + ("" if lo == hi else f"  ({lo:g} .. {hi:g})"))
            elif vals:
                lines.append(f"  {c:34s} {sorted(set(vals))}")
        lines.append("")
    open(os.path.join(outdir, "summary.txt"), "w").write("\n".join(lines))
    return "\n".join(lines)


def sh(cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=30).stdout
    except (OSError, subprocess.SubprocessError) as e:
        return f"{cmd}: {e}\n"


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", default=os.path.join(here, "..", "docs", "research", "raw", "arbeitsordner",
                                                    "dock-" + time.strftime("%Y-%m-%d-%H%M")))
    ap.add_argument("--once", action="store_true", help="print one sample and exit")
    ap.add_argument("--timeout", type=int, default=180, help="seconds to wait for a step's state before moving on")
    ap.add_argument("--hold-scale", type=float, default=1.0, help="factor for the hold times (for a trial run of the script itself)")
    a = ap.parse_args()
    if a.once:
        for k, v in sample("once", rapl_files()).items():
            print(f"{k:34s} {v}")
        return 0
    out = os.path.abspath(a.out)
    os.makedirs(out, exist_ok=False)
    start = time.time()
    meta = {"started": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "kernel": os.uname().release,
            "repo_commit": sh(["git", "-C", here, "rev-parse", "--short", "HEAD"]).strip(),
            "repo_dirty": bool(sh(["git", "-C", here, "status", "--porcelain"]).strip()),
            "daemon_state": status_json().get("state"), "device": status_json().get("device")}
    json.dump(meta, open(os.path.join(out, "meta.json"), "w"), indent=1)
    open(os.path.join(out, "lsusb-before.txt"), "w").write(sh(["lsusb"]) + sh(["lsusb", "-t"]))
    print(f"Ausgabe: {out}\nNur lesen, kein sudo. {len(STEPS)} Schritte, etwa 12 Minuten. Enter nur mit der Tastatur des Books.\n")
    rec = Recorder(out)
    rec.start()
    ev = open(os.path.join(out, "events.log"), "w")
    try:
        for name, text, cond, hold in STEPS:
            rec.set_phase(name + ":action")
            print(f"[{name}] {text}\n    (weiter automatisch, sobald der Zustand erreicht ist; sonst Enter, nach {a.timeout} s geht es auch so weiter)")
            why = wait_enter(a.timeout, cond, rec)
            ev.write(f"{time.strftime('%H:%M:%S')}  {name}: reached by {why}\n")
            ev.flush()
            rec.set_phase(name + ":hold")
            for left in range(max(1, int(hold * a.hold_scale)), 0, -1):
                print(f"\r    halten: {left:3d} s ", end="", flush=True)
                time.sleep(1)
            print("\r    fertig.            ")
    except KeyboardInterrupt:
        print("\nAbgebrochen, es wird gespeichert.")
    finally:
        rec.set_phase("end")
        time.sleep(2)
        rec.stop = True
        rec.join(5)
        ev.close()
        since = f"@{int(start)}"
        open(os.path.join(out, "journal-daemon.txt"), "w").write(
            sh(["journalctl", "-u", "surface-powerd.service", "-u", "surface-power-sleep.service", "--since", since, "-o", "short-iso",
                "--no-pager"]))
        open(os.path.join(out, "journal-kernel.txt"), "w").write(sh(["journalctl", "-k", "--since", since, "-o", "short-iso", "--no-pager"]))
        open(os.path.join(out, "lsusb-after.txt"), "w").write(sh(["lsusb"]) + sh(["lsusb", "-t"]))
        events = [(s[0],) for s in STEPS]
        try:
            print("\n" + summary(out, events))
        except (OSError, KeyError) as e:
            print(f"Zusammenfassung nicht erstellt: {e}")
    print(f"\nDateien in {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
