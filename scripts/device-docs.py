#!/usr/bin/env python3
"""Generate the device, blob and channel references from the local blob corpus.

The blobs are Microsoft content and are not part of the repository; the pages describe only which channels a blob reads
and writes, which block types it uses, and where Linux gets or puts each value.
Usage: python3 -I scripts/device-docs.py [FOLDER] [--out docs/devices] [--readme README.md]
FOLDER defaults to docs/research/raw/tools/fw (git-ignored), one sub-folder per driver package with the blobs below it.
"""
import argparse
import glob
import hashlib
import os
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

from surface_power.adapters import fan, notneeded  # noqa: E402
from surface_power.engine.graph import Graph, build_graph, outputs_reached_by  # noqa: E402
from surface_power.engine.registry import INTERNAL_NODE  # noqa: E402
from surface_power.loader import container, parser  # noqa: E402
from surface_power.loader.errors import BlobError  # noqa: E402
from surface_power.loader.model import ChannelRef  # noqa: E402
from surface_power.supervisor import Profile, load_profiles  # noqa: E402

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
DEFAULT = os.path.join(ROOT, "docs", "research", "raw", "tools", "fw")

# Package folder -> (page name, title, profile file or None).
# Platform: Intel unless listed in PLATFORM.
DEVICES = {
    "sb3": None,  # split by blob size below
    "pro7p": ("surface-pro-7-plus", "Surface Pro 7+", "surface-pro-7-plus.toml"),
    "pro8": ("surface-pro-8", "Surface Pro 8", "surface-pro-8.toml"),
    "pro9": ("surface-pro-9-intel", "Surface Pro 9 (Intel)", "surface-pro-9.toml"),
    "pro9_5g": ("surface-pro-9-5g", "Surface Pro 9 5G (arm64)", None),
    "pro10": ("surface-pro-10", "Surface Pro 10 for Business", "surface-pro-10.toml"),
    "pro10_5g": ("surface-pro-10-5g", "Surface Pro 10 5G for Business", "surface-pro-10-5g.toml"),
    "pro11_intel": ("surface-pro-11-intel", "Surface Pro 11 (Intel)", "surface-pro-11-intel.toml"),
    "pro11_snap": ("surface-pro-11-snapdragon", "Surface Pro 11 (Snapdragon, arm64)", None),
    "pro12_1": ("surface-pro-12-1st-edition", "Surface Pro 12\" 1st Edition (arm64)", None),
    "lap3_amd": ("surface-laptop-3-amd", "Surface Laptop 3 (AMD)", "surface-laptop-3-amd.toml"),
    "lap4_amd": ("surface-laptop-4-amd", "Surface Laptop 4 (AMD)", "surface-laptop-4-amd.toml"),
    "lap4_intel": ("surface-laptop-4-intel", "Surface Laptop 4 (Intel)", "surface-laptop-4-intel.toml"),
    "lap5": ("surface-laptop-5", "Surface Laptop 5", "surface-laptop-5.toml"),
    "lap6": ("surface-laptop-6", "Surface Laptop 6 for Business", "surface-laptop-6.toml"),
    "lap7_intel": ("surface-laptop-7-intel", "Surface Laptop 7 (Intel)", "surface-laptop-7-intel.toml"),
    "lap7_5g_intel": ("surface-laptop-7-5g", "Surface Laptop 7 5G for Business", "surface-laptop-7-5g.toml"),
    "lap7_snap": ("surface-laptop-7-snapdragon", "Surface Laptop 7 (Snapdragon, arm64)", None),
    "lap13_1_snap": ("surface-laptop-13", "Surface Laptop 13\" (arm64)", None),
    "lapgo1": ("surface-laptop-go", "Surface Laptop Go", "surface-laptop-go.toml"),
    "lapgo2": ("surface-laptop-go-2", "Surface Laptop Go 2", "surface-laptop-go-2.toml"),
    "lapgo3": ("surface-laptop-go-3", "Surface Laptop Go 3", "surface-laptop-go-3.toml"),
    "go3": ("surface-go-3", "Surface Go 3", "surface-go-3.toml"),
    "go4": ("surface-go-4", "Surface Go 4", "surface-go-4.toml"),
    "ls1": ("surface-laptop-studio", "Surface Laptop Studio", "surface-laptop-studio.toml"),
    "ls2": ("surface-laptop-studio-2", "Surface Laptop Studio 2", "surface-laptop-studio-2.toml"),
}
PLATFORM = {"lap3_amd": "amd", "lap4_amd": "amd", "pro9_5g": "arm64", "pro11_snap": "arm64", "pro12_1": "arm64",
            "lap7_snap": "arm64", "lap13_1_snap": "arm64"}
EC_PAGES = {"surface-go-3", "surface-go-4"}   # ACPI-EC machines (no SAM): the SoC client calls the ACPI method `DPHT`
PLATFORM_NAMES = {"intel": "Intel", "amd": "AMD", "arm64": "Qualcomm Snapdragon (arm64)"}
SB3 = {"13in": ("surface-book-3-13", "Surface Book 3 13.5\""), "15in": ("surface-book-3-15", "Surface Book 3 15\"")}

TEMP, POWER, SYSTEM, POSTURE, LID = "2E8B14C2", "28B7BD85", "2DD6960F", "8060B17F", "5D0EE597"
STATE, SPT, COMPOSITE, MS, LIMITS = "1FB53D4C", "049E36F2", "87008365", "DEF1AB69", "0B7B5350"
PLACEHOLDER = "99999999"

INTERFACES = {
    TEMP: "temperatures", POWER: "battery and power data", SYSTEM: "system state", POSTURE: "posture and platform events",
    LID: "lid", STATE: "power and display state", SPT: "power tracker items", COMPOSITE: "client-computed channels",
    MS: "Modern Standby", LIMITS: "power limits", "110DF2A4": "thermal notifications",
    "9BBB8910": "thermal throttle requests", "B620798F": "fan and charging", "A79674B4": "sensor offsets",
    "CF2F6076": "SoC client (time window)", "349D0E39": "SoC register fields (IHV CPU client)", PLACEHOLDER: "placeholder",
}

# Linux status of an input: "sysfs", "ec" (EC data: kernel#195 attributes or the debug device), "debug" (debug device only),
# "estimate", "constant", "nvml", "none".
INPUTS = {
    (POWER, 1): ("I_BATT1_RSOC", "charge level of battery 1, %", "`BAT1/capacity`", "sysfs"),
    (POWER, 2): ("I_BAT_PEAK1", "battery peak power, mW", "EC `0x53`", "ec"),
    (POWER, 3): ("I_BAT_MAX1", "battery sustained power, mW", "EC `0x53`", "ec"),
    (POWER, 4): ("", "battery resistance, mΩ", "EC `0x53`", "ec"),
    (POWER, 5): ("I_BAT_VNL1", "battery open-circuit voltage, mV", "EC `0x53`", "ec"),
    (POWER, 6): ("I_ROP_DYN", "rest-of-platform power, mW", "EC `0x53`", "ec"),
    (POWER, 7): ("I_PSU_SIZE", "power supply rating, mW", "EC `ARTG`", "ec"),
    (POWER, 8): ("I_IPL_TOP", "available input power, mW", "EC `0x53`", "ec"),
    (POWER, 10): ("", "charge/discharge rate of battery 1, mW", "`BAT1/power_now`", "sysfs"),
    (POWER, 12): ("I_BCDR1_I", "battery current, mA (+ discharging)", "`BAT1` current or power/voltage", "sysfs"),
    (POWER, 13): ("I_BDR_EWMA1_LVL", "discharge-rate EWMA level", "EC `0x1A`", "debug"),
    (POWER, 16): ("I_BAT1_MAX_CHARGE", "max charge reached, 0/1", "EC `0x69`", "debug"),
    (POWER, 101): ("", "charge level of battery 2 (base), %", "`BAT2/capacity`", "sysfs"),
    (POWER, 103): ("", "battery 2 sustained power, mW", "EC `0x53` (base)", "ec"),
    (POWER, 110): ("", "charge/discharge rate of battery 2, mW", "`BAT2/power_now`", "sysfs"),
    (SYSTEM, 1): ("I_SLIDER", "power slider 1–10", "`platform_profile` × AC", "sysfs"),
    (POSTURE, 1): ("I_POSTURE", "posture 1–5", "`surface_dtx` + lid", "sysfs"),
    (POSTURE, 2): ("I_EXT_DISPLAY", "external display connected", "DRM connectors", "sysfs"),
    (POSTURE, 3): ("I_CAMERA", "camera in use", "video4linux runtime PM / open nodes", "sysfs"),
    (POSTURE, 9): ("I_SURF_DOCK", "Surface Docks attached", "USB IDs", "sysfs"),
    (LID, 1): ("I_LID", "lid open/closed", "lid switch", "sysfs"),
    (STATE, 3): ("", "dGPU power, mW", "NVML", "nvml"),
    (STATE, 10): ("", "CPU maximum frequency 2", "–", "none"),
    (STATE, 21): ("", "not analysed", "–", "none"),
    (STATE, 31): ("", "on battery, 0/1", "`Mains/online`", "sysfs"),
    (STATE, 32): ("I_NPU_UTIL", "NPU use, %", "–", "none"),
    (STATE, 41): ("", "display brightness, millinits", "none: the block default, as on Windows without it (DV-3)", "fallback"),
    (STATE, 42): ("I_DISP_PERCENT1", "display brightness, %", "backlight", "sysfs"),
    (STATE, 43): ("I_DISP_PWR1", "display power", "–", "none"),
    (SPT, 2): ("I_SYS_PWR", "system power from the power meters, mW", "–", "none"),
    (SPT, 6): ("I_MAXIM_SYS_PWR", "system power from the Maxim power monitor (name from the table order)", "–", "none"),
    (SPT, 9): ("I_USB_SOURCE_PWR", "power out of the USB-C ports, mW", "Type-C ports (upper bound)", "estimate"),
    (COMPOSITE, 5): ("", "Xbox controller connected", "input devices", "sysfs"),
    (COMPOSITE, 112): ("I_CPU_TEMP_AVG", "averaged CPU temperature (client-computed)",
                       "`coretemp` package temperature, same single reading as Windows [C] (DV-7)", "estimate"),
    (COMPOSITE, 113): ("", "proximity sensor state", "0 (no sensor driver)", "constant"),
    (COMPOSITE, 200): ("I_AMBIENT_AI", "estimated ambient temperature (client-computed)", "–", "none"),
    (MS, 100): ("I_MS_NOTIFY", "Modern Standby phase 1–5", "constant 4", "constant"),
}

OUTPUTS = {
    (LIMITS, 51): ("O_CPU_AVG", "PL1, package long-term", "powercap `package-0/long_term`", "written"),
    (LIMITS, 52): ("O_CPU_MAX", "PL2, package short-term", "powercap `package-0/short_term`", "written"),
    (LIMITS, 53): ("O_CPU_PEAK", "PL4, package peak", "powercap `package-0/peak_power` (automatic, held without EC data)", "written"),
    (LIMITS, 54): ("O_SYS_AVG", "psys PL1, platform long-term", "powercap `psys/long_term`", "written"),
    (LIMITS, 55): ("O_SYS_MAX", "psys PL2, platform short-term", "powercap `psys/short_term`", "written"),
    (LIMITS, 59): ("O_SYS_PEAK", "PL3, platform peak with duty cycle", "MSR `0x615` (root; profile opt-in where Windows' write is verified; held without EC data)", "optional"),
    (LIMITS, 64): ("", "VPU power level request, 0-100 (Laptop Studio 2)", "none known", "log"),
    (LIMITS, 70): ("O_BATT_MODE", "battery mode (1 = adapter rating 0, i.e. on battery)",
                   "SAM TMP `0x1b` once when it turns 1 (EC: de-assert PROCHOT [H]), debug device", "written"),
    (LIMITS, 71): ("O_MINPWR", "minimum-power flag (1 while the thermal power budget is at its floor)", "–", "log"),
    (LIMITS, 201): ("", "dGPU power limit", "clock-cap stand-in (profile option, off by default; observe-only option)", "optional"),
    (LIMITS, 205): ("", "shared CPU and dGPU power budget (via ACPI on Windows)", "none yet (needs a kernel driver on `MSHW0216`)", "log"),
    (LIMITS, 208): ("", "dGPU current request, mA (Laptop Studio 2; meaning [H])", "none yet (needs a kernel driver on `MSHW0216`)", "log"),
    ("110DF2A4", 1): ("O_HOT", "hibernate request at 2 (thermal policy of zone `TPOL`)", "thermal action: hibernate, else suspend", "written"),
    ("110DF2A4", 2): ("O_CRT", "critical shutdown request at 2 (thermal policy of zone `TPOL`)", "thermal action: power off", "written"),
    ("110DF2A4", 3): ("O_MINPWR2", "minimum-power flags (bit mask 0-7 of three controllers)", "–", "log"),
    ("A79674B4", 509): ("O_SEN9_OFFSET", "virtual temperature offset of sensor 9, 0.1 K",
                        "SAM TMP `0x24` through the SSAM debug device (root; neutral frame 0 at the restore)", "written"),
    ("CF2F6076", 61): ("O_CPU_AVG_TIME", "PL1 time window, ms (rounded up to 4 steps per octave)",
                       "powercap `package-0/long_term` time window", "written"),
    ("349D0E39", 1): ("", "CPU register field, 8 bit (copy of 1FB53D4C/10; 255 without it)", "none known", "log"),
    ("349D0E39", 4): ("", "CPU register flag (1 while the dGPU target is above 25 W)", "none known", "log"),
    (COMPOSITE, 220): ("O_FAST_MAXIM_POLLING", "fast power-meter polling", "–", "log"),
    (COMPOSITE, 250): ("O_DISCHARGE_EVENT", "discharge event (name from the table order)", "–", "log"),
    (COMPOSITE, 300): ("O_CAMERA_AINR", "camera AI noise reduction allowed", "–", "log"),
}
WTMF = {1: "O_WTMF_CPU0", 2: "O_WTMF_CPU1", 3: "O_WTMF_CPU2", 4: "O_WTMF_CPU3", 5: "O_WTMF_GFX",
        20: "O_WTMF_E_CORES_C1", 21: "O_WTMF_P_CORES_C2", 22: "O_WTMF_P_CORES_C3", 62: "O_WTMF_PARK",
        103: "O_MDM_SKIN", 104: "O_MDM_MJCT", 105: "O_MDM_MBJ0", 200: "O_WTMF_NPU"}
FANS = {114: "O_FAN1_MAX_SONES", 121: "O_FAN1_ACTIVE_SPL", 124: "O_FAN1_ACTIVE_SONES", 201: "O_FAN1_PROFILE",
        301: "O_FAN_CS_REQUEST", 302: "O_MCU_FAN_ON_TEMP", 304: "O_MCU_FAN_RAMP_TEMP", 305: "O_MCU_FAN_MAX_TEMP",
        307: "O_MCU_FAN_CRITICAL_TEMP", 308: "O_MCU_PROCHOT_TEMP", 309: "O_NORMAL_CHARGE_TEMP", 310: "O_SLOW_CHARGE_TEMP",
        311: "O_TRICKLE_CHARGE_TEMP", 312: "O_MCU_FAN_MAX_SONES"}

WRITTEN = {51, 52, 54, 55}
STATUS_IN = {"sysfs": "provided", "ec": "EC data (kernel#195 or debug device)", "debug": "debug device (root)",
             "estimate": "estimate", "constant": "constant", "nvml": "NVML", "fallback": "Windows fallback (DV-3)",
             "none": "not provided"}
STATUS_OUT = {"written": "written", "notneeded": "not needed on Linux", "optional": "optional (profile)", "noplat": "no Linux path", "log": "logged only"}


def g8(guid: str) -> str:
    return guid[:8].upper()


def input_info(ref: ChannelRef):
    g, c = g8(ref.guid), ref.channel
    if g == TEMP:
        if 500 < c < 600:
            return ("", f"SAM sensor {c - 500}", f"hwmon `surface_thermal` temp{c - 500}", "sysfs")
        if 600 < c < 700:
            return ("", f"KIP (base) sensor {c - 600}", f"hwmon `surface_thermal` (base) temp{c - 600}; absent while the base is detached (no emergency, supervisor 4.1)", "sysfs")
        if c == 101:
            return ("", "dGPU temperature", "NVML", "nvml")
        if c == 102:
            return ("", "CPU package temperature", "hwmon `coretemp`", "sysfs")
    if g == PLACEHOLDER:
        return ("I_NULL", "placeholder, never provided", "–", "constant")
    return INPUTS.get((g, c), ("", "not analysed", "–", "none"))


def output_info(ref: ChannelRef, platform: str = "intel", ec: bool = False, kfp: int = 1):
    g, c = g8(ref.guid), ref.channel
    if g == LIMITS and c == 70:     # battery mode: one SAM request, Intel SoC client only (docs/research/12 2.2)
        base = OUTPUTS[(LIMITS, 70)]
        if platform != "intel":
            return (base[0], base[1], f"none on {PLATFORM_NAMES[platform]} (only the Intel SoC client is analysed)", "noplat")
        if ec:
            return (base[0], base[1], "none: ACPI-EC machine, Windows calls the ACPI method `DPHT` (EC de-assert PROCHOT)", "noplat")
        return base
    if g == "9BBB8910":
        ms = WTMF.get(c, "")
        if c == 62:
            return (ms, "passive limit of zone `TPOL`, % (processor aggregator device)",
                    "cpufreq cap on all CPU policies (minimum with the other requests)", "written")
        if c in (1, 2, 3, 4):
            return (ms, "throttle request for one CPU, % (100 = none)", "cpufreq `scaling_max_freq` of its policy", "written")
        if c in (20, 21, 22):
            return (ms, "throttle request for a CPU cluster, % (100 = none)", "cpufreq `scaling_max_freq` of the cluster", "written")
        if "GFX" in ms:
            return (ms, "throttle request for the GPU, % (100 = none)",
                    "GPU maximum frequency (i915, xe or devfreq; where the machine has one)", "written")
        return (ms, "throttle request, % (100 = none)", "–", "log")
    if g == "B620798F":
        return (FANS.get(c, ""), *(fan_info(c, kfp) if c in fan.SPECS else
                                   ("fan or charging setting for the EC", "no Linux path (command not known)", "noplat")))
    info = OUTPUTS.get((g, c), ("", "not analysed", "–", "log"))
    guid = next((ref.guid for ref in notneeded.NOT_NEEDED if ref.guid.startswith(g)), g)     # `g` is the short form
    why = notneeded.static_reason(ChannelRef(guid, c), platform)
    if why:
        return (info[0], info[1], "not needed on Linux: " + why, "notneeded")
    if platform != "intel" and g in (LIMITS, "CF2F6076") and info[3] in ("written", "optional") and c != 201:
        return (info[0], info[1], f"none on {PLATFORM_NAMES[platform]} (Intel RAPL only)", "noplat")
    return info


# B620798F channel -> (meaning, Linux path, status); research/11-fan-charging.md, spec outputs 9. The commands come from
# `adapters/fan.py` (SPECS), so this table cannot drift from the adapter.
def _fan(lo, hi, meaning):
    return {c: meaning + (f" (fan {c - lo + 1})" if hi > lo else "") for c in range(lo, hi + 1)}


FAN_MEANING = {
    **_fan(101, 103, "minimum fan speed, rpm"), **_fan(111, 113, "fan noise upper limit, SPL"),
    **_fan(114, 116, "fan loudness upper limit, sones"), **_fan(121, 123, "fan noise floor, SPL"),
    **_fan(124, 126, "active fan loudness, sones"), **_fan(201, 203, "fan profile, 1-4"),
    301: "fan state, 1 normal / 2 standby", 302: "fan-on temperature, 0.1 K", 304: "fan ramp temperature, 0.1 K",
    305: "fan maximum temperature, 0.1 K", 306: "maximum fan SPL", 307: "fan critical temperature, 0.1 K",
    308: "PROCHOT temperature, 0.1 K", 309: "battery temperature limit for normal charge rate, 0.1 K",
    310: "battery temperature limit for slow charge rate, 0.1 K", 311: "battery temperature limit for trickle charge, 0.1 K",
    312: "MCU fan loudness limit, sones",
}


def fan_info(c, kfp=1):
    """(meaning, Linux path, status) of a B620798F channel on a device whose kernel sends the fan profile to `kfp` fans."""
    sp = fan.SPECS.get(c)
    if sp is None:
        return ("fan or charging setting for the EC", "no Linux path (command not known)", "noplat")
    cmd = f"SAM {sp.tc_name} `0x{sp.cid:02x}`"
    meaning = FAN_MEANING.get(c, "fan or charging setting for the EC")
    route = fan.route_of(sp, kfp)
    if route == "kernel-profile":
        return (meaning, f"{cmd}, sent by the kernel (`surface_platform_profile`, from the platform profile"
                         + (f", fan {sp.iid} of {kfp}: needs a kernel with the `fan_count` property [H]" if sp.iid > 1 else "")
                         + "); the daemon does not send it", "written")
    if route == "kernel-suspend":
        return (meaning, f"{cmd}, sent by the kernel in its suspend hooks; the daemon never sends it", "written")
    if route == "none":
        return (meaning, "no Linux path: the kernel sends the profile for "
                         + ("fan 1" if kfp == 1 else f"fans 1-{kfp}") + " only [H]", "noplat")
    if route == "optin":
        return (meaning, f"{cmd} through the SSAM debug device; off unless the device profile sets `fan_thresholds = true`",
                "optional")
    return (meaning, f"{cmd} through the SSAM debug device (root; neutral frame 0 at the restore)", "written")


def name(ref):
    return f"`{g8(ref.guid)}/{ref.channel}`"


def load(path):
    with open(path, "rb") as f:
        data = f.read()
    dec = container.decode(data)
    parsed = parser.parse_text(dec.text, dec.form)
    return dec, parsed, data


def mermaid_label(items: list[str], per_line: int = 3) -> str:
    rows = ["; ".join(items[i:i + per_line]) for i in range(0, len(items), per_line)]
    return "<br/>".join(rows)


def device_page(key, title, profile: Profile | None, blobs, platform="intel") -> tuple[str, dict]:
    ec = key in EC_PAGES
    variant = profile.variant if profile else "direct"
    ins, outs, blocks, reach, ranges = {}, {}, Counter(), defaultdict(set), {}
    reach_any = defaultdict(set)
    rows = []
    blob_graphs = []
    for path in blobs:
        dec, parsed, data = load(path)
        graph = build_graph(parsed, variant)
        filename = os.path.basename(path)
        digest = hashlib.sha256(dec.text.encode()).hexdigest()[:16]
        rows.append((filename, dec.form, len(parsed.algorithms), digest, graph.usable_for_control))
        blob_graphs.append((digest, filename, graph))
        for b in graph.blocks:
            blocks[b.kind] += 1
        for r in graph.inputs:
            ins[(g8(r.guid), r.channel)] = r
            for o in outputs_reached_by(r, parsed.algorithms):
                reach_any[(g8(r.guid), r.channel)].add((g8(o.guid), o.channel))
                if g8(o.guid) == LIMITS:
                    reach[(g8(r.guid), r.channel)].add(o.channel)
        for r in graph.outputs:
            outs[(g8(r.guid), r.channel)] = r
            oc = graph.output_ranges.get(r)
            if oc is not None:
                ranges.setdefault((g8(r.guid), r.channel), set()).add((oc.default, oc.max, oc.min))

    def limit_names(chs):
        names = {51: "PL1", 52: "PL2", 53: "PL4", 54: "psys PL1", 55: "psys PL2", 59: "PL3", 201: "dGPU"}
        return ", ".join(names.get(c, str(c)) for c in sorted(chs) if c in names)

    L = [f"# {title}", "",
         "Generated by `scripts/device-docs.py` from the local blob corpus. Status of the Linux side: "
         f"[`../specs/inputs.md`](../specs/inputs.md), [`../specs/outputs.md`](../specs/outputs.md). Nothing on this page "
         f"is verified on the device unless it says so.", "",
         "## Blob", "",
         "| File | Form | Lines | SHA-256 (text, first 16) | Engine runs it |", "|---|---|---|---|---|"]
    for f, form, n, sha, ok in rows:
        L.append(f"| [{f}](blobs/{sha}.md) | {form} | {n} | `{sha}` | {'✓' if ok else '–'} |")
    L += ["", f"- **Platform:** {PLATFORM_NAMES[platform]}",
          f"- **Controller variant:** `{variant}`" + (f" (profile `{profile.file}`)" if profile else " (no profile: default)"),
          "- **Block types:** " + ", ".join(f"{k} ({v})" for k, v in sorted(blocks.items())), ""]

    enabled = set()
    disabled = set()
    kfp = 1
    if profile:
        if profile.dgpu_clock_cap:
            enabled.add(201)
        if profile.pl3 is True:
            enabled.add(59)
        if profile.pl3 is False:
            disabled.add(59)
        if profile.pl4 is False:
            disabled.add(53)
        kfp = profile.kernel_fan_profiles

    def out_status(r):
        st = output_info(r, platform, ec, kfp)[3]
        if st == "optional" and r.channel in enabled and g8(r.guid) == LIMITS:
            return "written"
        if st == "written" and g8(r.guid) == LIMITS and r.channel in disabled:
            return "log"
        return st

    # Diagram: every input and output, grouped by status and interface.
    def short(k, info):
        return info[0] or f"{k[0]}/{k[1]}"
    groups_in = defaultdict(lambda: defaultdict(list))
    for k, r in sorted(ins.items()):
        if k[0] == PLACEHOLDER:
            continue
        info = input_info(r)
        groups_in[STATUS_IN[info[3]]][k[0]].append(short(k, info) if info[0] else f"{k[1]} {info[1].split(',')[0]}")
    groups_out = defaultdict(lambda: defaultdict(list))
    for k, r in sorted(outs.items()):
        info = output_info(r, platform, ec, kfp)
        groups_out[STATUS_OUT[out_status(r)]][k[0]].append(short(k, info) if info[0] else f"{k[1]} {info[1].split(',')[0].split(' (')[0]}")
    L += ["## Overview", "", "Every input and output of the blob(s), grouped by what Linux does with it.", "",
          "```mermaid", "flowchart LR"]
    order_in = [STATUS_IN[k] for k in ("sysfs", "ec", "debug", "nvml", "estimate", "constant", "fallback", "none")]
    n = 0
    for grp in (g for g in order_in if g in groups_in):
        L.append(f'    subgraph IN{n}["{grp}"]')
        for itf, items in sorted(groups_in[grp].items()):
            L.append(f'        I{n}_{itf}["<b>{INTERFACES.get(itf, itf)}</b><br/>{mermaid_label(items)}"]')
        L.append("    end")
        L.append(f"    IN{n} --> B")
        n += 1
    L.append(f'    B(["SMF blob<br/>{sum(r[2] for r in rows)} lines, {len(blocks)} block types"])')
    m = 0
    for grp in (g for g in STATUS_OUT.values() if g in groups_out):
        L.append(f'    subgraph OUT{m}["{grp}"]')
        for itf, items in sorted(groups_out[grp].items()):
            L.append(f'        O{m}_{itf}["<b>{INTERFACES.get(itf, itf)}</b><br/>{mermaid_label(items)}"]')
        L.append("    end")
        L.append(f"    B --> OUT{m}")
        m += 1
    L += ["```", ""]

    L += ["## Inputs", "", "| Channel | Microsoft name | Meaning | Linux source | Status | Reaches limits |", "|---|---|---|---|---|---|"]
    blocking = []
    for k, r in sorted(ins.items()):
        if k[0] == PLACEHOLDER:
            continue
        ms, what, src, st = input_info(r)
        lim = reach.get(k, set())
        L.append(f"| {name(r)} | {ms or '–'} | {what} | {src} | {STATUS_IN[st]} | {limit_names(lim) or '–'} |")
        if st == "none" and lim & WRITTEN and platform == "intel":
            blocking.append(k)
    L += ["", "## Outputs", "", "| Channel | Microsoft name | Meaning | Linux | Status | Range (default / max / min) |",
          "|---|---|---|---|---|---|"]
    for k, r in sorted(outs.items()):
        ms, what, tgt, _ = output_info(r, platform, ec, kfp)
        st = out_status(r)
        rg = "; ".join(f"{d:g} / {mx:g} / {mn:g}" for d, mx, mn in sorted(ranges.get(k, ()))) or "–"
        L.append(f"| {name(r)} | {ms or '–'} | {what} | {tgt} | {STATUS_OUT[st]} | {rg} |")
    L.append("")
    if blocking:
        L.append("**Missing inputs that reach a written limit:** " + ", ".join(f"`{g}/{c}`" for g, c in blocking)
                 + ". The daemon stays in dry-run on this device.")
        L.append("")
    written_n = sum(1 for r in outs.values() if out_status(r) == "written")
    not_needed = [k for k, r in sorted(outs.items()) if out_status(r) == "notneeded"]
    missing_out = [k for k, r in sorted(outs.items()) if out_status(r) not in ("written", "notneeded")]
    # An input without a Linux source only matters if it reaches an output (the daemon applies the same rule).
    missing_in = [k for k, r in sorted(ins.items())
                  if k[0] != PLACEHOLDER and input_info(r)[3] == "none" and reach_any.get(k)]
    idle_in = [k for k, r in sorted(ins.items())
               if k[0] != PLACEHOLDER and input_info(r)[3] == "none" and not reach_any.get(k)]
    ready = not missing_out and not missing_in and platform == "intel"
    R = ["## Readiness", "",
         "A device can be controlled only when every output of its blob is written: a blob that regulates the CPU "
         "but whose fan, throttle or safety outputs go nowhere would run with part of its design missing.", "",
         "| Check | Result |", "|---|---|",
         f"| Blob runs | {'✓' if all(r[4] for r in rows) else '–'} |",
         f"| Inputs with a Linux source | {len(ins) - len(missing_in) - len(idle_in) - (1 if (PLACEHOLDER, 1) in ins else 0)} of "
         f"{len(ins) - (1 if (PLACEHOLDER, 1) in ins else 0)}"
         + (f" (missing: {', '.join(f'`{g}/{c}`' for g, c in missing_in)})" if missing_in else "")
         + (f" (no source, but it reaches no output: {', '.join(f'`{g}/{c}`' for g, c in idle_in)})" if idle_in else "") + " |",
         f"| Outputs written by Linux | {written_n} of {len(outs)}"
         + (f"; not needed on Linux: {', '.join(f'`{g}/{c}`' for g, c in not_needed)}" if not_needed else "")
         + (f" (not written: {', '.join(f'`{g}/{c}`' for g, c in missing_out)})" if missing_out else "") + " |",
         f"| Static adapter coverage complete | {'yes' if ready else 'no'} |", "",
         "Hardware validation and rollout gates are tracked in the [project plan](../plan.md#5-rollout-matrix-per-device).", ""]
    i = L.index("## Inputs")
    L[i:i] = R
    status = "tested" if profile and profile.tested else "present" if profile else "none"
    summary = {"title": title, "variant": variant, "profile": status,
               "blob_graphs": blob_graphs, "ins": ins, "outs": outs, "platform": platform,
               "blobs": len(rows), "written_n": written_n, "not_needed_n": len(not_needed), "outputs": len(outs)}
    return "\n".join(L), summary


def blob_reference(digest: str, uses: list[tuple[str, str, str, Graph]]) -> str:
    """Describe the graph structure once per decoded configuration."""
    graph = uses[0][3]
    counts = Counter(block.kind for block in graph.blocks)
    affected = {ref: set() for ref in graph.outputs}
    for ref in graph.inputs:
        for output in outputs_reached_by(ref, graph.parsed.algorithms):
            if output in affected:
                affected[output].add(ref)

    lines = [f"# {uses[0][2]}", "",
             "Generated from the decoded SMF graph. Connections show where an input can influence an output. "
             "See the device page for Linux adapter coverage and the "
             "[rollout matrix](../../plan.md#5-rollout-matrix-per-device) for hardware validation.", "",
             f"- **Decoded text SHA-256 (first 16):** `{digest}`",
             f"- **Algorithm lines:** {len(graph.parsed.algorithms)}",
             "- **Runnable blocks:** " + ", ".join(f"{kind} ({count})" for kind, count in sorted(counts.items())),
             "", "## Devices and engine variants", "",
             "| Device | Package file | Variant | Engine graph usable |", "|---|---|---|---|"]
    for page, title, filename, device_graph in uses:
        lines.append(f"| [{title}](../{page}.md) | `{filename}` | `{device_graph.variant}` | "
                     f"{'yes' if device_graph.usable_for_control else 'no'} |")
    if graph.controllers:
        lines += ["", "## Controllers", "", "| Controller | Instance | Block | Device outputs affected |", "|---|---|---|---|"]
        for controller in graph.controllers:
            outputs = set()
            for ref in controller.line.outputs:
                if ref in graph.outputs:
                    outputs.add(ref)
                outputs.update(outputs_reached_by(ref, graph.parsed.algorithms))
            targets = ", ".join(map(name, sorted(outputs))) or "–"
            lines.append(f"| {controller.line.id} | {controller.line.instance} | `{controller.kind}` | {targets} |")
    lines += ["", "## Inputs", "", "| Channel | Name | Meaning |", "|---|---|---|"]
    for ref in sorted(graph.inputs):
        symbol, meaning, *_ = input_info(ref)
        lines.append(f"| {name(ref)} | {symbol or '–'} | {meaning} |")
    lines += ["", "## Outputs and their inputs", "",
              "Outputs are grouped by their SMF interface. An empty input column indicates that the static graph "
              "has no path from a device input to that output. Ranges use the units of the blob.", "",
              "| Channel | Interface | Name | Meaning | Default / max / min | Inputs that can affect it |", "|---|---|---|---|---|---|"]
    for ref in sorted(graph.outputs):
        interface = INTERFACES.get(g8(ref.guid), "Unknown")
        symbol, meaning, *_ = output_info(ref)
        inputs = ", ".join(map(name, sorted(affected[ref]))) or "–"
        limits = graph.output_ranges.get(ref)
        declared = f"{limits.default:g} / {limits.max:g} / {limits.min:g}" if limits else "–"
        lines.append(f"| {name(ref)} | {interface} | {symbol or '–'} | {meaning} | {declared} | {inputs} |")
    lines += ["", "See the [channel index](../channels.md) and [engine specification](../../specs/engine.md).", ""]
    return "\n".join(lines)


def channel_catalogue(summaries: dict) -> str:
    lines = ["# SMF input and output channels", "",
             "Generated from the local blob corpus. Channel meanings follow the "
             "[input](../specs/inputs.md) and [output](../specs/outputs.md) specs. "
             "The listed routes are reference mappings. See the linked device pages for platform and profile differences.", ""]
    for heading, key, info, statuses in (("Inputs", "ins", input_info, STATUS_IN),
                                         ("Outputs", "outs", output_info, STATUS_OUT)):
        channels = defaultdict(list)
        for page, summary in sorted(summaries.items()):
            for ref in summary[key].values():
                channels[ref].append(page)
        lines += [f"## {heading}", "",
                  "| Channel | Interface | Name | Meaning | Reference Linux mapping | Status | Device pages |",
                  "|---|---|---|---|---|---|---|"]
        for ref, pages in sorted(channels.items()):
            symbol, meaning, target, status = info(ref)
            devices = ", ".join(f"[{summaries[page]['title'].removeprefix('Surface ')}]({page}.md#{heading.lower()})"
                                for page in pages)
            lines.append(f"| {name(ref)} | {INTERFACES.get(g8(ref.guid), 'Unknown')} | {symbol or '–'} | "
                         f"{meaning} | {target} | {statuses[status]} | {devices} |")
        lines.append("")
    return "\n".join(lines)


DEVICE_START = "<!-- device-table:start -->"
DEVICE_END = "<!-- device-table:end -->"


def device_table(summaries: dict, prefix: str = "") -> list[str]:
    lines = ["| Device | Platform | Blobs | Engine graph usable | Variant | Profile | Outputs mapped |",
             "|---|---|---|---|---|---|---|"]
    for page, summary in sorted(summaries.items(), key=lambda item: item[1]["title"]):
        covered = f"{summary['written_n']} of {summary['outputs']}"
        if summary["not_needed_n"]:
            covered += f" + {summary['not_needed_n']} not needed"
        runs = "yes" if all(graph.usable_for_control for _, _, graph in summary["blob_graphs"]) else "no"
        lines.append(f"| [{summary['title']}]({prefix}{page}.md) | {PLATFORM_NAMES[summary['platform']]} | "
                     f"{summary['blobs']} | {runs} | `{summary['variant']}` | {summary['profile']} | {covered} |")
    return lines


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("folder", nargs="?", default=DEFAULT)
    ap.add_argument("--out", type=Path, help="directory for generated reference pages")
    ap.add_argument("--readme", type=Path, help="README with device-table markers to update")
    args = ap.parse_args()
    default_output = args.out is None
    out = args.out or Path(ROOT, "docs", "devices")
    readme = args.readme or (Path(ROOT, "README.md") if default_output else None)
    pages = {}
    for key, spec in DEVICES.items():
        files = []
        for f in sorted(glob.glob(os.path.join(args.folder, key, "keep", "**", "*.bin"), recursive=True)):
            try:
                load(f)
                files.append(f)
            except BlobError:
                continue                               # MPTF, telemetry
        if not files:
            continue
        if key == "sb3":
            for tag, (page, title) in SB3.items():
                sel = [f for f in files if tag in os.path.basename(f)]
                if sel:
                    profile = "surface-book-3-15.toml" if tag == "15in" else "surface-book-3.toml"
                    pages[page] = (title, profile, sel, "intel")
        else:
            page, title, profile = spec
            pages[page] = (title, profile, files, PLATFORM.get(key, "intel"))
    if not pages:
        ap.error(f"no SMF blobs found in {args.folder}")
    if readme:
        expected = {page for page, _ in SB3.values()} | {spec[0] for spec in DEVICES.values() if spec}
        if missing := sorted(expected - pages.keys()):
            ap.error(f"cannot update the README from an incomplete corpus (missing {', '.join(missing)})")
        original = readme.read_text(encoding="utf-8")
        if original.count(DEVICE_START) != 1 or original.count(DEVICE_END) != 1:
            ap.error(f"expected a single pair of device-table markers in {readme}")
        before, body = original.split(DEVICE_START)
        if DEVICE_END not in body:
            ap.error(f"device-table markers are out of order in {readme}")
        _, after = body.split(DEVICE_END)

    profiles = {profile.file: profile for profile in load_profiles()}
    out.mkdir(parents=True, exist_ok=True)
    (out / "blobs").mkdir(exist_ok=True)
    summaries, uses = {}, defaultdict(list)
    for page, (title, profile_file, files, platform) in pages.items():
        profile = profiles[profile_file] if profile_file else None
        page_text, summary = device_page(page, title, profile, files, platform)
        (out / f"{page}.md").write_text(page_text, encoding="utf-8")
        summaries[page] = summary
        for digest, filename, graph in summary["blob_graphs"]:
            uses[digest].append((page, title, filename, graph))

    blob_index = ["# SMF blobs", "",
                  "Generated from the local corpus. Each decoded configuration has one page, keyed by its text fingerprint.",
                  "", "| Blob file | Fingerprint | Devices |", "|---|---|---|"]
    for digest, entries in sorted(uses.items(), key=lambda item: (item[1][0][2].casefold(), item[0])):
        devices = ", ".join(f"[{title}](../{page}.md)" for page, title in sorted({(x[0], x[1]) for x in entries}))
        blob_index.append(f"| [{entries[0][2]}]({digest}.md) | `{digest}` | {devices} |")
        (out / "blobs" / f"{digest}.md").write_text(blob_reference(digest, entries), encoding="utf-8")
    (out / "blobs/README.md").write_text("\n".join(blob_index) + "\n", encoding="utf-8")
    (out / "channels.md").write_text(channel_catalogue(summaries), encoding="utf-8")
    index = ["# Devices", "", "Generated from the local SMF corpus and the repository profiles.",
             "Output coverage describes the known Linux mappings. Hardware validation and release gates are in the "
             "[rollout matrix](../plan.md#5-rollout-matrix-per-device).", "",
             "See the [blob index](blobs/README.md) and the [input and output channel index](channels.md).", "",
             *device_table(summaries), "", "## All outputs in the corpus", "",
             "See the [outputs in the channel index](channels.md#outputs).", ""]
    (out / "README.md").write_text("\n".join(index), encoding="utf-8")
    if readme:
        prefix = os.path.relpath(out, readme.parent) + "/"
        table = "\n".join([DEVICE_START, "", *device_table(summaries, prefix), "", DEVICE_END])
        readme.write_text(before + table + after, encoding="utf-8")
    print(f"{len(pages)} device pages and {len(uses)} blob pages written to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
