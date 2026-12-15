"""Input adapters (spec inputs.md): read Linux sources and return values in blob units. None means invalid.

Every adapter takes `root` (default "/") so that tests can run on a fake sysfs tree.
"""
import errno
import glob
import os
import stat
import struct
from collections.abc import Callable, Iterable

from ..loader.model import ChannelRef

TEMP = "2E8B14C2-26D6-4119-A62E-9D108C4DDC2A"
SYSTEM = "2DD6960F-7CB9-4BB8-82BF-97FA5D8BD767"
POWER = "28B7BD85-B4CD-49F1-B02B-F84E5AA09889"
POSTURE = "8060B17F-2FFB-4139-82E6-8B4C60F48419"
LID = "5D0EE597-8C3D-4305-A812-05CDFAFB1C66"
STATE = "1FB53D4C-5BDE-4B4A-B3C4-C23F7872DA1F"   # power/state values; 41 = brightness (nits), 42 = brightness (%)
MS_NOTIFY = "DEF1AB69-2537-4018-A676-ED20162BCFDE"  # Modern Standby phase
SPT = "049E36F2-906D-47F2-ACA4-610552BFB1FA"        # power tracker items; 9 = USB source power
COMPOSITE = "87008365-EA3A-461C-B83D-6AC6E8DB2F8A"  # client-computed channels (ambient estimate, sensor states)
PLACEHOLDER = "99999999-9999-9999-9999-999999999999"

ZERO_C = 2731  # 0 °C in 0.1 K


def _read(path: str) -> str | None:
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return None


def _read_decimal(path: str) -> int:
    """Read an ASCII integer from sysfs without creating a text stream."""
    with open(path, "rb", buffering=0) as f:
        return int(f.read())


def _int(path: str) -> int | None:
    try:
        return _read_decimal(path)
    except (OSError, ValueError):
        return None


def mc_to_dk(millicelsius: int) -> float:
    """m°C (hwmon) -> 0.1 K (blob). Exact for the 0.1 K steps the EC reports."""
    return ZERO_C + millicelsius / 100


class Source:
    """Base class: `channels` lists what this adapter can provide; read() returns {channel: value | None}."""

    channels: set[ChannelRef] = set()

    def read(self, now_ms: int) -> dict[ChannelRef, float | None]:
        raise NotImplementedError


def _hwmon_dirs(root: str, name: str) -> list[str]:
    out = []
    for d in sorted(glob.glob(os.path.join(root, "sys/class/hwmon/hwmon*"))):
        if _read(os.path.join(d, "name")) == name:
            out.append(d)
    return out


# Channel base per SSAM target of a `surface_thermal` device (spec inputs 2): SAM (display part) 500 + iid, KIP (base) 600 + iid.
THERMAL_CHANNEL_BASE = {1: 500, 2: 600}


def _ssam_target(hwmon_dir: str) -> int | None:
    """SSAM target ID from the hwmon's device name (`01:03:<tid>:00:02`); None if there is no SSAM device link."""
    parts = os.path.basename(os.path.realpath(os.path.join(hwmon_dir, "device"))).split(":")
    if len(parts) == 5:
        try:
            return int(parts[2], 16)
        except ValueError:
            return None
    return None


def is_skin_channel(ref: ChannelRef) -> bool:
    """SAM skin temperatures 501-599 and, in a detachable base, 601-699."""
    return ref.guid == TEMP and 500 < ref.channel < 700


def is_base_channel(ref: ChannelRef) -> bool:
    """KIP (base) temperatures 601-699: they exist only while a detachable base is attached (Surface Book 3; the only blobs of the
    corpus that read them [C, 24.11.2026]). Their source can disappear and come back under another hwmon index (spec supervisor 4.1)."""
    return ref.guid == TEMP and 600 < ref.channel < 700


# Errors that mean "the device is gone" (absent), not "the read failed" (lost), spec supervisor 4.1.
GONE = (errno.ENOENT, errno.ENODEV, errno.ENXIO)
RELOOKUP_MS = 5000                     # a missing base source is looked for again at most this often
# How long a sensor that cannot be read keeps its last value (spec inputs 7.1). The emergency rule "core inputs lost" counts a
# held value as lost, so its 60 s end together with this.
SENSOR_HOLD_MS = 60000


def _device_id(hwmon_dir: str) -> str:
    return os.path.basename(os.path.realpath(os.path.join(hwmon_dir, "device")))


class HwmonTemperatures(Source):
    """SAM sensors 501-509 and KIP (base) sensors 601-699 from hwmon `surface_thermal` (temp<iid>_input),
    CPU package 102 from `coretemp`. Without an SSAM device link, a `surface_thermal` counts as SAM.

    The base sensors are looked up again when their device disappears or is missing (spec supervisor 4.1): at most every 5 s, with the
    name and the SSAM target of the device checked, because the kernel can give the re-created device another hwmon index and the old
    index to another device (7.3.6-1-surface: base thermal hwmon5 -> hwmon11, hwmon5 then a fan [M, 24.11.2026]).

    A sensor whose source is there but cannot be read keeps its last value for SENSOR_HOLD_MS and is listed in `held` meanwhile
    (spec inputs 7.1); after that it is invalid. A sensor whose source is gone (absent) is invalid at once.

    A reading outside the range of the blob's input line (`set_ranges`, FR-I2) counts as a failed read: it never reaches the engine
    and is never the value that is held (spec inputs 2, DH-5). The thermal actions ask at far lower temperatures than the top of the
    range (AC-R17), so a reading above it is a broken sensor, not a hot machine."""

    def __init__(self, root: str = "/"):
        self.root = root
        self.ranges: dict[ChannelRef, tuple[float, float]] = {}
        self.range_logged_ms: dict[ChannelRef, int] = {}
        self.range_bad: set[ChannelRef] = set()           # out of range at the last read, already logged
        self.lookups = 0
        self.paths, self.devices = self._resolve()
        self.channels = set(self.paths)
        self.wanted_base: set[ChannelRef] = set()
        self.absent_now: set[ChannelRef] = set()
        self.events: list[tuple[str, str]] = []
        self.next_lookup_ms = 0
        self.last: dict[ChannelRef, float] = {}            # last value read from each channel's present source
        self.failing_since: dict[ChannelRef, int] = {}
        self.held: set[ChannelRef] = set()                 # channels whose value of the last read() is a held one
        self.hold_logged_ms: dict[ChannelRef, int] = {}

    def set_ranges(self, ranges: dict[ChannelRef, tuple[float, float]]) -> None:
        """The validity range (min, max, in the unit of the blob, 0.1 K) of the input lines the blob reads (FR-I2)."""
        self.ranges = {r: (lo, hi) for r, (lo, hi) in ranges.items() if lo < hi}

    def _check_range(self, out: dict[ChannelRef, float | None], now_ms: int) -> None:
        """A reading outside the input line's range is a failed read (spec inputs 2): the hold rule 7.1 takes over, so it is neither
        used nor kept as the last value."""
        for ref, v in out.items():
            rng = self.ranges.get(ref)
            if v is None or rng is None:
                continue
            if rng[0] <= v <= rng[1]:
                self.range_bad.discard(ref)
                continue
            out[ref] = None
            # Once per episode, and not more than once a minute for a sensor that goes in and out of range.
            if ref not in self.range_bad and now_ms - self.range_logged_ms.get(ref, -SENSOR_HOLD_MS) >= SENSOR_HOLD_MS:
                self.range_bad.add(ref)
                self.range_logged_ms[ref] = now_ms
                self.events.append(("warning", f"input {ref} reads {(v - ZERO_C) / 10:.1f} °C, outside the blob's range "
                                               f"{(rng[0] - ZERO_C) / 10:.1f} … {(rng[1] - ZERO_C) / 10:.1f} °C: treated as a failed read "
                                               "(spec inputs 2)"))

    def reset_hold(self) -> None:
        """No value from before this point is held any more (resume)."""
        self.last.clear()
        self.failing_since.clear()
        self.held = set()
        self.range_bad.clear()

    def _forget(self, ref: ChannelRef) -> None:
        """The source of `ref` is gone: its last value says nothing about the next one."""
        self.last.pop(ref, None)
        self.failing_since.pop(ref, None)

    def _hold(self, out: dict[ChannelRef, float | None], now_ms: int) -> None:
        """Replace failed reads in `out` by the last value while the hold lasts (spec inputs 7.1)."""
        held = set()
        for ref, v in out.items():
            if v is not None:
                self.last[ref] = v
                self.failing_since.pop(ref, None)
                continue
            if ref in self.absent_now or ref not in self.last:
                continue
            since = self.failing_since.setdefault(ref, now_ms)
            if now_ms - since < SENSOR_HOLD_MS:
                out[ref] = self.last[ref]
                held.add(ref)
                # A sensor that fails every other second must not fill the journal.
                if now_ms - self.hold_logged_ms.get(ref, -SENSOR_HOLD_MS) >= SENSOR_HOLD_MS:
                    self.hold_logged_ms[ref] = now_ms
                    self.events.append(("warning", f"input {ref} cannot be read: holding its last value "
                                                   f"({(self.last[ref] - ZERO_C) / 10:.1f} °C) for up to {SENSOR_HOLD_MS // 1000} s "
                                                   "(spec inputs 7.1)"))
            else:
                self._forget(ref)
                self.events.append(("warning", f"input {ref} still cannot be read after {SENSOR_HOLD_MS // 1000} s: invalid now"))
        self.held = held

    def _resolve(self) -> tuple[dict[ChannelRef, str], dict[str, str]]:
        """All channels and, for the base, the hwmon directory -> device id it was found with."""
        self.lookups += 1
        paths, devices = {}, {}
        for d in _hwmon_dirs(self.root, "surface_thermal"):
            parts = _device_id(d).split(":")
            if len(parts) == 5 and parts[1] != "03":
                continue                        # an SSAM device of another category (01:05:… is a fan) under a reused index
            base = THERMAL_CHANNEL_BASE.get(_ssam_target(d) or 1)
            if base is None:
                continue                        # a target we do not know: not mapped
            for p in glob.glob(os.path.join(d, "temp*_input")):
                iid = int(os.path.basename(p)[4:-len("_input")])
                paths[ChannelRef(TEMP, base + iid)] = p
            if base == 600:
                devices[d] = _device_id(d)
        for d in _hwmon_dirs(self.root, "coretemp"):
            for lab in glob.glob(os.path.join(d, "temp*_label")):
                if _read(lab) == "Package id 0":
                    paths[ChannelRef(TEMP, 102)] = lab[:-len("_label")] + "_input"
        return paths, devices

    def may_provide(self, ref: ChannelRef) -> bool:
        """Base channels can appear later (the daemon started with the base detached)."""
        return is_base_channel(ref)

    def restrict(self, wanted: set[ChannelRef]) -> None:
        """Read only the channels the blob uses: each surface_thermal read is an EC request (~2 ms) [M]."""
        self.paths = {r: p for r, p in self.paths.items() if r in wanted}
        self.wanted_base = {r for r in wanted if is_base_channel(r)}
        self.absent_now = {r for r in self.wanted_base if r not in self.paths}

    def _drop_base(self, hwmon_dir: str | None = None) -> None:
        for r in [r for r, p in self.paths.items() if is_base_channel(r) and (hwmon_dir is None or os.path.dirname(p) == hwmon_dir)]:
            del self.paths[r]
        self.devices = {d: v for d, v in self.devices.items() if hwmon_dir is not None and d != hwmon_dir}

    def _relookup(self) -> None:
        paths, devices = self._resolve()
        self._drop_base()
        for r in self.wanted_base:
            if r in paths:
                self.paths[r] = paths[r]
        used = {os.path.dirname(p) for r, p in self.paths.items() if is_base_channel(r)}
        self.devices = {d: v for d, v in devices.items() if d in used}

    def read(self, now_ms):
        stale = False
        for d, dev in list(self.devices.items()):
            # Same index, other device: the base was taken off and the index given to another device.
            if _read(os.path.join(d, "name")) != "surface_thermal" or _device_id(d) != dev:
                for r in [r for r, p in self.paths.items() if is_base_channel(r) and os.path.dirname(p) == d]:
                    self._forget(r)
                self._drop_base(d)
                stale = True
        out = {}
        for ref, p in list(self.paths.items()):
            try:
                out[ref] = mc_to_dk(_read_decimal(p))
            except OSError as e:
                out[ref] = None
                if is_base_channel(ref) and e.errno in GONE:
                    del self.paths[ref]
                    self._forget(ref)
                    stale = True
            except ValueError:
                out[ref] = None
        missing = {r for r in self.wanted_base if r not in self.paths}
        if (stale or missing) and now_ms >= self.next_lookup_ms:
            self.next_lookup_ms = now_ms + RELOOKUP_MS
            self._relookup()
            for ref in missing | {r for r in self.wanted_base if r in self.paths and out.get(r) is None}:
                if ref in self.paths:
                    v = _int(self.paths[ref])
                    out[ref] = mc_to_dk(v) if v is not None else None
        absent = {r for r in self.wanted_base if r not in self.paths}
        for r in absent:
            out[r] = None
            self._forget(r)
        if absent != self.absent_now:
            gone, back = sorted(absent - self.absent_now), sorted(self.absent_now - absent)
            if gone:
                self.events.append(("notice", f"input {', '.join(map(str, gone))} absent: its source device is gone (base detached?); "
                                              "the blob runs on its block defaults, no emergency (spec supervisor 4.1)"))
            if back:
                where = sorted({os.path.basename(os.path.dirname(self.paths[r])) for r in back})
                self.events.append(("notice", f"input {', '.join(map(str, back))} back ({', '.join(where)})"))
            self.absent_now = absent
        self._check_range(out, now_ms)
        self._hold(out, now_ms)
        return out

    def drain_events(self) -> list[tuple[str, str]]:
        ev, self.events = self.events, []
        return ev


_MAINS: dict[str, str] = {}      # root -> the Mains supply's directory, found once (the glob runs twice per second otherwise)


def _ac_online(root: str) -> bool | None:
    d = _MAINS.get(root)
    if d is not None:
        v = _int(os.path.join(d, "online"))
        if v is not None:
            return v == 1
        del _MAINS[root]                                # gone (e.g. USB-C PD supply re-enumerated): search again
    for d in sorted(glob.glob(os.path.join(root, "sys/class/power_supply/*"))):
        if _read(os.path.join(d, "type")) == "Mains":
            v = _int(os.path.join(d, "online"))
            if v is not None:
                _MAINS[root] = d
                return v == 1
    return None


# platform_profile -> (slider state on AC, on battery); spec inputs 3.
SLIDER_MAP = {
    "low-power": (1, 7),
    "balanced": (1, 2),
    "balanced-performance": (3, 4),
    "performance": (5, 6),
}


def platform_profile(root: str) -> tuple[str | None, str]:
    """The platform profile and where it came from. `/sys/firmware/acpi/platform_profile` is the legacy attribute that the
    kernel keeps for the registered handlers (Fedora/Bazzite devices show only this one); else the first class device
    `/sys/class/platform-profile/*/profile`, a Surface one first."""
    legacy = os.path.join(root, "sys/firmware/acpi/platform_profile")
    v = _read(legacy)
    if v:
        return v, "/sys/firmware/acpi/platform_profile"
    cls = sorted(glob.glob(os.path.join(root, "sys/class/platform-profile/*")),
                 key=lambda d: ("surface" not in (_read(os.path.join(d, "name")) or ""), d))
    for d in cls:
        v = _read(os.path.join(d, "profile"))
        if v:
            return v, "/sys/class/platform-profile/" + os.path.basename(d)
    return None, ""


class SliderState(Source):
    """The slider state from the platform profile and the power source (spec inputs 3).

    Each of the two keeps its last good value for SENSOR_HOLD_MS when it cannot be read, or when the profile has a name without
    a slider state (spec inputs 7.2). They are held separately: while the profile is held, unplugging is still followed.
    `profile` and `ac` are the values in use, held ones included; `held` names the channel while one of them is held."""

    PARTS = {"profile": "the platform profile", "ac": "the power source"}

    def __init__(self, root: str = "/"):
        self.root = root
        self.ref = ChannelRef(SYSTEM, 1)
        self.channels = {self.ref}
        self.profile: str | None = None
        self.profile_source = ""
        self.ac: bool | None = None
        self.held: set[ChannelRef] = set()
        self.last: dict[str, object] = {}
        self.failing_since: dict[str, int] = {}
        self.hold_logged_ms: dict[str, int] = {}
        self.events: list[tuple[str, str]] = []

    def reset_hold(self) -> None:
        """No value from before this point is held any more (resume)."""
        self.last.clear()
        self.failing_since.clear()
        self.held = set()

    def _part(self, part: str, value, now_ms: int) -> tuple[object, bool]:
        """(the value in use, whether it is a held one)."""
        if value is not None:
            self.last[part] = value
            self.failing_since.pop(part, None)
            return value, False
        if part not in self.last:
            return None, False
        since = self.failing_since.setdefault(part, now_ms)
        what = self.PARTS[part]
        if now_ms - since < SENSOR_HOLD_MS:
            if now_ms - self.hold_logged_ms.get(part, -SENSOR_HOLD_MS) >= SENSOR_HOLD_MS:
                self.hold_logged_ms[part] = now_ms
                self.events.append(("warning", f"input {self.ref}: {what} cannot be read: holding its last value for up to "
                                               f"{SENSOR_HOLD_MS // 1000} s (spec inputs 7.2)"))
            return self.last[part], True
        del self.last[part]
        self.failing_since.pop(part, None)
        self.events.append(("warning", f"input {self.ref}: {what} still cannot be read after {SENSOR_HOLD_MS // 1000} s: "
                                       "invalid now"))
        return None, False

    def read(self, now_ms):
        profile, source = platform_profile(self.root)
        if profile not in SLIDER_MAP:
            profile = None
        self.profile, held_profile = self._part("profile", profile, now_ms)
        if not held_profile:
            self.profile_source = source
        self.ac, held_ac = self._part("ac", _ac_online(self.root), now_ms)
        valid = self.profile is not None and self.ac is not None
        self.held = {self.ref} if valid and (held_profile or held_ac) else set()
        if not valid:
            return {self.ref: None}
        pair = SLIDER_MAP[self.profile]
        return {self.ref: pair[0] if self.ac else pair[1]}

    def drain_events(self) -> list[tuple[str, str]]:
        out, self.events = self.events, []
        return out


class Batteries(Source):
    """Charge level (%) and discharge rate (mW) of battery 1 (BAT1, display part) and 2 (BAT2, base)."""

    def __init__(self, root: str = "/"):
        self.root = root
        self.bats = {1: "BAT1", 2: "BAT2"}
        self.channels = {ChannelRef(POWER, c) for c in (1, 10, 101, 110)}

    def read(self, now_ms):
        out = {}
        for n, name in self.bats.items():
            d = os.path.join(self.root, "sys/class/power_supply", name)
            base = 0 if n == 1 else 100
            out[ChannelRef(POWER, base + 1)] = _int(os.path.join(d, "capacity"))
            status = _read(os.path.join(d, "status"))
            if status is None:
                out[ChannelRef(POWER, base + 10)] = None
            elif status == "Discharging":
                uw = _int(os.path.join(d, "power_now"))
                out[ChannelRef(POWER, base + 10)] = uw / 1000 if uw is not None else None
            else:
                out[ChannelRef(POWER, base + 10)] = 0  # [H] 0 while charging or full
        return out


DTX_PATH = "/dev/surface/dtx"
SDTX_IOCTL_GET_DEVICE_MODE = (2 << 30) | (2 << 16) | (0xA5 << 8) | 0x2A  # _IOR(0xa5, 0x2a, __u16) [H]
EVIOCGSW = (2 << 30) | (8 << 16) | (ord("E") << 8) | 0x1B  # linux/input.h, 8-byte switch bitmap


def dtx_device_mode() -> int | None:
    """0 tablet, 1 laptop, 2 studio; None if surface_dtx is not available."""
    import fcntl
    try:
        fd = os.open(DTX_PATH, os.O_RDONLY)
    except OSError:
        return None
    try:
        buf = bytearray(2)
        fcntl.ioctl(fd, SDTX_IOCTL_GET_DEVICE_MODE, buf)
        return struct.unpack("<H", buf)[0]
    except OSError:
        return None
    finally:
        os.close(fd)


def _lid_switch_events(root: str) -> list[str]:
    """The sysfs directories of the input devices named `Lid Switch` (the kernel's ACPI button driver)."""
    events = glob.glob(os.path.join(root, "sys/class/input/event*"))
    return [p for p in events if _read(os.path.join(p, "device/name")) == "Lid Switch"]


def _open_lid_switch(root: str) -> int | None:
    """Open only the ACPI Lid Switch input device, with no keyboard/event-stream reads."""
    candidates = _lid_switch_events(root)
    if len(candidates) != 1:
        return None
    event = candidates[0]
    switches = (_read(os.path.join(event, "device/capabilities/sw")) or "").split()
    try:
        if not switches or not int(switches[-1], 16) & 1:          # SW_LID is bit zero
            return None
        fd = os.open(os.path.join(root, "dev/input", os.path.basename(event)), os.O_RDONLY | os.O_NONBLOCK)
    except (OSError, ValueError):
        return None
    try:
        info = os.fstat(fd)
        if stat.S_ISCHR(info.st_mode) and _read(os.path.join(event, "dev")) == (
            f"{os.major(info.st_rdev)}:{os.minor(info.st_rdev)}"
        ):
            return fd
    except OSError:
        pass
    os.close(fd)
    return None


def _lid_switch_open(fd: int) -> bool:
    import fcntl
    bits = bytearray(8)
    fcntl.ioctl(fd, EVIOCGSW, bits, True)
    return not bool(bits[0] & 1)                          # SW_LID set means closed


def _acpi_lid_open(root: str) -> bool | None:
    for p in sorted(glob.glob(os.path.join(root, "proc/acpi/button/lid/*/state"))):
        text = _read(p) or ""
        if "open" in text:
            return True
        if "closed" in text:
            return False
    return None


def lid_report(root: str = "/") -> str:
    """One line for the report: the lid switch input device against ACPI, both read once (spec inputs 4)."""
    words = {True: "open", False: "closed", None: "no state"}
    acpi = _acpi_lid_open(root)
    found = len(_lid_switch_events(root))
    if found != 1:
        return f"lid switch: {found} input devices named `Lid Switch`; the daemon reads ACPI ({words[acpi]})"
    state = None
    fd = _open_lid_switch(root)
    if fd is not None:
        try:
            state = _lid_switch_open(fd)
        except OSError:
            pass
        finally:
            os.close(fd)
    if state is None:
        return f"lid switch: input device found but not read (needs root and SW_LID); ACPI reads {words[acpi]}"
    if acpi is None:
        return f"lid switch: reads {words[state]}; ACPI has no state"
    return f"lid switch: reads {words[state]}, ACPI reads {words[acpi]}: {'agree' if state == acpi else 'DISAGREE'}"


class Posture(Source):
    """Posture 1-5 from the dtx device mode and the lid (spec inputs 4), and the lid state (1 open, 2 closed)."""

    MAP = {1: (1, 2), 2: (5, 4), 0: (3, 3), None: (1, 2)}  # mode -> (lid open, lid closed)
    ACPI_CHECK_MS = 10000

    def __init__(self, root: str = "/", dtx_mode: Callable[[], int | None] = dtx_device_mode, *,
                 lid_evdev: bool = False):
        self.root = root
        self.dtx_mode = dtx_mode
        self.posture, self.lid = ChannelRef(POSTURE, 1), ChannelRef(LID, 1)
        self.channels = {self.posture, self.lid}
        self.lid_evdev = lid_evdev
        self.lid_fd = None
        self.next_acpi_ms = 0

    def close(self) -> None:
        if self.lid_fd is not None:
            os.close(self.lid_fd)
            self.lid_fd = None
        self.next_acpi_ms = 0

    def _switch_lid(self, now_ms: int) -> bool | None:
        """The kernel lid switch, checked against ACPI at start, after resume and every 10 s (spec inputs 4)."""
        check_acpi = now_ms >= self.next_acpi_ms
        if check_acpi and self.lid_fd is None:
            self.lid_fd = _open_lid_switch(self.root)
        state = None
        if self.lid_fd is not None:
            try:
                state = _lid_switch_open(self.lid_fd)
            except OSError:
                self.close()
                check_acpi = True
        if not check_acpi and state is not None:
            return state
        acpi = _acpi_lid_open(self.root)
        if acpi is not None and state is not None and acpi != state:
            self.close()
        if check_acpi:
            self.next_acpi_ms = now_ms + self.ACPI_CHECK_MS
        return acpi if acpi is not None else state

    def read(self, now_ms):
        lid = self._switch_lid(now_ms) if self.lid_evdev else _acpi_lid_open(self.root)
        mode = self.dtx_mode()
        pair = self.MAP.get(mode, self.MAP[None])
        lid_closed = lid is False
        return {self.posture: pair[1] if lid_closed else pair[0],
                self.lid: None if lid is None else (1 if lid else 2)}


# --- platform power data from the EC (spec inputs 6) ---

SSAM_CDEV = "/dev/surface/aggregator"


def sam_present(root: str = "/") -> bool:
    """True on a SAM machine: the SSAM controller registered its bus (the hub, registry and clients hang on it)."""
    return os.path.isdir(os.path.join(root, "sys/bus/surface_aggregator/devices"))


def cdev_hint(outputs: int, inputs: int) -> str | None:
    """One line for the report and the daemon log: what root and the debug device would add."""
    if not outputs and not inputs:
        return None
    return (f"run as root with surface_aggregator_cdev loaded: {outputs} more output{'s' if outputs != 1 else ''} and "
            f"{inputs} EC input{'s' if inputs != 1 else ''} become available")


class CdevTransport:
    """Requests through the SSAM debug character device. Interim (NFR-11): needs root and surface_aggregator_cdev."""

    def __init__(self, path: str = SSAM_CDEV):
        self.path = path

    def available(self) -> bool:
        """False if the device node is missing (module surface_aggregator_cdev not loaded)."""
        return os.path.exists(self.path)

    def request(self, tid: int, cid: int, iid: int = 1) -> bytes | None:
        import ctypes
        import fcntl

        class Buf(ctypes.Structure):
            _pack_ = 1
            _fields_ = [("data", ctypes.c_uint64), ("length", ctypes.c_uint16), ("pad", ctypes.c_uint8 * 6)]

        class Req(ctypes.Structure):
            _pack_ = 1
            _fields_ = [("tc", ctypes.c_uint8), ("tid", ctypes.c_uint8), ("cid", ctypes.c_uint8), ("iid", ctypes.c_uint8),
                        ("flags", ctypes.c_uint16), ("status", ctypes.c_int16), ("payload", Buf), ("response", Buf)]

        ioctl_request = (3 << 30) | (ctypes.sizeof(Req) << 16) | (0xA5 << 8) | 1
        try:
            fd = os.open(self.path, os.O_RDWR)
        except OSError:
            return None
        try:
            buf = ctypes.create_string_buffer(64)
            r = Req(tc=0x02, tid=tid, cid=cid, iid=iid, flags=1)  # target category BAT, response expected
            r.response.data = ctypes.addressof(buf)
            r.response.length = 64
            fcntl.ioctl(fd, ioctl_request, r)
            if r.status != 0:
                return None
            return buf.raw[:r.response.length]
        except OSError:
            return None
        finally:
            os.close(fd)

    # --- generic requests (fan and charging outputs, adapters/fan.py) ---

    def can_write(self) -> bool:
        """True if this process may open the device node for writing (root, module loaded)."""
        return os.path.exists(self.path) and os.access(self.path, os.W_OK)

    def needs_root(self) -> bool:
        """The node exists, but this user may not open it."""
        return os.path.exists(self.path) and not os.access(self.path, os.W_OK) and os.geteuid() != 0

    def _call(self, tc: int, tid: int, cid: int, iid: int, payload: bytes, want_response: bool,
              capacity: int = 64) -> bytes | None:
        """One request. Returns the answer (b"" without one), or None on any error or a non-zero status."""
        import ctypes
        import fcntl

        class Buf(ctypes.Structure):
            _pack_ = 1
            _fields_ = [("data", ctypes.c_uint64), ("length", ctypes.c_uint16), ("pad", ctypes.c_uint8 * 6)]

        class Req(ctypes.Structure):
            _pack_ = 1
            _fields_ = [("tc", ctypes.c_uint8), ("tid", ctypes.c_uint8), ("cid", ctypes.c_uint8), ("iid", ctypes.c_uint8),
                        ("flags", ctypes.c_uint16), ("status", ctypes.c_int16), ("payload", Buf), ("response", Buf)]

        ioctl_request = (3 << 30) | (ctypes.sizeof(Req) << 16) | (0xA5 << 8) | 1
        try:
            fd = os.open(self.path, os.O_RDWR)
        except OSError:
            return None
        try:
            out = ctypes.create_string_buffer(capacity)
            data = ctypes.create_string_buffer(bytes(payload), max(1, len(payload)))
            r = Req(tc=tc, tid=tid, cid=cid, iid=iid, flags=1 if want_response else 0)   # flags 0: write, no response
            r.payload.data = ctypes.addressof(data)
            r.payload.length = len(payload)
            if want_response:
                r.response.data = ctypes.addressof(out)
                r.response.length = capacity
            fcntl.ioctl(fd, ioctl_request, r)
            if r.status != 0:
                return None
            return out.raw[:r.response.length] if want_response else b""
        except OSError:
            return None
        finally:
            os.close(fd)

    def send(self, tc: int, cid: int, iid: int, payload: bytes, tid: int = 1) -> bool:
        """A write request without a response (flags 0). True if the EC acknowledged the frame on the transport; that does
        not show that the EC knows the command."""
        return self._call(tc, tid, cid, iid, payload, False) is not None

    def read(self, tc: int, cid: int, iid: int = 1, tid: int = 1, capacity: int = 64) -> bytes | None:
        """A read request with a response, for any target category. `capacity`: the longest answer that is accepted."""
        return self._call(tc, tid, cid, iid, b"", True, capacity)


class RequestGate:
    """Consecutive failures per EC request. A command the EC does not know times out on every request (kernel#195 review),
    so after FAIL_LIMIT failures in a row it is not sent again until reset() (resume)."""

    FAIL_LIMIT = 3

    def __init__(self):
        self.fails: dict[str, int] = {}

    def open(self, key: str) -> bool:
        return self.fails.get(key, 0) < self.FAIL_LIMIT

    def record(self, key: str, ok: bool) -> bool:
        """Note one outcome. True if this failure closed the gate."""
        if ok:
            self.fails[key] = 0
            return False
        self.fails[key] = self.fails.get(key, 0) + 1
        return self.fails[key] == self.FAIL_LIMIT

    def reset(self) -> None:
        self.fails.clear()


def ask(transport, gate: RequestGate, key: str, what: str, log, tid: int, cid: int, min_len: int = 1) -> bytes | None:
    """One EC request through the gate. None without an answer (also while the gate is closed, or the device node is
    missing, which the daemon reports once at start)."""
    available = getattr(transport, "available", None)
    if (available is not None and not available()) or not gate.open(key):
        return None
    data = transport.request(tid, cid)
    if data is not None and len(data) >= min_len:
        gate.record(key, True)
        return data
    if gate.record(key, False) and log:
        log("warning", f"{what}: no answer {gate.FAIL_LIMIT} times in a row; the command is not sent again until the next "
                       "resume and its inputs stay invalid")
    return None


class _DptfAttributes:
    """Keep battery attribute descriptors across reads of the same sysfs directory."""

    def __init__(self, directory: str, attributes: tuple[str, ...]):
        self.directory = directory
        self.paths = tuple(os.path.join(directory, attr) for attr in attributes)
        self.fds: dict[str, int] = {}
        self.generation = None

    def close(self) -> None:
        for fd in self.fds.values():
            os.close(fd)
        self.fds.clear()
        self.generation = None

    def _generation(self):
        try:
            info = os.stat(self.directory)
        except OSError:
            return None
        return info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns

    def _read(self, path: str) -> int | None:
        try:
            fd = self.fds.get(path)
            if fd is None:
                fd = self.fds[path] = os.open(path, os.O_RDONLY)
            data = os.pread(fd, 64, 0)
        except OSError:
            fd = self.fds.pop(path, None)
            if fd is not None:
                os.close(fd)
            return _int(path)
        try:
            return int(data) if len(data) < 64 else _int(path)
        except ValueError:
            return None

    def read(self) -> tuple[int | None, ...]:
        generation = self._generation()
        if generation != self.generation:
            self.close()
            self.generation = generation
        if generation is None:
            return (None,) * len(self.paths)
        values = tuple(self._read(path) for path in self.paths)
        if self._generation() != generation:
            self.close()
            return tuple(_int(path) for path in self.paths)
        return values


class PlatformPower(Source):
    """`0x53` fields of SAM (battery 1) and KIP (battery 2) and the PSU size (spec inputs 6).

    Preferred source: the kernel attributes `power_supply/BAT<n>/dptf/*` (surface_battery) and
    `power_supply/ADP1/dptf/adapter_rating_mw` (surface_charger); older kernels name the groups `dptf_battery` and
    `dptf_power`, which are read as well. The kernel updates the battery values on the EC
    event, so they are read on every call; the rating costs an EC request per read and is read on source changes and
    every 60 s. Without these attributes, the values are requested through the SSAM debug
    device (interim, NFR-11): at start, on AC changes and every 60 s. The two paths can be mixed per battery.

    The base battery (`BAT2`) exists only while the base is attached. Without its power supply it is not asked and its
    channels are invalid; when it is back it is asked at the next read (spec inputs 6).
    """

    REFRESH_MS = 60000
    ADAPTER_RETRY_MS = 5000          # an adapter rating of 0 on AC is asked again after this long, three times
    ADAPTER_RETRIES = 3
    # (offset in the 0x53 answer, struct format, kernel attribute, channel offset within the battery's block)
    FIELDS = ((1, "<I", "max_platform_power_mw", 2), (5, "<I", "max_steady_state_power_mw", 3),
              (9, "<H", "high_freq_impedance_mohm", 4), (11, "<H", "no_load_voltage_mv", 5),
              (17, "<I", "rest_of_platform_power_mw", 6), (13, "<I", "available_input_power_mw", 8))
    BATTERIES = ((1, "BAT1", 0), (2, "BAT2", 100))      # (SSAM target, power_supply name, channel base)
    ARTG = ChannelRef(POWER, 7)
    BASE_BATTERY = (2, "BAT2", 100)      # leaves with the detachable base (Surface Book)
    BATTERY_GROUPS = ("dptf", "dptf_battery")       # new kernel name first; the old one is on installed systems
    ADAPTER_GROUPS = ("dptf", "dptf_power")

    def __init__(self, root: str = "/", transport=None, *, dptf_fds: bool = False):
        self.root = root
        self.transport = transport if transport is not None else CdevTransport(os.path.join(root, SSAM_CDEV.lstrip("/")))
        self.channels = {ChannelRef(POWER, base + f[3]) for *_, base in self.BATTERIES for f in self.FIELDS} | {self.ARTG}
        self.values: dict[ChannelRef, float | None] = {ref: None for ref in self.channels}
        self.wanted: set[ChannelRef] | None = None
        self.gate = RequestGate()
        self.log = None                                  # set by the daemon: log(priority, text)
        self.answers: dict[int, bytes | None] = {}       # last 0x53 answer per SSAM target (report)
        self.artg_raw: int | None = None                 # last answer to the adapter rating request, as sent (report)
        self.zero_tries = 0
        self.retry_soon = False
        self.next_ms: int | None = None
        self.artg_next_ms: int | None = None
        self.ac: bool | None = None
        self.base_attached = True
        self.ok = False
        self.dptf_fds = dptf_fds
        self.dptf_attributes: dict[str, _DptfAttributes] = {}

    def close(self) -> None:
        for group in self.dptf_attributes.values():
            group.close()
        self.dptf_attributes.clear()

    def restrict(self, wanted: set[ChannelRef]) -> None:
        """Ask the EC only for what the blob reads: a battery or command the device does not have times out."""
        self.wanted = set(wanted)

    def _batteries(self):
        return [b for b in self.BATTERIES
                if self.wanted is None or any(ChannelRef(POWER, b[2] + f[3]) in self.wanted for f in self.FIELDS)]

    def _want_artg(self) -> bool:
        return self.wanted is None or self.ARTG in self.wanted

    def _psy(self, *parts: str) -> str:
        return os.path.join(self.root, "sys/class/power_supply", *parts)

    def _attached(self, name: str) -> bool:
        return name != self.BASE_BATTERY[1] or os.path.isdir(self._psy(name))

    def _present_batteries(self):
        """The batteries the blob reads that are there now: a detached base battery is never asked."""
        return [b for b in self._batteries() if self._attached(b[1])]

    def _sysfs_battery(self, name: str) -> str | None:
        for group in self.BATTERY_GROUPS:
            d = self._psy(name, group)
            if os.path.isdir(d):
                return d
        return None

    def _sysfs_artg(self) -> str | None:
        for group in self.ADAPTER_GROUPS:
            p = self._psy("ADP1", group, "adapter_rating_mw")
            if os.path.exists(p):
                return p
        return None

    @property
    def needs_cdev(self) -> bool:
        """True if any value still has to come through the SSAM debug device."""
        return ((self._want_artg() and self._sysfs_artg() is None)
                or any(self._sysfs_battery(n) is None for _, n, _ in self._present_batteries()))

    def cdev_channels(self) -> set[ChannelRef]:
        """The channels that come only through the debug device (no kernel attribute for them)."""
        out = {ChannelRef(POWER, base + f[3]) for _, n, base in self._present_batteries() if self._sysfs_battery(n) is None
               for f in self.FIELDS}
        if self._want_artg() and self._sysfs_artg() is None:
            out.add(self.ARTG)
        return out

    def _adapter(self, v: int | None, ac: bool | None) -> int | None:
        """The adapter rating. 0 means "no adapter" and is valid on battery (the blob reads exactly 0 there). On AC it
        cannot be true: the EC does not know the rating yet [H], so it counts as unknown and is asked again soon."""
        if v == 0 and ac is True:
            self.zero_tries += 1
            self.retry_soon = self.zero_tries <= self.ADAPTER_RETRIES
            if self.zero_tries == self.ADAPTER_RETRIES + 1 and self.log:
                self.log("warning", "adapter rating reads 0 mW while on AC; treated as unknown (input invalid), asked again "
                                    "every 60 s")
            return None
        self.zero_tries = 0
        return v

    def _read_sysfs(self, now_ms: int, ac: bool | None, directories: dict[str, str | None] | None = None) -> None:
        before = tuple(self.values[ChannelRef(POWER, base + 8)] for *_, base in self.BATTERIES)
        for _, name, base in self.BATTERIES:
            d = self._sysfs_battery(name) if directories is None else directories[name]
            if directories is not None:
                group = self.dptf_attributes.get(name)
                if d is not None:
                    if group is None:
                        attrs = tuple(f[2] for f in self.FIELDS)
                        group = self.dptf_attributes[name] = _DptfAttributes(d, attrs)
                    for field, value in zip(self.FIELDS, group.read()):
                        self.values[ChannelRef(POWER, base + field[3])] = value
            elif d:
                for *_, attr, ch in self.FIELDS:
                    self.values[ChannelRef(POWER, base + ch)] = _int(os.path.join(d, attr))
        p = self._sysfs_artg()
        if not p:
            return
        # Every read of adapter_rating_mw is an EC request, while the battery values are cached by the driver and updated
        # on the EC event. So the rating is read again only when the power source changes (AC online, or the available
        # input power of a battery moves) and otherwise every 60 s.
        after = tuple(self.values[ChannelRef(POWER, base + 8)] for *_, base in self.BATTERIES)
        if self.artg_next_ms is None or now_ms >= self.artg_next_ms or ac != self.ac or after != before:
            self.retry_soon = False
            self.values[self.ARTG] = self._adapter(_int(p), ac)            # ENODATA (no rating known) reads as None
            self.artg_next_ms = now_ms + (self.ADAPTER_RETRY_MS if self.retry_soon else self.REFRESH_MS)

    def refresh(self, ac: bool | None = None) -> None:
        """Requests through the debug device for everything the kernel does not provide and the blob reads."""
        self.retry_soon = False
        for tid, name, base in self._present_batteries():
            if self._sysfs_battery(name):
                continue
            data = ask(self.transport, self.gate, f"0x53/{tid}", f"EC request 0x53 (battery target {tid})", self.log,
                       tid, 0x53, 21)
            self.answers[tid] = data
            for off, fmt, _, ch in self.FIELDS:
                self.values[ChannelRef(POWER, base + ch)] = struct.unpack_from(fmt, data, off)[0] if data else None
        if self._want_artg() and not self._sysfs_artg():
            artg = ask(self.transport, self.gate, "0x0f", "EC request 0x0f (adapter rating)", self.log, 1, 0x0F, 4)
            raw = struct.unpack_from("<I", artg, 0)[0] if artg else None
            self.artg_raw = raw
            self.values[self.ARTG] = None if raw in (None, 0x80000000) else self._adapter(raw, ac)
        self.ok = self.values[ChannelRef(POWER, 8)] is not None

    def request_refresh(self) -> None:
        """Force a refresh at the next read, e.g. after resume. A command that stopped answering is tried again once."""
        self.close()
        self.next_ms = None
        self.artg_next_ms = None
        self.zero_tries = 0
        self.gate.reset()

    def _follow_base(self) -> None:
        """Drop the values of a detached base battery; ask it again at once when it is back. Requests that failed while it
        went away do not count against it."""
        tid, name, base = self.BASE_BATTERY
        attached = self._attached(name)
        if not attached:
            for *_, ch in self.FIELDS:
                self.values[ChannelRef(POWER, base + ch)] = None
            self.answers.pop(tid, None)
        elif not self.base_attached:
            self.gate.fails.pop(f"0x53/{tid}", None)
            self.next_ms = None
        self.base_attached = attached

    def read(self, now_ms):
        ac = _ac_online(self.root)
        if ac != self.ac:
            self.zero_tries = 0
        self._follow_base()
        directories = None
        if self.dptf_fds:
            directories = {name: self._sysfs_battery(name) for _, name, _ in self.BATTERIES}
            for _, name, base in self.BATTERIES:
                group = self.dptf_attributes.get(name)
                if group is None or group.directory == directories[name]:
                    continue
                self.dptf_attributes.pop(name).close()
                if directories[name] is None:
                    # Invalidate the old kernel readings before any debug-device fallback supplies new ones.
                    for field in self.FIELDS:
                        self.values[ChannelRef(POWER, base + field[3])] = None
                    self.next_ms = None
        if self.needs_cdev and (self.next_ms is None or now_ms >= self.next_ms or ac != self.ac):
            self.refresh(ac)
            self.next_ms = now_ms + (self.ADAPTER_RETRY_MS if self.retry_soon else self.REFRESH_MS)
        self._read_sysfs(now_ms, ac, directories)
        self.ac = ac
        self.ok = self.values[ChannelRef(POWER, 8)] is not None
        return dict(self.values)


# --- inputs of the newer blobs (spec inputs 8) ---

def _backlight(root: str) -> str | None:
    """The panel backlight: `firmware` before `platform` before `raw`, as the desktop tools pick it."""
    dirs = sorted(glob.glob(os.path.join(root, "sys/class/backlight/*")))
    order = {"firmware": 0, "platform": 1, "raw": 2}
    dirs.sort(key=lambda d: order.get(_read(os.path.join(d, "type")) or "", 3))
    return dirs[0] if dirs else None


class DisplayBrightness(Source):
    """`I_DISP_PERCENT1`: brightness setting of the panel in percent, 0-100 (spec inputs 8.1)."""

    def __init__(self, root: str = "/"):
        self.dir = _backlight(root)
        self.ref = ChannelRef(STATE, 42)
        self.channels = {self.ref} if self.dir else set()

    def read(self, now_ms):
        b = _int(os.path.join(self.dir, "brightness"))
        m = _int(os.path.join(self.dir, "max_brightness"))
        return {self.ref: round(100 * b / m) if b is not None and m else None}


INTERNAL_CONNECTORS = ("eDP", "LVDS", "DSI")
SURFACE_DOCK_IDS = {("045e", "0900"), ("045e", "0857"), ("045e", "09a9")}


def _connectors(root: str) -> list[tuple[str, str]]:
    """(connector type, connector dir) for every DRM connector, e.g. ("DP", ".../card1-DP-1")."""
    out = []
    for d in sorted(glob.glob(os.path.join(root, "sys/class/drm/card[0-9]*-*"))):
        name = os.path.basename(d).split("-", 1)[1]
        out.append((name.rsplit("-", 1)[0], d))
    return out


def _runtime_pm(dev: str) -> tuple[str, str] | None:
    """(power/control, power/runtime_status) of the nearest ancestor of `dev` that has runtime PM."""
    d = os.path.realpath(dev)
    while d not in ("/", ""):
        status = _read(os.path.join(d, "power/runtime_status"))
        if status is not None and status != "unsupported":
            return _read(os.path.join(d, "power/control")) or "", status
        d = os.path.dirname(d)
    return None


class PlatformEvents(Source):
    """Channels the Windows Surface service reports (spec inputs 8.2): external display (2), camera in use (3),
    number of Surface Dock hubs (9)."""

    def __init__(self, root: str = "/"):
        self.root = root
        self.ext, self.camera, self.dock = (ChannelRef(POSTURE, c) for c in (2, 3, 9))
        self.channels = {self.camera, self.dock}
        if os.path.isdir(os.path.join(root, "sys/class/drm")):
            self.channels.add(self.ext)

    def external_display(self) -> int:
        return int(any(t not in INTERNAL_CONNECTORS and _read(os.path.join(d, "status")) == "connected"
                       for t, d in _connectors(self.root)))

    def _video_nodes_open(self) -> set[str]:
        """Names of the video nodes some process has open (needs root to see every process)."""
        nodes = set()
        for fd in glob.glob(os.path.join(self.root, "proc/[0-9]*/fd/*")):
            try:
                target = os.readlink(fd)
            except OSError:
                continue
            if target.startswith("/dev/video"):
                nodes.add(target[len("/dev/"):])
        return nodes

    def camera_in_use(self) -> int:
        nodes = sorted(glob.glob(os.path.join(self.root, "sys/class/video4linux/video*")))
        opened = None
        for n in nodes:
            pm = _runtime_pm(os.path.join(n, "device"))
            if pm and pm[0] == "auto":
                if pm[1] == "active":
                    return 1
                continue
            if opened is None:                           # runtime PM tells nothing: look for an open node
                opened = self._video_nodes_open()
            if os.path.basename(n) in opened:
                return 1
        return 0

    def docks(self) -> int:
        n = 0
        for d in glob.glob(os.path.join(self.root, "sys/bus/usb/devices/*")):
            ids = (_read(os.path.join(d, "idVendor")), _read(os.path.join(d, "idProduct")))
            n += ids in SURFACE_DOCK_IDS
        return n

    def read(self, now_ms):
        out = {self.camera: self.camera_in_use(), self.dock: self.docks()}
        if self.ext in self.channels:
            out[self.ext] = self.external_display()
        return out


class BatteryCurrent(Source):
    """`I_BCDR1_I`: current of battery 1 in mA, positive while discharging, negative otherwise (spec inputs 8.3)."""

    def __init__(self, root: str = "/"):
        self.dir = os.path.join(root, "sys/class/power_supply/BAT1")
        self.ref = ChannelRef(POWER, 12)
        self.channels = {self.ref} if os.path.isdir(self.dir) else set()

    def read(self, now_ms):
        status = _read(os.path.join(self.dir, "status"))
        ua = _int(os.path.join(self.dir, "current_now"))
        if ua is None:
            uw, uv = _int(os.path.join(self.dir, "power_now")), _int(os.path.join(self.dir, "voltage_now"))
            ua = uw / uv * 1e6 if uw is not None and uv else None
        if status is None or ua is None:
            return {self.ref: None}
        ma = abs(ua) / 1000
        return {self.ref: round(ma) if status == "Discharging" else -round(ma)}


class BatteryEcState(Source):
    """`I_BDR_EWMA1_LVL` (13) and `I_BAT1_MAX_CHARGE` (16): one-byte SAM battery queries 0x1A and 0x69
    (spec inputs 8.4). Interim through the SSAM debug device, like the 0x53 data."""

    REFRESH_MS = 10000
    QUERIES = ((13, 0x1A), (16, 0x69))

    def __init__(self, root: str = "/", transport=None):
        self.transport = transport if transport is not None else CdevTransport(os.path.join(root, SSAM_CDEV.lstrip("/")))
        available = getattr(self.transport, "available", None)
        ok = available() if available else True
        self.channels = {ChannelRef(POWER, ch) for ch, _ in self.QUERIES} if ok else set()
        self.queries = self.QUERIES
        self.values: dict[ChannelRef, float | None] = {ref: None for ref in self.channels}
        self.next_ms: int | None = None
        self.gate = RequestGate()
        self.log = None                                  # set by the daemon: log(priority, text)

    def restrict(self, wanted: set[ChannelRef]) -> None:
        """Send only the queries whose channel the blob reads (0x69 on a device whose blob never reads it would time out)."""
        self.queries = tuple(q for q in self.QUERIES if ChannelRef(POWER, q[0]) in wanted)
        self.values = {ChannelRef(POWER, ch): None for ch, _ in self.queries if ChannelRef(POWER, ch) in self.channels}

    def request_refresh(self) -> None:
        self.next_ms = None
        self.gate.reset()

    def read(self, now_ms):
        if self.next_ms is None or now_ms >= self.next_ms:
            for ch, cid in self.queries:
                data = ask(self.transport, self.gate, f"0x{cid:02x}", f"EC request 0x{cid:02x} (battery state {ch})", self.log,
                           1, cid)
                self.values[ChannelRef(POWER, ch)] = data[0] if data else None
            self.next_ms = now_ms + self.REFRESH_MS
        return dict(self.values)


class StandbyPhase(Source):
    """`I_MS_NOTIFY`: constant 4 (normal) while the daemon runs (spec inputs 8.5). Windows leaves 4 only on Modern
    Standby notifications while the user counts as present; idle display-off comes after "not present", and the
    sleep phases (2, 3, 5) happen while the daemon is suspended."""

    def __init__(self, root: str = "/"):
        self.ref = ChannelRef(MS_NOTIFY, 100)
        self.channels = {self.ref}

    def read(self, now_ms):
        return {self.ref: 4}


class DgpuOnBattery(Source):
    """`1FB53D4C/31` (Laptop Studio dGPU blobs): 1 on battery, 0 on AC, as the Windows GPU power controller reports
    the AC/DC power source (spec inputs 8.7).

    When the power source cannot be read it keeps its last good value for SENSOR_HOLD_MS, like the power-source part of the slider
    state (spec inputs 7.1, 7.2, plan B25): a USB-C supply that re-enumerates must not make the blob fall back to its invalid-input
    result at once. `held` names the channel meanwhile; nothing is held before a first good value or after a resume."""

    def __init__(self, root: str = "/"):
        self.root = root
        self.ref = ChannelRef(STATE, 31)
        self.channels = {self.ref}
        self.held: set[ChannelRef] = set()
        self.last: int | None = None
        self.failing_since: int | None = None
        self.hold_logged_ms: int | None = None
        self.events: list[tuple[str, str]] = []

    def reset_hold(self) -> None:
        """No value from before this point is held any more (resume)."""
        self.last = self.failing_since = None
        self.held = set()

    def read(self, now_ms):
        ac = _ac_online(self.root)
        self.held = set()
        if ac is not None:
            self.last, self.failing_since = int(not ac), None
            return {self.ref: self.last}
        if self.last is None:
            return {self.ref: None}
        if self.failing_since is None:
            self.failing_since = now_ms
        if now_ms - self.failing_since < SENSOR_HOLD_MS:
            if self.hold_logged_ms is None or now_ms - self.hold_logged_ms >= SENSOR_HOLD_MS:
                self.hold_logged_ms = now_ms
                self.events.append(("warning", f"input {self.ref}: the power source cannot be read: holding its last value for up "
                                               f"to {SENSOR_HOLD_MS // 1000} s (spec inputs 7.2)"))
            self.held = {self.ref}
            return {self.ref: self.last}
        self.last = self.failing_since = None
        self.events.append(("warning", f"input {self.ref}: the power source still cannot be read after {SENSOR_HOLD_MS // 1000} s: "
                                       "invalid now"))
        return {self.ref: None}

    def drain_events(self) -> list[tuple[str, str]]:
        out, self.events = self.events, []
        return out


class ProximitySensor(Source):
    """`87008365/113` (Pro 9 Intel, Laptop 5): state of the Windows proximity-envelope custom sensor. 0 = no valid
    reading, which is what Windows sends without the sensor; Linux has no driver for it (spec inputs 8.8)."""

    def __init__(self, root: str = "/"):
        self.ref = ChannelRef(COMPOSITE, 113)
        self.channels = {self.ref}

    def read(self, now_ms):
        return {self.ref: 0}


class CpuTempAverage(Source):
    """`87008365/112` (I_CPU_TEMP_AVG): the Windows SoC client reads the package thermal status (MSR 0x1B1, bits 22:16) [C] once per
    request, without averaging [C], and converts it with TjMax. Linux `coretemp` "Package id 0" reads the same register
    (deviation DV-7, spec inputs 8.11). The blob only uses it to raise the fan noise floor above ~71 C."""

    def __init__(self, root: str = "/"):
        self.ref = ChannelRef(COMPOSITE, 112)
        self.path = None
        for d in _hwmon_dirs(root, "coretemp"):
            for lab in glob.glob(os.path.join(d, "temp*_label")):
                if _read(lab) == "Package id 0":
                    self.path = lab[:-len("_label")] + "_input"
        self.channels = {self.ref} if self.path else set()

    def read(self, now_ms):
        v = _int(self.path) if self.path else None
        return {self.ref: mc_to_dk(v) if v is not None else None}


class XboxController(Source):
    """`87008365/5` (Laptop Studio 2): 1 while an Xbox controller is connected, else 0. Windows reports "controller
    active (Xbox connection)" through the SMF client; a joystick input device from Microsoft (vendor 045e) or one
    named "Xbox" counts here (spec inputs 8.9) [H: the exact Windows criterion]."""

    def __init__(self, root: str = "/"):
        self.root = root
        self.ref = ChannelRef(COMPOSITE, 5)
        self.channels = {self.ref}

    def read(self, now_ms):
        for d in glob.glob(os.path.join(self.root, "sys/class/input/input*")):
            if not glob.glob(os.path.join(d, "js*")):
                continue                                    # not a joystick
            name = _read(os.path.join(d, "name")) or ""
            if _read(os.path.join(d, "id/vendor")) == "045e" or "xbox" in name.lower():
                return {self.ref: 1}
        return {self.ref: 0}


class DgpuSensors(Source):
    """dGPU power `1FB53D4C/3` (mW) and temperature `2E8B14C2/101` (0.1 K) of the Laptop Studio (spec inputs 8.10).
    Windows gets both from the NVIDIA driver. Here they come from NVML through the idle gate (spec dgpu-standin-service 4):
    a runtime-suspended GPU reads as 0 W with an invalid temperature, a pause keeps the last sample, a missing GPU is
    invalid."""

    def __init__(self, root: str = "/", nvml_factory=None, gate=None):
        from . import gpu
        self.pci = gpu.find_nvidia_gpu(root)
        self.gate = gate or gpu.GpuGate(root, self.pci, nvml_factory or gpu.Nvml)
        self.power, self.temp = ChannelRef(STATE, 3), ChannelRef(TEMP, 101)
        self.channels = {self.power, self.temp} if self.pci else set()
        self.values: dict[ChannelRef, float | None] = {self.power: None, self.temp: None}
        self.gate.want_temp = True

    def restrict(self, wanted: set[ChannelRef]) -> None:
        self.gate.want_temp = self.temp in wanted

    def read(self, now_ms):
        state = self.gate.poll(now_ms)
        if state == "asleep":
            self.values = {self.power: 0, self.temp: None}
        elif state == "gone" or (state == "sampling" and self.gate.sample is None):
            self.values = {self.power: None, self.temp: None}
        elif state == "sampling":
            t = self.gate.temp_c
            self.values = {self.power: self.gate.sample.power_w * 1000, self.temp: None if t is None else ZERO_C + 10 * t}
        return dict(self.values)


# Current a Type-C source offers without PD, per power_operation_mode (USB 3 default: 900 mA).
TYPEC_MODE_MA = {"default": 900, "1.5A": 1500, "3.0A": 3000}


class UsbSourcePower(Source):
    """`I_USB_SOURCE_PWR`: upper bound of the power this device supplies through its USB-C ports, mW
    (spec inputs 8.6). Windows measures it; Linux only knows what each port offers."""

    def __init__(self, root: str = "/"):
        self.root = root
        self.ref = ChannelRef(SPT, 9)
        self.channels = {self.ref} if os.path.isdir(os.path.join(root, "sys/class/typec")) else set()

    def _pd_max_mw(self, port: str) -> int | None:
        best = None
        for pdo in glob.glob(os.path.join(port, "usb_power_delivery/source-capabilities/*:fixed_supply")):
            mv, ma = _int(os.path.join(pdo, "voltage")), _int(os.path.join(pdo, "maximum_current"))
            if mv is not None and ma is not None:
                best = max(best or 0, mv * ma // 1000)
        return best

    def read(self, now_ms):
        total = 0
        for port in sorted(glob.glob(os.path.join(self.root, "sys/class/typec/port[0-9]*"))):
            name = os.path.basename(port)
            if "-" in name or not os.path.isdir(os.path.join(self.root, "sys/class/typec", f"{name}-partner")):
                continue
            if "[source]" not in (_read(os.path.join(port, "power_role")) or ""):
                continue
            mode = _read(os.path.join(port, "power_operation_mode")) or ""
            mw = self._pd_max_mw(port) if mode == "usb_power_delivery" else None
            total += mw if mw is not None else 5 * TYPEC_MODE_MA.get(mode, 3000)
        return {self.ref: total}


def default_sources(root: str = "/") -> list[Source]:
    return [HwmonTemperatures(root), SliderState(root), Batteries(root), Posture(root), PlatformPower(root),
            DisplayBrightness(root), PlatformEvents(root), BatteryCurrent(root), BatteryEcState(root),
            StandbyPhase(root), UsbSourcePower(root), DgpuOnBattery(root), ProximitySensor(root),
            XboxController(root), DgpuSensors(root)]


class InputReader:
    """Collects all sources for the channels a blob reads. Channels nobody provides are reported once and stay invalid."""

    def __init__(self, wanted: Iterable[ChannelRef], sources: list[Source],
                 ranges: dict[ChannelRef, tuple[float, float]] | None = None):
        self.wanted = set(wanted)
        self.sources = sources
        provided = set().union(*(s.channels for s in sources)) if sources else set()
        later = {r for r in self.wanted - provided if any(getattr(s, "may_provide", lambda _r: False)(r) for s in sources)}
        self.unavailable = sorted(r for r in self.wanted - provided - later if r.guid != PLACEHOLDER)
        for s in sources:
            if hasattr(s, "restrict"):
                s.restrict(self.wanted)
            if ranges and hasattr(s, "set_ranges"):
                s.set_ranges(ranges)

    @property
    def absent(self) -> set[ChannelRef]:
        """Channels whose source device is not present now (spec supervisor 4.1); they are invalid, but not lost."""
        return set().union(*(getattr(s, "absent_now", set()) for s in self.sources)) & self.wanted

    @property
    def held(self) -> set[ChannelRef]:
        """Channels whose last value is held because their sensor cannot be read (spec inputs 7.1). The engine gets the held
        value; the supervisor counts them as lost."""
        return set().union(*(getattr(s, "held", set()) for s in self.sources)) & self.wanted

    def reset_hold(self) -> None:
        for s in self.sources:
            if hasattr(s, "reset_hold"):
                s.reset_hold()

    def drain_events(self) -> list[tuple[str, str]]:
        out = []
        for s in self.sources:
            if hasattr(s, "drain_events"):
                out += s.drain_events()
        return out

    def read(self, now_ms: int) -> dict[ChannelRef, float | None]:
        out: dict[ChannelRef, float | None] = {r: None for r in self.wanted}
        for s in self.sources:
            if not (s.channels & self.wanted):
                continue
            for ref, v in s.read(now_ms).items():
                if ref in self.wanted:
                    out[ref] = v
        return out
