#!/usr/bin/env python3
"""Test of the thermal actions on a real device (plan B23): does a heat request of the daemon really put the machine to sleep and
power it off, from inside the unit's sandbox?

For one stage the installed surface-powerd.service is started through a drop-in under /run. It runs the installed daemon with one
change: the temperature of the daemon's own hibernate request (supervisor.BACKSTOP_C, 60 degC) is lowered to a value that normal
load reaches (default 42 degC). Blob, control, emergency rules and commands are those of the installed daemon, so the change can
only make a request come earlier. It ends with the stage, after the time limit, or with a reboot (/run is emptied).

Stages, each started on its own:
  0      dry run: the request is only logged; probes systemctl and logind from inside the sandbox. Nothing sleeps.
  1      hibernate request, the real commands. One sleep (or failed attempt at one), then 60 degC again.
  2      as 1, and still hot after waking up (made certain by lowering the threshold once more): the next command of the chain
         has to follow (after a suspend: power-off).
  3      critical request (the test sets what the blob's O_CRT would): the machine powers off.
  4      as 3, and the test makes the regular power-off fail: the daemon has to force it. Programs are killed.
  clean  remove what an interrupted run left behind.

Not covered: the blob's own thresholds, which stay as they are.

Usage, as root from a terminal: sudo python3 scripts/thermal-action-test.py STAGE [--temp C] [--minutes N] [--load N]
SAVE YOUR WORK before stages 1 - 4. The log is the journal: journalctl -u surface-powerd (after stage 3 or 4: add -b -1).
"""
import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import time

PREFIX = "/opt/surface-power"
UNIT = "surface-powerd.service"
TEST_DIR = "/run/surface-power-thermal-test"
DROPIN_DIR = "/run/systemd/system/surface-powerd.service.d"
DROPIN = DROPIN_DIR + "/90-thermal-test.conf"
RUN_DIR = "/run/surface-power"                  # the daemon's own; the only place under /run it may write to
STATUS = RUN_DIR + "/status.json"
MARKER = "thermal-test-done"
DEFAULT_C, MIN_C, MAX_C = 42, 36, 50
COOL_K = 2               # a stage starts only this far below the threshold
AWAKE_DROP_K = 10        # stage 2: after waking, the threshold is this much lower: the machine counts as still hot
ABORT_C = 52             # the load stops here: below the temperatures from which the SB3 blobs request something themselves
MINUTES = 15

STAGES = {
    0: dict(mode="--dry-run", critical=False, block=False, sleeps=1,
            text="dry run. The request is only logged. Nothing goes to sleep, nothing is written."),
    1: dict(mode="--control", critical=False, block=False, sleeps=1,
            text="hibernate request. Where hibernation is not set up (the daemon says so in its log): suspend. Wake the machine\n"
                 "  once. Where it is set up: the machine hibernates and powers off. If it stays on, suspend follows."),
    2: dict(mode="--control", critical=False, block=False, sleeps=2,
            text="hibernate request, still hot after waking. Expect: sleep, you wake it, and about 35 s later the NEXT command\n"
                 "  follows: after the suspend THE MACHINE POWERS OFF."),
    3: dict(mode="--control", critical=True, block=False, sleeps=1,
            text="critical request. THE MACHINE POWERS OFF."),
    4: dict(mode="--control", critical=True, block=True, sleeps=1,
            text="critical request with the regular power-off failing on purpose. THE MACHINE IS POWERED OFF BY FORCE:\n"
                 "  running programs are killed, unsaved work is lost."),
}

# One CPU load process: quiet on Ctrl-C, and it ends by itself when the script is gone.
LOAD = """import os
parent = os.getppid()
try:
    while os.getppid() == parent:
        for _ in range(10 ** 6):
            pass
except KeyboardInterrupt:
    pass
"""

PROBES = [["systemctl", "is-system-running"]] + [
    ["busctl", "call", "org.freedesktop.login1", "/org/freedesktop/login1", "org.freedesktop.login1.Manager", method]
    for method in ("CanSuspend", "CanHibernate", "CanPowerOff")]


def boottime() -> float:
    return time.clock_gettime(time.CLOCK_BOOTTIME)          # also counts time asleep


# --- inside the service: the installed daemon with the lower threshold ---

class Hook:
    def __init__(self, cfg: dict, daemon, supervisor, actions, clock=boottime, probe=subprocess.run):
        self.cfg, self.daemon, self.supervisor, self.actions = cfg, daemon, supervisor, actions
        self.clock, self.probe = clock, probe
        self.armed = self.latched = False
        self.sleeps = 0
        self.original_c = supervisor.BACKSTOP_C
        self.original_runner = None

    def install(self) -> None:
        cls, hook = self.daemon.Daemon, self
        init, cycle, slept, thermal = cls.__init__, cls.cycle, cls.slept, cls._thermal_actions

        def new_init(d, *args, **kwargs):
            init(d, *args, **kwargs)
            hook.arm(d)

        def new_cycle(d, now_ms):
            if hook.armed and hook.clock() >= hook.cfg["deadline"]:
                hook.disarm(d, "time limit reached")
            return cycle(d, now_ms)

        def new_slept(d):
            slept(d)
            hook.after_sleep(d)

        def new_thermal(d, now_ms, rounded):
            if hook.armed and hook.cfg["critical"] and (hook.latched or d.guard.backstop):
                hook.critical(d, now_ms, rounded)
            else:
                thermal(d, now_ms, rounded)
                if hook.armed and hook.cfg["mode"] == "--dry-run" and d.actions.requests[hook.actions.HOT].warned:
                    hook.disarm(d, "dry run: the request has been logged")     # nothing sleeps, so nothing else ends it

        cls.__init__, cls.cycle, cls.slept, cls._thermal_actions = new_init, new_cycle, new_slept, new_thermal

    def marker(self, d) -> str:
        return os.path.join(d.args.run_dir, MARKER)

    def arm(self, d) -> None:
        if read(self.marker(d)) == self.cfg["id"]:
            d.log("notice", "TEST: not armed, this test has already finished")
            return
        if self.clock() >= self.cfg["deadline"]:
            d.log("notice", "TEST: not armed, its time limit has passed")
            return
        wanted = self.cfg["mode"].lstrip("-")
        if d.mode != wanted:
            d.log("warning", f"TEST: not armed, the daemon is in {d.mode} and the stage needs {wanted}")
            return
        for cmd in PROBES:
            try:
                r = self.probe(cmd, capture_output=True, text=True, timeout=5, check=False)
                answer = f"exit {r.returncode}: {(r.stdout + r.stderr).strip()}"
            except (OSError, subprocess.TimeoutExpired) as e:
                answer = f"failed: {e}"
            d.log("notice", f"TEST probe from the sandbox: {cmd[0]} {cmd[-1]} -> {answer}")
        self.supervisor.BACKSTOP_C = self.cfg["threshold_c"]
        if self.cfg["block"]:
            self.original_runner = real = d.actions.runner
            blocked = self.actions.COMMANDS[self.actions.CRT][0]

            def runner(cmd):
                if cmd == blocked:
                    d.log("crit", f"TEST: '{' '.join(cmd)}' is not run, it is reported as failed on purpose")
                    return False
                return real(cmd)
            d.actions.runner = runner
        self.armed = True
        d.log("notice", f"TEST armed: stage {self.cfg['stage']}, daemon backstop at {self.cfg['threshold_c']} degC instead of "
                        f"{self.original_c} degC, until {self.cfg['sleeps']} sleep(s) or the time limit")

    def critical(self, d, now_ms: int, rounded: dict) -> None:
        """Once the threshold has held, the request stays until the test ends, as a blob far above its limit would keep it."""
        self.latched = True
        requests = {**rounded, self.actions.CRT: 2}
        why = {self.actions.CRT: f"TEST (critical request, skin >= {self.cfg['threshold_c']} degC)"}
        for prio, text in d.actions.step(now_ms, requests, armed=(d.mode == "control"), why=why):
            d.log(prio, text)

    def after_sleep(self, d) -> None:
        if not self.armed:
            return
        self.sleeps += 1
        if self.sleeps >= self.cfg["sleeps"]:
            self.disarm(d, f"after sleep {self.sleeps}")
        else:
            # The daemon starts its chain over once a request has been gone for 60 s awake. A machine cools in its sleep and
            # heats up again more slowly than that, so "still hot after waking" has to be made certain here.
            self.supervisor.BACKSTOP_C = self.cfg["threshold_c"] - AWAKE_DROP_K
            d.log("notice", f"TEST: awake after sleep {self.sleeps} of {self.cfg['sleeps']}, still armed; the machine counts as "
                            f"still hot: backstop now {self.supervisor.BACKSTOP_C} degC. Expect the next command in about 35 s")

    def disarm(self, d, why: str) -> None:
        self.armed = self.latched = False
        self.supervisor.BACKSTOP_C = self.original_c
        if self.original_runner is not None:
            d.actions.runner, self.original_runner = self.original_runner, None
        d.guard._skin_over.since, d.guard.backstop = None, False       # only the backstop starts over, no emergency rule
        try:
            with open(self.marker(d), "w", encoding="utf-8") as f:
                f.write(self.cfg["id"])
        except OSError as e:
            d.log("warning", f"TEST: cannot write the end marker: {e}")
        d.log("notice", f"TEST disarmed ({why}): daemon backstop back at {self.original_c} degC")


def read(path: str) -> str | None:
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return None


def wrapper(config_path: str, daemon_args: list[str]) -> int:
    from surface_power import daemon, supervisor
    from surface_power.adapters import actions
    with open(config_path, encoding="utf-8") as f:
        cfg = json.load(f)
    Hook(cfg, daemon, supervisor, actions).install()
    return daemon.run(daemon_args)


# --- the terminal side ---

class Refused(Exception):
    pass


def say(text: str) -> None:
    try:
        print(f"[{time.strftime('%H:%M:%S')}] {text}", flush=True)
    except OSError:                              # the terminal is gone: cleaning up still has to happen
        pass


def sh(*cmd: str, check: bool = True) -> str:
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=90, check=False)
    if check and r.returncode:
        raise Refused(f"'{' '.join(cmd)}' failed: {(r.stderr or r.stdout).strip()}")
    return r.stdout.strip()


def shutting_down() -> bool:
    return sh("systemctl", "is-system-running", check=False) == "stopping"


def check_installed() -> None:
    code = ("from surface_power import supervisor, daemon; from surface_power.adapters import actions; "
            "print(supervisor.BACKSTOP_C == 60 and hasattr(daemon.Daemon, '_thermal_actions') "
            "and hasattr(daemon.Daemon, 'slept') and hasattr(actions, 'COMMANDS'))")
    if sh(f"{PREFIX}/bin/python3", "-I", "-c", code, check=False) != "True":
        raise Refused(f"the daemon in {PREFIX} does not have the thermal actions of B23: install the current one first")


def parse_exec_start(shown: str) -> list[str]:
    """The arguments of ExecStart as `systemctl show -p ExecStart --value` prints them."""
    if "argv[]=" not in shown:
        raise Refused(f"cannot read ExecStart of {UNIT}: {shown!r}")
    return shown.split("argv[]=", 1)[1].split(" ;", 1)[0].split()[1:]


def dropin(daemon_args: list[str]) -> str:
    return ("# thermal-action-test.py: for one test stage; gone with the next reboot\n[Service]\nRestart=no\nExecStart=\n"
            f"ExecStart={PREFIX}/bin/python3 -I {TEST_DIR}/thermal-action-test.py wrapper {TEST_DIR}/config.json "
            f"{' '.join(daemon_args)}\n")


def read_status() -> dict | None:
    try:
        if time.time() - os.path.getmtime(STATUS) > 10:
            return None                          # stale: the daemon is paused, stopped or hanging
        with open(STATUS, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def skins(status: dict | None) -> dict[int, float]:
    found = {}
    for entry in (status or {}).get("inputs", []):
        guid, _, channel = entry["channel"].partition("/")
        if guid == "2E8B14C2" and 500 < int(channel) < 700 and entry["valid"]:
            found[int(channel)] = (entry["value"] - 2731) / 10
    return found


def shown(temps: dict[int, float]) -> str:
    return ", ".join(f"{c}: {t:.1f}" for c, t in sorted(temps.items()))


def preflight(stage: int, temp: int) -> list[str]:
    check_installed()
    if os.path.exists(DROPIN) or os.path.exists(TEST_DIR):
        raise Refused("an earlier run left its files behind: run the stage 'clean' first")
    if sh("systemctl", "is-active", UNIT, check=False) != "active":
        raise Refused(f"{UNIT} is not active")
    status = read_status()
    if status is None:
        raise Refused(f"{STATUS} is missing or old")
    if stage and status["state"] != "control":
        raise Refused(f"the daemon is in state '{status['state']}'; stage {stage} needs control")
    temps = skins(status)
    if not temps:
        raise Refused("the daemon reports no skin temperature")
    if max(temps.values()) > temp - COOL_K:
        raise Refused(f"too warm to start ({shown(temps)} degC): let it cool below {temp - COOL_K} degC")
    say(f"skin now: {shown(temps)} degC")
    return parse_exec_start(sh("systemctl", "show", "-p", "ExecStart", "--value", UNIT))


def setup(cfg: dict, base_args: list[str]) -> None:
    os.makedirs(TEST_DIR, mode=0o755)
    shutil.copyfile(os.path.abspath(__file__), f"{TEST_DIR}/thermal-action-test.py")     # the unit cannot read /home
    with open(f"{TEST_DIR}/config.json", "w", encoding="utf-8") as f:
        json.dump(cfg, f)
    os.makedirs(DROPIN_DIR, mode=0o755, exist_ok=True)
    args = [a for a in base_args if a not in ("--control", "--dry-run")] + [cfg["mode"]]
    with open(DROPIN, "w", encoding="utf-8") as f:
        f.write(dropin(args))
    since = f"@{int(time.time())}"
    sh("systemctl", "daemon-reload")
    # the unit allows 3 starts in 10 minutes: starts just before (a boot, an installer, an earlier stage) must not refuse this one
    sh("systemctl", "reset-failed", UNIT, check=False)
    sh("systemctl", "restart", UNIT)
    for _ in range(30):
        log = sh("journalctl", "-u", UNIT, "--since", since, "-o", "cat", "--no-pager", check=False)
        if "TEST armed" in log:
            say("armed. From the daemon so far:")
            for line in log.splitlines():
                if "TEST" in line or "thermal actions:" in line:
                    say("  " + line)
            return
        if "TEST: not armed" in log:
            raise Refused("the daemon did not arm the test: see journalctl -u surface-powerd")
        time.sleep(1)
    raise Refused("the daemon did not report 'TEST armed' within 30 s: see journalctl -u surface-powerd")


def start_load(count: int) -> list:
    """Busy loops under the calling user's id, not as root."""
    who = {}
    if os.environ.get("SUDO_UID"):
        who = dict(user=int(os.environ["SUDO_UID"]), group=int(os.environ["SUDO_GID"]), extra_groups=[])
    return [subprocess.Popen([sys.executable, "-I", "-c", LOAD], **who) for _ in range(count)]


def stop(processes: list) -> None:
    for p in processes:
        p.kill()
    for p in processes:
        p.wait()
    processes.clear()


def watch(cfg: dict, load: list) -> str:
    asleep = boottime() - time.monotonic()
    while True:
        now_asleep = boottime() - time.monotonic()
        if now_asleep - asleep > 1:
            say(f"awake again after {now_asleep - asleep:.0f} s asleep")
            asleep = now_asleep
        if read(os.path.join(RUN_DIR, MARKER)) == cfg["id"]:
            return "the daemon has ended the test"
        if shutting_down():
            return "the system is going down"
        status = read_status()
        temps = skins(status)
        if temps:
            say(f"skin max {max(temps.values()):.1f} degC ({shown(temps)}), state {status['state']}, load {len(load)}")
            if max(temps.values()) >= ABORT_C:
                return f"ABORT: skin at {ABORT_C} degC and the test has not ended"
            if status["state"] == "emergency":
                return "ABORT: the daemon is in an emergency"
        if boottime() > cfg["deadline"] + 30:
            return "ABORT: time limit"
        if sh("systemctl", "is-active", UNIT, check=False) in ("failed", "inactive") and not shutting_down():
            return "ABORT: the daemon has stopped"
        time.sleep(5)


def cleanup() -> None:
    if shutting_down():
        say("the system is going down: nothing to undo, the reboot empties /run")
        return
    if os.path.exists(DROPIN):
        os.remove(DROPIN)
    try:
        os.rmdir(DROPIN_DIR)
    except OSError:
        pass                                     # absent, or someone else's drop-ins
    shutil.rmtree(TEST_DIR, ignore_errors=True)
    sh("systemctl", "daemon-reload", check=False)
    sh("systemctl", "reset-failed", UNIT, check=False)
    sh("systemctl", "restart", UNIT, check=False)
    time.sleep(10)
    status = read_status()
    say(f"normal service restored: {UNIT} {sh('systemctl', 'is-active', UNIT, check=False)}, state "
        f"{status['state'] if status else 'unknown'}")


def run_stage(args) -> int:
    stage = int(args.stage)
    spec = STAGES[stage]
    base_args = preflight(stage, args.temp)
    say(f"stage {stage}: {spec['text']}")
    say(f"threshold {args.temp} degC for 30 s, time limit {args.minutes} min, CPU load: {args.load} process(es)")
    if stage:
        say("SAVE YOUR WORK NOW and keep the machine on a table where you can see it.")
    if input(f"Type yes to start stage {stage}: ").strip() != "yes":
        say("not started")
        return 1
    cfg = dict(id=f"{stage}-{int(time.time())}", stage=stage, threshold_c=args.temp, deadline=boottime() + 60 * args.minutes,
               mode=spec["mode"], critical=spec["critical"], block=spec["block"], sleeps=spec["sleeps"])

    def interrupted(signum, _frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGHUP, interrupted)
    load, follow, result = [], None, "interrupted"
    try:
        setup(cfg, base_args)
        follow = subprocess.Popen(["journalctl", "-f", "-n", "0", "-o", "short", "-u", UNIT,
                                   "-u", "systemd-suspend.service", "-u", "systemd-hibernate.service"])
        os.sync()
        load.extend(start_load(args.load))
        result = watch(cfg, load)
        stop(load)
        say(result)
        if result == "the daemon has ended the test":
            say("load stopped; watching 30 s that nothing else is requested")
            time.sleep(30)
        elif result == "the system is going down":
            time.sleep(60)
    except KeyboardInterrupt:
        say("interrupted")
    finally:
        for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            signal.signal(s, signal.SIG_IGN)
        stop(load)
        if follow is not None:
            follow.kill()
        cleanup()
    return 1 if result.startswith(("ABORT", "interrupted")) else 0


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["wrapper"]:
        return wrapper(argv[1], argv[2:])
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("stage", choices=[str(s) for s in STAGES] + ["clean"])
    ap.add_argument("--temp", type=int, default=DEFAULT_C, help=f"threshold in degC, {MIN_C} - {MAX_C} (default {DEFAULT_C})")
    ap.add_argument("--minutes", type=int, default=MINUTES, help=f"time limit (default {MINUTES})")
    ap.add_argument("--load", type=int, default=os.cpu_count() or 1, help="CPU load processes, 0: heat it up yourself")
    args = ap.parse_args(argv)
    if not MIN_C <= args.temp <= MAX_C:
        ap.error(f"--temp must be {MIN_C} - {MAX_C}")
    if not 1 <= args.minutes <= 60:
        ap.error("--minutes must be 1 - 60")
    if os.geteuid() != 0:
        print("run as root (sudo)", file=sys.stderr)
        return 2
    try:
        if args.stage == "clean":
            cleanup()
            return 0
        return run_stage(args)
    except Refused as e:
        say(f"not done: {e}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
