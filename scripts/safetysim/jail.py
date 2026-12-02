"""The kernel's barrier for interpreters on which the Python guard (sandbox.py) does not hold: bubblewrap.

The guard relies on the interpreter reporting every access as an audit event. PyPy reports only some of them (01.12.2026, PyPy
8.0.1: not os.system, os.fork, os.kill, os.remove, os.mkdir, ioctl or loading a library) and reports other flags for opening a
file, so that the guard even refuses reads. There the suite runs inside a bubblewrap jail instead: the whole file system read-only
except what is named, an empty /run (no D-Bus, no systemd socket), a /dev without the machine's devices, a RAM disk of its own
for the fake machine, no network and an own process namespace. What the jail forbids does not depend on the interpreter."""
import errno
import os
import platform
import shutil
import sys

MARK = "SAFETY_SIM_JAIL"


class JailError(Exception):
    pass


def needed() -> bool:
    return platform.python_implementation() != "CPython"


def command(script: str, argv: list[str], writable: list[str]) -> list[str]:
    """The bwrap call that runs `script` with `argv` under this interpreter; `writable` are the only paths that stay writable."""
    tool = shutil.which("bwrap")
    if tool is None:
        raise JailError(f"{platform.python_implementation()} runs this suite only inside bubblewrap, and bwrap is not installed")
    cmd = [tool, "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/run", "--tmpfs", "/dev/shm"]
    for path in writable:
        path = os.path.realpath(path)
        cmd += ["--bind", path, path]
    cmd += ["--unshare-all", "--die-with-parent", "--setenv", MARK, "1",
            "--setenv", "DBUS_SYSTEM_BUS_ADDRESS", "unix:path=/nonexistent", "--unsetenv", "NOTIFY_SOCKET",
            "--", sys.executable, "-I", os.path.abspath(script), *argv]
    return cmd


def enter(script: str, argv: list[str], writable: list[str]) -> None:
    """Replace this process by the same call inside the jail."""
    cmd = command(script, argv, writable)
    sys.stdout.flush()
    sys.stderr.flush()
    os.execv(cmd[0], cmd)


def verify(repo: str) -> None:
    """Fails unless the kernel's barrier really stands. The mark in the environment alone proves nothing."""
    for path in (os.path.join(repo, ".jail-probe"), os.path.expanduser("~/.jail-probe")):
        try:
            with open(path, "w"):
                pass
        except OSError as e:
            if e.errno == errno.EROFS:
                continue
            raise JailError(f"jail: writing {path} fails for another reason than a read-only file system: {e}") from e
        os.remove(path)
        raise JailError(f"jail: {path} can be written")
    if os.listdir("/run"):
        raise JailError("jail: /run is not empty")
    for name in os.listdir("/dev"):
        if name.startswith(("surface", "nvidia", "cpu", "mem", "kmsg", "nvme", "sd", "input", "rtc")):
            raise JailError(f"jail: /dev/{name} is there")
    with open("/proc/net/dev", encoding="ascii") as f:
        interfaces = [line.split(":")[0].strip() for line in f.readlines()[2:]]
    if [i for i in interfaces if i != "lo"]:
        raise JailError(f"jail: network interfaces {interfaces}")
