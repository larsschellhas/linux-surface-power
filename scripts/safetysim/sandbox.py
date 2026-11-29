"""The simulation must not reach the machine it runs on.

The daemon under test would call `systemctl poweroff` for a critical request, open the SAM debug device and write powercap files.
Every such path is redirected to fakes; this guard is the second line: a Python audit hook that stops the run on anything else.
It raises a BaseException, so no `except OSError` or `except Exception` in the code under test can swallow it."""
import os
import subprocess
import sys

FORBIDDEN_EVENTS = frozenset({
    "subprocess.Popen", "os.system", "os.exec", "os.posix_spawn", "os.spawn", "os.fork", "os.forkpty", "pty.spawn",
    "os.kill", "os.killpg", "fcntl.ioctl", "socket.connect", "socket.bind", "socket.sendto", "socket.sendmsg",
    "ctypes.dlopen",
})
FORBIDDEN_TREES = ("/sys", "/dev", "/proc", "/run", "/etc", "/var", "/boot", "/usr/local")
# events whose first argument is a path that is changed
CHANGING = {"os.remove": (0,), "os.rmdir": (0,), "os.mkdir": (0,), "os.truncate": (0,), "os.chmod": (0,), "os.chown": (0,),
            "os.rename": (0, 1), "os.symlink": (1,), "os.link": (1,), "shutil.rmtree": (0,)}
DIR_FD_ARG = {"os.remove": 1, "os.rmdir": 1, "os.mkdir": 2}


class SandboxViolation(BaseException):
    pass


def _under(path: str, trees) -> bool:
    return any(path == t or path.startswith(t + os.sep) for t in trees)


def install(writable: list[str]) -> None:
    """From now on: no processes, sockets, ioctls or libraries; nothing opened below the system trees; writes only below
    `writable`. Cannot be removed again in this process."""
    allowed = tuple(os.path.realpath(w) for w in writable)

    def check_change(path, what):
        if isinstance(path, int):
            return
        p = os.path.abspath(os.fsdecode(path))
        if not _under(p, allowed):
            raise SandboxViolation(f"{what} outside the sandbox: {p}")

    def hook(event, args):
        if event in FORBIDDEN_EVENTS:
            raise SandboxViolation(f"{event} {args[:2]!r}")
        if event == "open":
            path, mode, flags = args[0], args[1], args[2]
            if isinstance(path, int):
                return
            p = os.path.abspath(os.fsdecode(path))
            if _under(p, FORBIDDEN_TREES) and not _under(p, allowed):
                raise SandboxViolation(f"open of a system path: {p}")
            writes = (isinstance(mode, str) and any(c in mode for c in "wax+")) or bool(
                isinstance(flags, int) and flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND))
            if writes:
                check_change(path, "write")
        elif event in CHANGING:
            fd_at = DIR_FD_ARG.get(event)
            if fd_at is not None and len(args) > fd_at and args[fd_at] not in (-1, None):
                return          # relative to an open directory (shutil.rmtree): its own event has checked the tree
            for i in CHANGING[event]:
                check_change(args[i], event)

    os.environ.pop("NOTIFY_SOCKET", None)
    sys.addaudithook(hook)


def self_test() -> None:
    """Fails loudly if the guard does not hold: nothing here may succeed."""
    probes = {
        "a process": lambda: subprocess.run(["/bin/true"], check=False),
        "os.system": lambda: os.system("true"),
        "reading /proc": lambda: open("/proc/version").close(),
        "writing /sys": lambda: open("/sys/class/powercap/safety-sim-probe", "w").close(),
    }
    for name, probe in probes.items():
        try:
            probe()
        except SandboxViolation:
            continue
        except OSError as e:
            raise RuntimeError(f"sandbox self-test: {name} reached the system ({e})") from e
        raise RuntimeError(f"sandbox self-test: {name} was not stopped")
