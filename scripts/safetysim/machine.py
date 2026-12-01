"""A fake Surface for one profile and blob, built on the unit tests' fake sysfs. Everything the daemon can read or write is a
file below the fake root or one of the two fake transports.

The firmware values are those of the Pro 10 and Pro 9 tester reports of 27.-28.11.2026; every other device gets the Pro 9's [H]."""
import os
import struct

from fakesys import FakeSys

from surface_power.adapters import inputs as inp

from .model import dk, nominal

ZONE = "sys/class/powercap/intel-rapl:0"
PSYS = "sys/class/powercap/intel-rapl:1"
CPUFREQ = "sys/devices/system/cpu/cpufreq"
FIRMWARE = {          # W: MSR PL1, PL2, PL4; psys PL1, PL2; PL3; MMIO PL1, PL2
    "surface-pro-10.toml": (35, 64, 86, 48, 72, 95, 28, 35),
    "other": (35, 60, 121, 52, 52, 65, 30, 60),
}


class FanTransport:
    """The SAM debug device of the fan, PROCHOT and offset requests."""

    def __init__(self):
        self.sent = []

    def can_write(self):
        return True

    def needs_root(self):
        return False

    def available(self):
        return True

    def send(self, tc, cid, iid, payload, tid=1):
        self.sent.append((tc, cid, iid, bytes(payload)))
        return True

    def read(self, tc, cid, iid=1, tid=1, capacity=64):
        return None


class EcTransport:
    """The EC requests for battery states without a kernel attribute (0x1A level, 0x69 max charge)."""

    def __init__(self):
        self.lost: set[int] = set()

    def available(self):
        return True

    def request(self, tid, cid, iid=1):
        return None if cid in self.lost else {0x1A: bytes([20]), 0x69: bytes([0])}.get(cid)


class Machine:
    def __init__(self, device, blob_refs, resume: str = "259:2"):
        self.device, self.refs = device, set(blob_refs)
        self.ec = EcTransport()
        self.fs = fs = FakeSys()
        fs.write("sys/power/resume", resume)         # a resume device: hibernation is set up ("0:0": it is not)
        p = device.profile
        fs.write("sys/class/dmi/id/product_name", p.product or "Surface")
        fs.write("sys/class/dmi/id/product_sku", p.sku[0] if p.sku else "Surface_sim")
        vendor = {"amd": "AuthenticAMD", "intel": "GenuineIntel"}.get(device.platform, "Qualcomm")
        fs.write("proc/cpuinfo", f"vendor_id\t: {vendor}")
        values = FIRMWARE.get(p.file, FIRMWARE["other"])
        pl1, pl2, pl4, s1, s2, pl3, m1, m2 = (v * 1_000_000 for v in values)
        for i, uw in enumerate((pl1, pl2, pl4)):
            fs.write(f"{ZONE}/constraint_{i}_power_limit_uw", uw)
        fs.write(f"{ZONE}/constraint_1_time_window_us", 2440)
        for i, uw in enumerate((s1, s2)):
            fs.write(f"{PSYS}/constraint_{i}_power_limit_uw", uw)
        fs.add_msr({0x615: 0x8000 | pl3 // 125000})
        if device.platform == "intel":
            fs.add_mmio_zone("module", enabled=1, pl1_uw=m1, pl2_uw=m2)
        fs.add_cpufreq(policies=((0, "0-3"), (4, "4-7"), (8, "8-11")))
        fs.add_i915()
        for i in range(1, 13):
            fs.write(f"sys/class/hwmon/hwmon2/temp{i}_input", 35000)
            fs.write(f"sys/class/hwmon/hwmon2/temp{i}_label", f"I_RTS{i}")
        if any(r.guid == inp.TEMP and 600 < r.channel < 700 for r in self.refs):
            fs.add_base_sensors(35.0)
        for bat in ("BAT1", "BAT2"):
            d = f"sys/class/power_supply/{bat}"
            fs.write(f"{d}/current_now", 0)
            fs.write(f"{d}/voltage_now", 8000000)
        os.makedirs(fs.path("sys/bus/surface_aggregator/devices"), exist_ok=True)
        fs.link("sys/bus/surface_aggregator/drivers/surface_platform_profile/01:03:01:00:01",
                "sys/devices/platform/01:03:01:00:01")
        fs.write("sys/class/drm/card0-eDP-1/status", "connected")
        fs.write("sys/class/backlight/intel_backlight/type", "raw")
        fs.write("sys/class/backlight/intel_backlight/max_brightness", 100)
        fs.write("sys/class/backlight/intel_backlight/brightness", 50)
        os.makedirs(fs.path("sys/class/typec"), exist_ok=True)
        self.ac = True
        self.power(True)
        self.slider(5)
        self.temperatures(35.0)

    # --- what a scenario changes ---
    def temperatures(self, celsius: float, wiggle: int = 0) -> None:
        mc = int(celsius * 1000) + 100 * wiggle
        for hw in ("hwmon2", "hwmon10"):
            for i in range(1, 13):
                path = self.fs.path(f"sys/class/hwmon/{hw}/temp{i}_input")
                if os.path.isfile(path):
                    self.fs.write(f"sys/class/hwmon/{hw}/temp{i}_input", mc)
        if not os.path.isdir(self.fs.path("sys/class/hwmon/hwmon8/temp1_input")):       # a lost sensor stays lost
            self.fs.write("sys/class/hwmon/hwmon8/temp1_input", max(mc, 50000))

    def sensor_file(self, ref) -> str:
        if ref.channel == 102:
            return "sys/class/hwmon/hwmon8/temp1_input"
        hw, i = ("hwmon10", ref.channel - 600) if ref.channel > 600 else ("hwmon2", ref.channel - 500)
        return f"sys/class/hwmon/{hw}/temp{i}_input"

    def break_read(self, rel: str) -> None:
        p = self.fs.path(rel)
        os.remove(p)
        os.makedirs(p)

    def mend(self, rel: str, value) -> None:
        os.rmdir(self.fs.path(rel))
        self.fs.write(rel, value)

    def slider(self, state: int) -> None:
        """The slider states Linux can produce (spec inputs 3): 1, 3, 5, 7 on AC, 2, 4, 6 on battery (7 also there)."""
        profile = {1: "balanced", 2: "balanced", 3: "balanced-performance", 4: "balanced-performance", 5: "performance",
                   6: "performance", 7: "low-power"}[state]
        if state in (2, 4, 6, 7):
            self.power(False)
        else:
            self.power(True)
        self.fs.write("sys/firmware/acpi/platform_profile", profile)

    def power(self, ac: bool, psu_mw: int = 65000, ec: bool = True) -> None:
        self.ac = ac
        fs = self.fs
        fs.write("sys/class/power_supply/ADP1/online", int(ac))
        for bat, base in (("BAT1", 0), ("BAT2", 100)):
            d = f"sys/class/power_supply/{bat}"
            fs.write(f"{d}/status", "Charging" if ac else "Discharging")
            fs.write(f"{d}/capacity", 75)
            fs.write(f"{d}/power_now", 0 if ac else 15_000_000)
            fs.write(f"{d}/current_now", 2_000_000 if ac else 1_500_000)          # charging on the supply (see model.nominal)
            fields = {"max_platform_power_mw": 100000, "max_steady_state_power_mw": 60000, "high_freq_impedance_mohm": 100,
                      "no_load_voltage_mv": 8000, "rest_of_platform_power_mw": 10000,
                      "available_input_power_mw": min(psu_mw, 60000) if ac else 0}
            for attr, v in fields.items():
                fs.write(f"{d}/dptf/{attr}", v if ec else "no data")
        fs.write("sys/class/power_supply/ADP1/dptf/adapter_rating_mw", (psu_mw if ac else 0) if ec else "no data")

    def charge(self, percent: int) -> None:
        for bat in ("BAT1", "BAT2"):
            self.fs.write(f"sys/class/power_supply/{bat}/capacity", percent)

    def lose(self, ref) -> bool:
        """Make the Linux source of one input unreadable. False: the daemon's adapter has no way to lose it (a constant, a value
        from NVML, or an adapter that answers with a default instead)."""
        g, c, fs = ref.guid, ref.channel, self.fs

        def garble(rel):
            if os.path.isfile(fs.path(rel)):
                fs.write(rel, "no data")
                return True
            return False

        def remove(rel):
            if os.path.isfile(fs.path(rel)):
                os.remove(fs.path(rel))
                return True
            return os.path.basename(rel) in ("platform_profile", "online", "status", "state")      # gone already
        if g == inp.SYSTEM:
            return remove("sys/firmware/acpi/platform_profile")
        if (g == inp.TEMP and c != 101) or (g == inp.COMPOSITE and c == 112):
            rel = self.sensor_file(type(ref)(inp.TEMP, 102 if g == inp.COMPOSITE else c))
            if os.path.isfile(fs.path(rel)):
                self.break_read(rel)
            return os.path.isdir(fs.path(rel))
        if g == inp.POWER:
            bat = "BAT2" if c >= 100 else "BAT1"
            d, m = f"sys/class/power_supply/{bat}", c % 100
            if m == 1:
                return garble(f"{d}/capacity")
            attrs = {2: "max_platform_power_mw", 3: "max_steady_state_power_mw", 4: "high_freq_impedance_mohm",
                     5: "no_load_voltage_mv", 6: "rest_of_platform_power_mw", 8: "available_input_power_mw"}
            if m in attrs:
                return garble(f"{d}/dptf/{attrs[m]}")
            if m == 7:
                return garble("sys/class/power_supply/ADP1/dptf/adapter_rating_mw")
            if m == 10:
                return remove(f"{d}/status")
            if m == 12:
                return garble(f"{d}/current_now") | garble(f"{d}/power_now")
            if m in (13, 16):
                self.ec.lost.add({13: 0x1A, 16: 0x69}[m])
                return True
        if g == inp.STATE:
            if c == 42:
                return garble("sys/class/backlight/intel_backlight/brightness")
            if c == 31:
                return remove("sys/class/power_supply/ADP1/online")
        if g == inp.LID:
            return remove("proc/acpi/button/lid/LID0/state")
        return False

    # --- what a scenario reads ---
    def read_int(self, path: str) -> int | None:
        try:
            with open(path) as f:
                return int(f.read().strip())
        except (OSError, ValueError):
            return None

    def caps(self) -> dict[str, int]:
        """The frequency cap files."""
        out = {}
        for n in (0, 4, 8):
            out[f"cpufreq policy{n}"] = self.read_int(self.fs.path(f"{CPUFREQ}/policy{n}/scaling_max_freq"))
        out["GPU"] = self.read_int(self.fs.path("sys/class/drm/card0/gt_max_freq_mhz"))
        return out

    def cleanup(self) -> None:
        self.fs.cleanup()


def offset_kelvin(payload: bytes) -> float:
    return struct.unpack("<f", payload[1:5])[0]


__all__ = ["Machine", "FanTransport", "EcTransport", "offset_kelvin", "nominal", "dk"]
