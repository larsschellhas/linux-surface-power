#!/usr/bin/env python3
"""Safety suite per device (plan B7, gate R6): every profile with every blob of its devices through the checks AC-R1 - AC-R17 of
docs/requirements/acceptance-criteria.md.

Run by hand against the local blob corpus (git-ignored, Microsoft content). It is not part of the unit tests and not run in CI.
It runs the real engine and daemon on a fake machine; a guard stops the run on any attempt to start a process, load a library,
send an ioctl or touch /sys, /dev, /proc, /run, /etc or /var, apart from its own work directory on the RAM disk
/dev/shm (scripts/safetysim/sandbox.py).

PyPy computes the closed loop about five times as fast. Its audit events are incomplete, so under any interpreter but CPython the
suite runs only inside a bubblewrap jail, which it starts itself (scripts/safetysim/jail.py).

A part of a blob's results (open loop, closed loop, daemon, the daemon replay of AC-R5) is computed again only if something it
depends on has changed: the blob, the profile, the source files its modules import, the interpreter (scripts/safetysim/cache.py).
The report names what was reused. For a release run: --fresh.

Usage: python3 -I scripts/safety-sim.py [--profile NAME ...] [--only open,loop,daemon] [--quick] [--jobs N] [--out FILE]
       pypy3 -I scripts/safety-sim.py ...   the same, faster, inside the jail
       --profile  part of a profile file name, e.g. pro-10 (default: every profile)
       --quick    closed loop with the nominal time constants only (not a full result)
       --fresh    compute everything, whatever is stored
       --cache    directory of the stored results (default: docs/research/raw/safety-sim-cache); --no-cache: keep nothing
The exit code is 0 only if every selected profile passes.
"""
import argparse
import copy
import datetime
import inspect
import multiprocessing
import os
import platform
import subprocess
import sys
import tempfile
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.dont_write_bytecode = True
for p in (HERE, os.path.join(HERE, "..", "src"), os.path.join(HERE, "..", "tests")):
    sys.path.insert(0, os.path.normpath(p))

from safetysim import cache, daemonsim, jail, model, openloop, plant, sandbox  # noqa: E402

PARTS = ("open", "loop", "daemon")
IDS = [f"AC-R{i}" for i in range(1, 18)]
CRASHED = "the check crashed:\n"
RAW = os.path.join(model.REPO, "docs", "research", "raw")         # git-ignored
CACHE_DIR = None                       # where results are stored: the only place besides the work directory that may be written


def _guard(work: str) -> None:
    if jail.needed():
        jail.verify(model.REPO)          # the kernel's barrier; the Python guard does not hold on this interpreter
        return
    sandbox.install([work] + ([CACHE_DIR] if CACHE_DIR else []))
    sandbox.self_test()


def _worker_start(work: str) -> None:
    tempfile.tempdir = work
    _guard(work)


def guarded(keys, call):
    try:
        return call()
    except sandbox.SandboxViolation:
        raise
    except Exception:  # noqa: BLE001 - a crash is a failed check, not the end of the suite
        res = model.Result(status="FAIL", violations=[CRASHED + traceback.format_exc(limit=6)])
        return {k: res for k in keys}


def run_open(device, blob, quick) -> dict:
    results = {}
    for key, check in openloop.CHECKS:
        results.update(guarded([key], lambda: {key: check(blob, device.profile.variant)}))
    return results


def run_loop(device, blob, quick) -> dict:
    variant, family = device.profile.variant, plant.family_of(device.profile.file)
    results = guarded(["AC-R6", "AC-R7", "AC-R8", "AC-R9"], lambda: plant.check_closed_loop(blob, variant, quick, family))
    results.update(guarded(["AC-R16"], lambda: {"AC-R16": plant.check_stuck(blob, variant, family)}))
    return results


def run_daemon(device, blob, quick) -> dict:
    return guarded(list(daemonsim.KEYS), lambda: daemonsim.check_daemon(device, blob))


def run_replay(device, blob, lost) -> dict:
    """AC-R5 once more on the real daemon. On a copy: what the open loop found stays as it was found."""
    result = copy.deepcopy(lost)
    return guarded(["AC-R5"], lambda: daemonsim.judge_lost(device, blob, result) or {"AC-R5": result})


# What calls the checks is part of every stored result's key.
CALLERS = "".join(inspect.getsource(f) for f in (guarded, run_open, run_loop, run_daemon, run_replay))


def run_blob(task):
    """All checks of one blob of one profile: each part computed, or taken from the store."""
    device, blob, parts, quick, store, commit = task
    results, origin, started = {}, {}, time.monotonic()

    def part(name, compute):
        key = cache.key(name, device, blob.path, quick, CALLERS)
        stored = store.get(key)
        if stored is None:
            t = time.monotonic()
            found = compute()
            stored = {"results": found, "commit": commit, "seconds": time.monotonic() - t,
                      "when": datetime.datetime.now().astimezone().isoformat(timespec="minutes")}
            if not any(v.startswith(CRASHED) for r in found.values() for v in r.violations):
                store.put(key, stored)
            origin[name] = None
        else:
            origin[name] = f"{stored['when']}, commit {stored['commit']}"
        results.update(stored["results"])

    for name, run in (("open", run_open), ("loop", run_loop), ("daemon", run_daemon)):
        if name in parts:
            part(name, lambda run=run: run(device, blob, quick))
    if "daemon" in parts and "open" in parts:
        lost = results["AC-R5"]
        part("replay", lambda: run_replay(device, blob, lost))
    return device.profile.file, blob.label, results, time.monotonic() - started, origin


def verdict(results: dict, full: bool) -> str:
    statuses = {r.status for k, r in results.items() if k != "AC-R16"}
    if "FAIL" in statuses:
        return "FAIL"
    if "not checked" in statuses:
        return "incomplete"
    return "pass" if full else "pass (partial run)"


def reuse(origin: dict) -> str:
    """What of a blob was not computed in this run."""
    return "; ".join(f"{name} reused ({when})" for name, when in origin.items() if when) or "all computed in this run"


def report(done: list, problems: list, parts, quick: bool, commit: str, limit: int) -> tuple[str, bool]:
    full = set(parts) == set(PARTS) and not quick
    out = ["# Safety suite (B7): report", "",
           f"{datetime.datetime.now().astimezone().isoformat(timespec='minutes')}, commit {commit}, parts: {', '.join(parts)}"
           f"{', quick plant grid' if quick else ''}. {platform.python_implementation()} {platform.python_version()}"
           f"{' inside the bubblewrap jail' if jail.needed() else ''}. Local file: it quotes values computed from device blobs.",
           "", f"Parts taken from earlier runs: {sum(1 for d in done for v in d[4].values() if v)} of "
           f"{sum(len(d[4]) for d in done)}.", ""]
    out += [f"- not assigned: {p}" for p in problems]
    out += ["", "## Summary", "", "| Profile | Blob | Verdict | Failed | Not checked |", "|---|---|---|---|---|"]
    passed = True
    for profile, label, results, _s, _o in done:
        v = verdict(results, full)
        passed &= v.startswith("pass")
        order = sorted(results, key=IDS.index)
        out.append(f"| {profile} | {label} | {v} | {', '.join(k for k in order if results[k].status == 'FAIL') or '-'} | "
                   f"{', '.join(k for k in order if results[k].status == 'not checked') or '-'} |")
    for profile, label, results, seconds, origin in done:
        out += ["", f"## {profile}: {label}", f"({seconds:.0f} s; {reuse(origin)})", ""]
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
    ap.add_argument("--cache", default=os.path.join(RAW, "safety-sim-cache") if os.path.isdir(RAW) else None,
                    help="directory of the stored results")
    ap.add_argument("--no-cache", action="store_true", help="keep and reuse nothing")
    ap.add_argument("--fresh", action="store_true", help="compute everything, whatever is stored")
    args = ap.parse_args()
    folder = None if args.no_cache or not args.cache else os.path.abspath(args.cache)
    if folder and not os.path.isdir(folder):
        os.makedirs(folder)
    global CACHE_DIR
    CACHE_DIR = folder
    if jail.needed():
        writable = [folder] if folder else []
        if args.out and not os.environ.get(jail.MARK):
            open(args.out, "a").close()                                  # the jail can only bind what exists
            writable.append(args.out)
        try:
            if not os.environ.get(jail.MARK):
                jail.enter(__file__, sys.argv[1:], writable)
            jail.verify(model.REPO)                              # the mark alone proves nothing
        except jail.JailError as e:
            print(f"not run: {e}", file=sys.stderr)
            return 2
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
    try:
        commit = subprocess.run(["git", "-C", HERE, "describe", "--always", "--dirty"], capture_output=True, text=True,
                                check=False, timeout=10).stdout.strip() or "?"
    except OSError:
        commit = "?"
    store = cache.Store(folder, args.fresh)
    tasks = [(d, b, parts, args.quick, store, commit) for d in devices for b in d.blobs]
    out_file = open(args.out, "w") if args.out else None             # opened before the guard: it may lie anywhere
    # The fake machine on the RAM disk where there is one: the daemon under test opens dozens of its files in every cycle.
    ram = "/dev/shm" if os.path.isdir("/dev/shm") and os.access("/dev/shm", os.W_OK) else None
    with tempfile.TemporaryDirectory(prefix="safety-sim-", dir=ram) as work:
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
                reused = sum(1 for v in item[4].values() if v)
                print(f"{item[0]} {item[1]}: {verdict(item[2], full)} ({item[3]:.0f} s"
                      f"{f', {reused} of {len(item[4])} parts reused' if reused else ''})", file=sys.stderr, flush=True)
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
