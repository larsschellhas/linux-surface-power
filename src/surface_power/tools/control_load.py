"""Load for the control run before the beta (`docs/beta.md`, plan L9 condition b): 10 minutes by default while the daemon controls.

The CPU load is the tester kit's (one SHA-512 process per CPU, no extra package). The device's blob decides whether a dGPU load runs too:
only where the daemon's blob writes the dGPU limit `0B7B5350/201` (Surface Book, Laptop Studio), read from the running daemon's status
file, as the installers decide on the clock helper (`dgpu_output`). The GPU load is the ffmpeg CUDA load of `knowledge/sb3-test-practice.md`
on an NVIDIA GPU. Where it is required but cannot run (no NVIDIA GPU, no ffmpeg or one without CUDA and NVENC), the tool does not start:
it names what is missing and how to install it on this distribution, and asks to start again (`--cpu-only` runs anyway; such a run does
not count). If ffmpeg ends early during the run, the CPU load goes on, the result says so, and the same kind of hint follows.

It needs no root. It stops the load when the daemon leaves `control` (emergency, yielded, paused for sleep, stopped), when its status file
is gone for 10 s, or when the CPU package stays at 105 °C or more for 15 s (rule of `scripts/field-test.py`). The daemon's own emergency
rules keep running underneath. The result (`control-load-<time>.json`) says when the load ran, with which parts, and why it ended.
"""
import argparse
import ctypes
import datetime as dt
import glob
import json
import os
import shutil
import signal
import subprocess
import sys
import time

from ..adapters import gpu
from .kit import load as kitload

STATUS = "run/surface-power/status.json"
DGPU_LIMIT = "0B7B5350/201"
TEMP_GUID = "2E8B14C2"
SAMPLE_S = 2
PKG_ABORT_C, PKG_ABORT_S = 105.0, 15
STATUS_LOST_S = 10
# A compute load on the NVIDIA GPU at about 99 % without root [M, SB3, 26.11.2026]; -t ends it by itself at the deadline.
GPU_FILTER = "format=yuv420p,hwupload_cuda," + ",".join(["bilateral_cuda=sigmaS=10:sigmaR=0.1:window_size=21"] * 2)


def gpu_cmd(seconds: float) -> list[str]:
    return ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-init_hw_device", "cuda=cu:0", "-filter_hw_device", "cu",
            "-t", str(int(seconds)), "-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=60", "-vf", GPU_FILTER,
            "-c:v", "hevc_nvenc", "-preset", "p7", "-f", "null", "-"]


def read_status(root: str) -> dict | None:
    try:
        with open(os.path.join(root, STATUS)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def needs_gpu(status: dict) -> bool:
    """The daemon's blob writes the dGPU limit."""
    return any(o.get("channel") == DGPU_LIMIT for o in status.get("outputs", ()))


def _skin(channel: str) -> bool:
    """A skin sensor: SAM 500 + n or KIP (base) 600 + n; not 101 (GPU) or 102 (CPU), which the same GUID carries."""
    guid, _, num = str(channel).partition("/")
    return guid == TEMP_GUID and num.isdigit() and 500 <= int(num) < 700


def skin_max_c(status: dict) -> float | None:
    vals = [i["value"] for i in status.get("inputs", ()) if i.get("valid") and _skin(i.get("channel", ""))]
    return round((max(vals) - 2731) / 10, 1) if vals else None


def _text(path: str) -> str | None:
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return None


def package_c(root: str) -> float | None:
    """The CPU package temperature from coretemp (k10temp's Tctl on AMD), readable without root."""
    for d in sorted(glob.glob(os.path.join(root, "sys/class/hwmon/hwmon*"))):
        if _text(os.path.join(d, "name")) not in ("coretemp", "k10temp"):
            continue
        for lab in sorted(glob.glob(os.path.join(d, "temp*_label"))):
            if _text(lab) in ("Package id 0", "Tctl"):
                try:
                    return round(int(_text(lab[:-len("label")] + "input") or "") / 1000, 1)
                except ValueError:
                    continue
    return None


def _die_with_parent() -> None:
    """In the child: SIGTERM when this tool is gone (prctl PR_SET_PDEATHSIG), so a killed tool leaves no GPU load behind."""
    try:
        ctypes.CDLL(None, use_errno=True).prctl(1, signal.SIGTERM)
    except (OSError, AttributeError):
        pass


class GpuLoad:
    def __init__(self, popen=subprocess.Popen):
        self.popen, self.proc, self.started = popen, None, None

    def start(self, seconds: float) -> None:
        self.proc = self.popen(gpu_cmd(seconds), stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, preexec_fn=_die_with_parent)

    def ended_early(self) -> str | None:
        """The reason if ffmpeg has already ended on its own (no CUDA, no NVENC, driver mismatch ...)."""
        if self.proc is None or self.proc.poll() is None:
            return None
        err = (self.proc.stderr.read() or b"").decode(errors="replace").strip().splitlines() if self.proc.stderr else []
        return f"ffmpeg ended with {self.proc.returncode}" + (f": {err[-1]}" if err else "")

    def stop(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()


FFMPEG_NEEDS = {"-encoders": ("hevc_nvenc",), "-filters": ("hwupload_cuda", "bilateral_cuda")}


def ffmpeg_lacks(run=subprocess.run) -> list[str]:
    """What the installed ffmpeg lacks for the GPU load (an encoder or filter name each)."""
    missing = []
    for flag, names in FFMPEG_NEEDS.items():
        try:
            text = run(["ffmpeg", "-hide_banner", flag], capture_output=True, text=True, timeout=20).stdout
        except (OSError, subprocess.TimeoutExpired):
            text = ""
        missing += [n for n in names if f" {n} " not in text]
    return missing


def os_family(root: str) -> str:
    ids = set()
    for line in (_text(os.path.join(root, "etc/os-release")) or "").splitlines():
        key, _, val = line.partition("=")
        if key in ("ID", "ID_LIKE"):
            ids.update(val.strip('"').split())
    for fam in ("debian", "ubuntu", "fedora", "arch", "suse", "opensuse"):
        if fam in ids:
            return {"ubuntu": "debian", "opensuse": "suse"}.get(fam, fam)
    return "other"


INSTALL = {"debian": "sudo apt install ffmpeg", "fedora": "sudo dnf install ffmpeg", "arch": "sudo pacman -S ffmpeg",
           "suse": "sudo zypper install ffmpeg"}


def hint(info: dict, root: str) -> str:
    """What the tester can do about a GPU part that cannot run."""
    reason = info.get("reason") or ""
    if reason.startswith("no NVIDIA GPU"):
        return "Attach the base (Surface Book) and check that the NVIDIA driver is loaded, then start this test again."
    if reason.startswith("ffmpeg ended"):
        return ("Check that the NVIDIA driver works (after a driver update a reboot is needed), then start this test again. "
                "The last ffmpeg message is in the result file.")
    cmd = INSTALL.get(os_family(root))
    how = f"Install it: {cmd}" if cmd else "Install ffmpeg from your distribution"
    return (f"{how}. It needs NVIDIA support (CUDA filters and the NVENC encoder); if your distribution's ffmpeg lacks it, use a "
            "full build. Then start this test again.")


def gpu_plan(status: dict, root: str, which=shutil.which, lacks=ffmpeg_lacks) -> dict:
    """Whether the GPU part is required and whether it can run."""
    required = needs_gpu(status)
    if not required:
        return {"required": False, "run": False, "reason": "the blob writes no dGPU limit"}
    if gpu.find_nvidia_gpu(root) is None:
        return {"required": True, "run": False, "reason": "no NVIDIA GPU found (base detached?)"}
    if which("ffmpeg") is None:
        return {"required": True, "run": False, "reason": "ffmpeg is not installed"}
    missing = lacks()
    if missing:
        return {"required": True, "run": False, "reason": "ffmpeg lacks " + ", ".join(missing)}
    return {"required": True, "run": True, "reason": None}


def run(root: str, seconds: float, cpus: int | None, cpu_load, gpu_load, gpu_info: dict, clock=time.monotonic, sleep=time.sleep,
        wall=lambda: dt.datetime.now().astimezone(), say=print) -> dict:
    """The load with its samples; stopped on every way out."""
    out = {"start": wall().isoformat(timespec="seconds"), "requested_s": seconds, "cpu": {"method": kitload.LOAD_NAME,
           "processes": cpus or os.cpu_count() or 1}, "gpu": dict(gpu_info), "samples": [], "aborted": None}
    t0, hot_since, lost_since = clock(), None, None
    try:
        cpu_load.start(seconds + 15, cpus)
        if gpu_info.get("run"):
            gpu_load.start(seconds + 15)
            out["gpu"]["command"] = " ".join(gpu_cmd(seconds + 15))
        while clock() - t0 < seconds:
            sleep(SAMPLE_S)
            t = clock() - t0
            st, pkg = read_status(root), package_c(root)
            g = (st or {}).get("dgpu") or {}
            out["samples"].append({"t": round(t, 1), "state": (st or {}).get("state"), "skin_max_c": skin_max_c(st) if st else None,
                                   "package_c": pkg, "dgpu_power_w": g.get("power_w"), "dgpu_cap_mhz": g.get("cap_mhz"),
                                   "ac": ((st or {}).get("slider") or {}).get("ac")})
            if st is None:
                lost_since = lost_since if lost_since is not None else t
                if t - lost_since >= STATUS_LOST_S:
                    out["aborted"] = "the daemon's status file is gone (daemon stopped?)"
            else:
                lost_since = None
                if st.get("state") != "control":
                    out["aborted"] = f"the daemon left control: {st.get('state')}"
            if pkg is not None and pkg >= PKG_ABORT_C:
                hot_since = hot_since if hot_since is not None else t
                if t - hot_since >= PKG_ABORT_S:
                    out["aborted"] = f"CPU package at {pkg} °C for {PKG_ABORT_S} s"
            else:
                hot_since = None
            if gpu_info.get("run") and out["gpu"].get("ended_early") is None:
                early = gpu_load.ended_early()
                if early:
                    out["gpu"]["ended_early"] = early
                    say(f"GPU load ended early: {early}; the CPU load goes on")
            if out["aborted"]:
                say(f"load stopped: {out['aborted']}")
                break
            if int(t) % 60 < SAMPLE_S:
                s = out["samples"][-1]
                say(f"{int(t) // 60:2d} min: daemon {s['state']}, skin max {s['skin_max_c']} °C, CPU package {s['package_c']} °C"
                    + (f", dGPU {s['dgpu_power_w']} W" if gpu_info.get("run") else ""))
    except KeyboardInterrupt:
        out["aborted"] = "interrupted (Ctrl-C)"
    finally:
        cpu_load.stop()
        gpu_load.stop()
    out["end"] = wall().isoformat(timespec="seconds")
    out["loaded_s"] = round(clock() - t0, 1)
    gpu_ok = (not out["gpu"]["required"]) or (out["gpu"]["run"] and not out["gpu"].get("ended_early"))
    out["counts_for_beta"] = out["aborted"] is None and out["loaded_s"] >= 600 and gpu_ok
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--minutes", type=float, default=10.0, help="length of the load (default 10, the minimum for the beta)")
    ap.add_argument("--cpus", type=int, help="CPU load processes (default: one per CPU)")
    ap.add_argument("--cpu-only", action="store_true", help="run without the required GPU part (the run does not count for the beta)")
    ap.add_argument("--root", default="/", help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    st = read_status(args.root)
    if st is None:
        print("The daemon is not running (no status file). Install and start it first (docs/control-test.md).", file=sys.stderr)
        return 2
    if st.get("state") != "control":
        print(f"The daemon is in '{st.get('state')}', not in control. This load is for the control run.", file=sys.stderr)
        return 2
    info = gpu_plan(st, args.root)
    if info["required"] and not info["run"]:
        print(f"This device's configuration limits the dGPU, so the test needs a GPU load too, but: {info['reason']}.", file=sys.stderr)
        print(hint(info, args.root), file=sys.stderr)
        if not args.cpu_only:
            print("Nothing was started. (--cpu-only runs the CPU part alone; such a run does not count for the beta.)", file=sys.stderr)
            return 3
    print(f"CPU load: {kitload.LOAD_NAME}, {args.cpus or os.cpu_count()} process(es), {args.minutes:g} min.")
    print("GPU load: " + ("ffmpeg on the NVIDIA GPU." if info["run"] else
                          f"not needed ({info['reason']})." if not info["required"] else
                          "left out (--cpu-only). This run will not count for the beta."))
    print("Leave the machine plugged in or on battery as you like, but do not suspend it during the load. Ctrl-C stops it.")
    res = run(args.root, args.minutes * 60, args.cpus, kitload.Load(), GpuLoad(), info)
    name = f"control-load-{dt.datetime.now():%Y%m%d-%H%M%S}.json"
    with open(name, "w") as f:
        json.dump(res, f, indent=1)
    print(f"Saved {name}: loaded {res['loaded_s'] / 60:.1f} min, "
          + ("counts for the beta." if res["counts_for_beta"] else "does NOT count for the beta"
             + (f" ({res['aborted']})" if res["aborted"] else "") + "."))
    if res["gpu"].get("ended_early"):
        print(hint({"reason": "ffmpeg ended"}, args.root))
    print("Please post this file together with the journal and the time series (docs/control-test.md, step 6).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
