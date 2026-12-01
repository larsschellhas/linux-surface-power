"""Thermal actions (spec outputs 7): hibernate and shutdown requests, from the blob or from the daemon's backstop.

On Windows the Surface thermal-policy driver passes `O_HOT` (110DF2A4/1) and `O_CRT` (110DF2A4/2) to the thermal zone `TPOL`; at 2
Windows hibernates or shuts down (docs/research/10-outputs.md). Here a request that holds for CONFIRM_MS starts the matching systemd
action. `systemctl` returns as soon as the job is queued (systemctl(1)), so its exit code does not say that anything happened: what
counts is that the system sleeps or goes down. While the request holds and the system goes on running, the next, stronger command of
the chain follows. The chain starts again after a sleep that really happened, or once the request has been gone for REARM_MS.
The daemon arms the actions only in control mode; otherwise they are logged.
"""
import subprocess
from collections.abc import Callable

from ..loader.model import ChannelRef

THERMAL = "110DF2A4-5995-473C-92FD-3CAC40EE2E6C"
HOT = ChannelRef(THERMAL, 1)
CRT = ChannelRef(THERMAL, 2)
CONFIRM_MS = 5000        # one evaluation of the 5000 ms instance [D]
ACTIVE = 2               # the value at which the Windows driver sets the policy flag [C]
# Time the daemon may go on running after a command before it counts as without effect [D]. Time asleep does not count (the clock
# stands still). A normal shutdown stops the daemon long before its limit.
VERIFY_MS = {HOT: 30000, CRT: 60000}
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


def _run(cmd: list[str]) -> bool:
    try:
        return subprocess.run(cmd, check=False, timeout=TIMEOUT_S).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


class _Request:
    def __init__(self):
        self.since: int | None = None        # the request has held since
        self.gone: int | None = None         # the request has been gone since
        self.level = 0                       # index into the command chain
        self.tried: int | None = None        # when the command of this level was started
        self.accepted = False
        self.warned = False                  # unarmed: said once per episode

    def restart(self) -> None:
        self.level, self.tried, self.accepted, self.warned = 0, None, False, False


class ThermalActions:
    channels = frozenset({HOT, CRT})

    def __init__(self, runner: Callable[[list[str]], bool] = _run):
        self.runner = runner
        self.requests = {HOT: _Request(), CRT: _Request()}
        self.last: str | None = None

    def slept(self) -> None:
        """The system has really been asleep: what was started has worked. A request that still holds is confirmed anew."""
        for r in self.requests.values():
            r.restart()
            r.since = r.gone = None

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
            chain = COMMANDS[ref]
            if r.tried is not None:
                waited = now_ms - r.tried
                if r.accepted:
                    if waited < VERIFY_MS[ref]:
                        continue
                    events.append(("crit", f"{' '.join(chain[r.level])} had no effect: the system still runs after "
                                           f"{waited / 1000:.0f} s and the request holds"))
                elif r.level == len(chain) - 1 and waited < VERIFY_MS[ref]:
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
                "last_action": self.last}
