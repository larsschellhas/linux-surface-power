"""Thermal actions (spec outputs 7): hibernate and shutdown requests, from the blob or from the daemon's backstop.

On Windows the Surface thermal-policy driver passes `O_HOT` (110DF2A4/1) and `O_CRT` (110DF2A4/2) to the thermal zone `TPOL`; at 2
Windows hibernates or shuts down (docs/research/10-outputs.md). Here a request that holds for CONFIRM_MS starts the matching systemd
action. `systemctl` returns as soon as the job is queued (systemctl(1)), so its exit code does not say that anything happened: what
counts is that the system sleeps or goes down. While the request holds and the system goes on running, the next, stronger command of
the chain follows. Each command is tried once for as long as the heat lasts: after a sleep, or what looked like one, the next
command follows if the request still holds. The chain starts again only once the request has been gone for REARM_MS.
Where hibernation is not set up, the chain of a hot request starts with suspend (hibernation_set_up).
The daemon arms the actions only in control mode; otherwise they are logged.
"""
import os
import subprocess
from collections.abc import Callable

from ..loader.model import ChannelRef

THERMAL = "110DF2A4-5995-473C-92FD-3CAC40EE2E6C"
HOT = ChannelRef(THERMAL, 1)
CRT = ChannelRef(THERMAL, 2)
CONFIRM_MS = 5000        # one evaluation of the 5000 ms instance [D]
ACTIVE = 2               # the value at which the Windows driver sets the policy flag [C]
# Time the daemon may go on running after an accepted command before it counts as without effect [D]. Time asleep does not count
# (the clock stands still). A sleep may start late: logind lets programs delay it (InhibitDelayMaxSec, 30 s on the SB3, where
# GNOME used all of it in 5 of 8 suspends and the daemon heard of the sleep after 30.1 s [M, 01.12.2026]), then the sleep hook and
# the freezing of tasks follow. With 30 s a power-off would have raced the pending suspend. A normal shutdown stops the daemon
# before its limit.
VERIFY_MS = {HOT: 90000, CRT: 60000}
# A refused last command surely has no effect: it is tried again after this.
RETRY_MS = {HOT: 30000, CRT: 60000}
REARM_MS = 60000         # a request gone for this long starts from the beginning again [D]
TIMEOUT_S = 10           # one systemctl call; well below the unit's watchdog of 30 s

_POWEROFF = ["systemctl", "poweroff", "--check-inhibitors=no"]
_FORCE = ["systemctl", "poweroff", "--force"]                      # skips the unit stop jobs, still unmounts (systemctl(1))
COMMANDS = {
    CRT: [_POWEROFF, _FORCE],
    # suspend where hibernation is not set up or does not work; power off where the system does not sleep at all [D]
    HOT: [["systemctl", "hibernate", "--check-inhibitors=no"], ["systemctl", "suspend", "--check-inhibitors=no"], _POWEROFF, _FORCE],
}
WHAT = {CRT: "power off (critical temperature)", HOT: "hibernate (hot)"}


# The unit's notify socket and watchdog are the daemon's alone. systemd's own tools send `EXIT_STATUS=` to NOTIFY_SOCKET when they exit
# (systemctl and busctl of systemd 255 [M, SB3, 05.12.2026]), which systemd logs as "Got notification message from PID …, but reception
# only permitted for main PID" (NotifyAccess=main). So no child gets these variables.
_NOT_FOR_CHILDREN = ("NOTIFY_SOCKET", "WATCHDOG_USEC", "WATCHDOG_PID")


def child_env() -> dict[str, str]:
    """The daemon's environment without its notify socket and watchdog, for every command it starts."""
    return {k: v for k, v in os.environ.items() if k not in _NOT_FOR_CHILDREN}


def _run(cmd: list[str]) -> bool:
    try:
        return subprocess.run(cmd, check=False, timeout=TIMEOUT_S, env=child_env()).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def not_run(cmd: list[str]) -> bool:
    """Starts nothing and reports the command as refused."""
    return False


def runner_for(root: str) -> Callable[[list[str]], bool]:
    """Real commands only for the daemon of the real machine. On any other root (tests, simulation) the sensors are made up: a
    hibernate or shutdown asked for there must never reach the system the code runs on (seen 01.12.2026: unit tests suspended it)."""
    return _run if root == "/" else not_run


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def hibernation_set_up(root: str, run_dir: str) -> bool:
    """Whether the boot set up the way back from a hibernation: a resume device the kernel knows (`/sys/power/resume`, written by
    the initramfs where one is configured) or `resume=` on the command line. logind's CanHibernate says yes without it (SB3), and
    an image written then is not read again. The answer is taken at the first start of the daemon in a boot and kept in the run
    directory: `systemctl hibernate` writes the resume device itself, so after one attempt the file says nothing any more
    [M, SB3, 01.12.2026]. A wrong "no" only means that a hot machine is suspended instead."""
    note = os.path.join(run_dir, "hibernation-at-boot")
    known = _read(note)
    if known in ("yes", "no"):
        return known == "yes"
    options = _read(os.path.join(root, "proc/cmdline")).split()
    ready = (_read(os.path.join(root, "sys/power/resume")) not in ("", "0:0")
             or any(o.startswith("resume=") for o in options)) and "noresume" not in options
    try:
        with open(note, "w", encoding="utf-8") as f:
            f.write("yes" if ready else "no")
    except OSError:
        pass
    return ready


class _Request:
    def __init__(self):
        self.since: int | None = None        # the request has held since
        self.gone: int | None = None         # the request has been gone since
        self.level = 0                       # index into the command chain
        self.tried: int | None = None        # when the command of this level was started
        self.accepted = False
        self.spent = False                   # a sleep, or an attempt at one, came after the command: it had its turn
        self.warned = False                  # unarmed: said once per episode

    def restart(self) -> None:
        self.level, self.tried, self.accepted, self.spent, self.warned = 0, None, False, False, False


class ThermalActions:
    channels = frozenset({HOT, CRT})

    def __init__(self, runner: Callable[[list[str]], bool] = _run, hibernate: bool = True):
        self.runner = runner
        self.hibernate = hibernate
        self.chains = {ref: [c for c in chain if hibernate or c[1] != "hibernate"] for ref, chain in COMMANDS.items()}
        self.requests = {HOT: _Request(), CRT: _Request()}
        self.last: str | None = None

    def slept(self) -> None:
        """The clock that counts sleep has run ahead: the system slept, or tried to. A hibernation that fails to write its image
        looks the same [M, SB3, 01.12.2026], so nothing is taken to have worked: a request that still holds is confirmed anew,
        and then the next command follows."""
        for r in self.requests.values():
            r.since = r.gone = None
            r.warned = False
            r.spent = r.tried is not None

    def step(self, now_ms: int, values: dict[ChannelRef, float], armed: bool,
             why: dict[ChannelRef, str] | None = None) -> list[tuple[str, str]]:
        """Called every cycle with the engine outputs. `why` names the source of a request that is not the blob's.
        At most one command per request and cycle. Returns (priority, message) pairs to log."""
        events = []
        critical = False
        for ref in (CRT, HOT):                      # critical first: no hibernate on the way to a shutdown
            r = self.requests[ref]
            v = values.get(ref)
            if v is None or round(v) != ACTIVE:
                r.since = None
                if r.gone is None:
                    r.gone = now_ms
                if now_ms - r.gone >= REARM_MS:
                    r.restart()
                continue
            r.gone = None
            if r.since is None:
                r.since = now_ms
            if now_ms - r.since < CONFIRM_MS:
                continue
            if ref == CRT:
                critical = True
            elif critical:
                continue
            source = (why or {}).get(ref, "blob")
            if not armed:
                if not r.warned:
                    r.warned = True
                    events.append(("warning", f"{source} requests {WHAT[ref]}; not armed outside control mode"))
                continue
            chain = self.chains[ref]
            if r.tried is not None:
                waited = now_ms - r.tried
                if r.spent:
                    r.spent = False
                    events.append(("crit", f"the request still holds after a sleep or an attempt at one since "
                                           f"'{' '.join(chain[r.level])}'"))
                elif r.accepted:
                    if waited < VERIFY_MS[ref]:
                        continue
                    events.append(("crit", f"{' '.join(chain[r.level])} had no effect: the system still runs after "
                                           f"{waited / 1000:.0f} s and the request holds"))
                elif r.level == len(chain) - 1 and waited < RETRY_MS[ref]:
                    continue                        # the last command was refused: try it again later, not every second
                r.level = min(r.level + 1, len(chain) - 1)
            cmd = chain[r.level]
            r.tried, r.accepted = now_ms, self.runner(cmd)
            if r.accepted:
                self.last = " ".join(cmd)
                events.append(("crit", f"{source} requests {WHAT[ref]}: {' '.join(cmd)}"))
            else:
                events.append(("crit", f"{source} requests {WHAT[ref]}, but {' '.join(cmd)} failed"))
        return events

    def status(self) -> dict:
        return {"hot_active": self.requests[HOT].since is not None, "critical_active": self.requests[CRT].since is not None,
                "last_action": self.last, "hibernate": self.hibernate}
