#!/usr/bin/env python3
"""Safety suite per device (plan B7, gate R6): every profile with every blob of its devices through the checks AC-R1 - AC-R17 of
docs/requirements/acceptance-criteria.md.

Run by hand against the local blob corpus (git-ignored, Microsoft content). It is not part of the unit tests and not run in CI.
It runs the real engine and daemon on a fake machine; a guard stops the run on any attempt to start a process, load a library,
send an ioctl or touch /sys, /dev, /proc, /run, /etc or /var (scripts/safetysim/sandbox.py).

Usage: python3 -I scripts/safety-sim.py [--profile NAME ...] [--only open,loop,daemon] [--quick] [--jobs N] [--out FILE]
       --profile  part of a profile file name, e.g. pro-10 (default: every profile)
       --quick    closed loop with the nominal time constants only (not a full result)
The exit code is 0 only if every selected profile passes.
"""
import argparse
import datetime
import multiprocessing
import os
import subprocess
import sys
import tempfile
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.dont_write_bytecode = True
for p in (HERE, os.path.join(HERE, "..", "src"), os.path.join(HERE, "..", "tests")):
    sys.path.insert(0, os.path.normpath(p))

from safetysim import daemonsim, model, openloop, plant, sandbox  # noqa: E402

PARTS = ("open", "loop", "daemon")
IDS = [f"AC-R{i}" for i in range(1, 18)]
_WORK = None


def _guard(work: str) -> None:
    sandbox.install([work])
    sandbox.self_test()


def _worker_start(work: str) -> None:
    tempfile.tempdir = work
    _guard(work)


def run_blob(task):
    """All checks of one blob of one profile."""
    device, blob, parts, quick = task
    variant = device.profile.variant
    results, started = {}, time.monotonic()

    def guarded(keys, call):
        try:
            return call()
        except sandbox.SandboxViolation:
            raise
        except Exception:  # noqa: BLE001 - a crash is a failed check, not the end of the suite
            res = model.Result(status="FAIL", violations=["the check crashed:\n" + traceback.format_exc(limit=6)])
            return {k: res for k in keys}

    if "open" in parts:
        for key, check in openloop.CHECKS:
            results.update(guarded([key], lambda: {key: check(blob, variant)}))
    if "loop" in parts:
        family = plant.family_of(device.profile.file)
        results.update(guarded(["AC-R6", "AC-R7", "AC-R8", "AC-R9"],
                               lambda: plant.check_closed_loop(blob, variant, quick, family)))
        results.update(guarded(["AC-R16"], lambda: {"AC-R16": plant.check_stuck(blob, variant, family)}))
    if "daemon" in parts:
        results.update(guarded(list(daemonsim.KEYS), lambda: daemonsim.check_daemon(device, blob)))
        if "AC-R5" in results:
            results.update(guarded(["AC-R5"], lambda: daemonsim.judge_lost(device, blob, results["AC-R5"]) or
                                   {"AC-R5": results["AC-R5"]}))
    return device.profile.file, blob.label, results, time.monotonic() - started


def verdict(results: dict, full: bool) -> str:
    statuses = {r.status for k, r in results.items() if k != "AC-R16"}
    if "FAIL" in statuses:
        return "FAIL"
    if "not checked" in statuses:
        return "incomplete"
    return "pass" if full else "pass (partial run)"


def report(done: list, problems: list, parts, quick: bool, commit: str, limit: int) -> tuple[str, bool]:
    full = set(parts) == set(PARTS) and not quick
    out = ["# Safety suite (B7): report", "",
           f"{datetime.datetime.now().astimezone().isoformat(timespec='minutes')}, commit {commit}, parts: {', '.join(parts)}"
           f"{', quick plant grid' if quick else ''}. Local file: it quotes values computed from device blobs.", ""]
    out += [f"- not assigned: {p}" for p in problems]
    out += ["", "## Summary", "", "| Profile | Blob | Verdict | Failed | Not checked |", "|---|---|---|---|---|"]
    passed = True
    for profile, label, results, _s in done:
        v = verdict(results, full)
        passed &= v.startswith("pass")
        order = sorted(results, key=IDS.index)
        out.append(f"| {profile} | {label} | {v} | {', '.join(k for k in order if results[k].status == 'FAIL') or '-'} | "
                   f"{', '.join(k for k in order if results[k].status == 'not checked') or '-'} |")
    for profile, label, results, seconds in done:
        out += ["", f"## {profile}: {label}", f"({seconds:.0f} s)", ""]
        for key in sorted(results, key=IDS.index):
            r = results[key]
            out.append(f"### {key}: {r.status}" + (f" ({r.checked} checks)" if r.checked else ""))
            for title, items in (("violation", r.violations), ("finding", r.findings), ("note", r.notes)):
                out += [f"- {title}: {t}" for t in items[:limit]]
                if len(items) > limit:
                    out.append(f"- ... {len(items) - limit} more {title}s")
    return "\n".join(out) + "\n", passed


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--profile", action="append", default=[])
    ap.add_argument("--only", default=",".join(PARTS))
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2) - 2))
    ap.add_argument("--corpus", default=model.CORPUS)
    ap.add_argument("--out", help="write the report here (default: stdout)")
    ap.add_argument("--limit", type=int, default=12, help="entries per list in the report")
    args = ap.parse_args()
    parts = [p for p in args.only.split(",") if p]
    if not set(parts) <= set(PARTS):
        ap.error(f"--only takes {', '.join(PARTS)}")
    devices, problems = model.devices(args.corpus)
    wanted = args.profile
    if wanted:
        devices = [d for d in devices if any(w in d.profile.file for w in wanted)]
        problems = [p for p in problems if any(w in p for w in wanted)]
    if not devices:
        print("no profile with a blob selected (is the corpus there?)", file=sys.stderr)
        return 2
    order = {"surface-pro-10.toml": 0, "surface-pro-9.toml": 1}      # the two of the control test first
    devices.sort(key=lambda d: (order.get(d.profile.file, 2), d.profile.file))
    tasks = [(d, b, parts, args.quick) for d in devices for b in d.blobs]
    try:
        commit = subprocess.run(["git", "-C", HERE, "describe", "--always", "--dirty"], capture_output=True, text=True,
                                check=False, timeout=10).stdout.strip() or "?"
    except OSError:
        commit = "?"
    out_file = open(args.out, "w") if args.out else None             # opened before the guard: it may lie anywhere
    with tempfile.TemporaryDirectory(prefix="safety-sim-") as work:
        tempfile.tempdir = work
        jobs = min(args.jobs, len(tasks))
        # The workers are started before this process is guarded; each installs the guard for itself.
        pool = multiprocessing.get_context("fork").Pool(jobs, _worker_start, (work,)) if jobs > 1 else None
        done = []
        try:
            if pool is None:
                _guard(work)
            results = pool.imap(run_blob, tasks) if pool else map(run_blob, tasks)
            for item in results:
                done.append(item)
                full = set(parts) == set(PARTS) and not args.quick
                print(f"{item[0]} {item[1]}: {verdict(item[2], full)} ({item[3]:.0f} s)", file=sys.stderr, flush=True)
        finally:
            if pool:
                pool.terminate()
        text, passed = report(done, problems, parts, args.quick, commit, args.limit)
        if out_file:
            out_file.write(text)
            out_file.close()
        else:
            sys.stdout.write(text)
        sys.stdout.flush()
    return 0 if passed and not problems else 1


if __name__ == "__main__":
    sys.exit(main())
