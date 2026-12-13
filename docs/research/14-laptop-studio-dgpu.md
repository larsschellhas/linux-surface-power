# Laptop Studio 1 and 2: the dGPU outputs and why the stand-in is off there

17.11.2026, corrected and extended 13.12.2026. The question: why is the dGPU power control of the Laptop Studio 1 and 2 not addressed
(the pages list `0B7B5350/64`, `/201`, `/205`, `/208`, `349D0E39/1` and `/4` as not written) - only because the stand-in is on only in
the SB3 profile? Markers as in `README.md`. Nothing here ran on a Laptop Studio. Evidence: the dGPU blobs of both devices (engine
replay), the GPU power controller drivers of the SB3 (2.43), the Laptop Studio 1 (`f48fa2d1`) and the Laptop Studio 2 (2.149,
`1657fb42`), the VPU client and the IHV CPU client of the Laptop Studio 2 package (the CPU client is byte-identical in the Laptop
Studio 1 package), the public ACPI dumps of both devices (`acpidumps`), the NVIDIA Linux driver source 595.112.07, the NVML answer of
the SB3 (17.11.2026, `scripts/dgpu-probe.py`). Output 202 of `B620798F` (fan 2 profile) is not part of this note.

**Correction of 13.12.2026:** the version of 17.11.2026 assigned the five outputs of the 2.149 driver by their order [H] and read 201 as
an on/off request and 202 as the value sent to the GPU. The drivers' channel tables say otherwise (2.1) [C].

## 1. Short answer
- **The GPU limit itself (201)** is the same on the Laptop Studio as on the SB3: the driver sends it to the GPU as its power limit
  through NVIDIA's private control device [C]. The clock-cap stand-in models exactly that; it is off there because nothing about it is
  measured on those GPUs.
- **The shared budget (205)** has a complete path (2.2): the driver turns it into a GPU power offset or a boost budget and writes it to
  the ACPI device `MSHW0216`; the firmware hands the values to NVIDIA's platform interface (`NVDA0820`, "NVPCF"), which the NVIDIA
  Linux driver implements [C]. What is missing on Linux is only the write to `MSHW0216`: a small kernel driver.
- **Not psys (2.3):** the psys limits of the blobs depend on the adapter and the battery alone and act on the CPU only.
- **Still without any path:** `64`, `349D0E39/1` and `/4` (Laptop Studio 2).

## 2. The outputs [C = blob and driver code, H = reading of it]
Units are those of the blob (mW unless noted). Replay: `engine` with the dGPU blob, inputs set as in the field tests.

| Output | Meaning | Value and what drives it | Windows receiver | Linux |
|---|---|---|---|---|
| `0B7B5350/201` | dGPU power limit, range LS1 15-50 W, LS2 15-80 W, default 35 W | LS2: minimum of three lookups: slider state (60, 40, 70, 50, 80, 60, 30, 80, 60, 60 W for states 1-10), posture (60 W in posture 3, else 80 W), Modern Standby phase (100 W in phase 4). AC and battery give the same value because the slider already contains it. LS1: minimum of slider table (25-50 W), posture table (45-50 W), adapter rating tier and a staircase of the battery peak power (17, 34 or 50 W). Replay: 15 W on battery, 34 W on AC with a 65 W supply, 35 W in slider state 2, 50 W on AC [C] | GPU power controller (2.1): the power limit of the GPU, through NVIDIA's private control device [C] | clock-cap stand-in exists (outputs 6); off, never measured on these GPUs |
| `0B7B5350/202` | offset to the shared budget, written as 100 W + offset | never computed: constant default 100 W (offset 0) in all four blobs [C] | GPU power controller: value minus 100 W, added to the budget of 205 (2.2) [C] | as 205 |
| `0B7B5350/205` | shared CPU + dGPU power budget, LS1 10-105 W (default 95), LS2 10-120 W (default 95) | skin-temperature tables and controllers (sensors 509 and 512, shifted by posture, external display, camera, dock, Xbox controller), a battery-discharge controller and, on LS2, a table of battery current and input power. Replay (13.12.2026): LS1 95 W cool, 75 W at 45 °C, 22 W at 50 °C; LS2 120 W cool, 80 W at 45 °C [C, engine] | GPU power controller: GPU power offset or boost budget on `MSHW0216` (2.2) [C] | none yet: needs a kernel driver on `MSHW0216` |
| `0B7B5350/208` (LS2) | current request, mA, 1-9 A, default 9 A | power headroom (battery peak power, rest-of-platform power, display) divided by the battery open-circuit voltage, times 1000; 4 A if an input is invalid. Replay 2.5 A (battery) to 5.3 A (AC) [C] | GPU power controller 2.149: clamped, function 10 of `MSHW0216` (`EREQ`), which notifies the GPU device with `0xC0` [C]; meaning "current" is [H] | as 205 |
| `87008365/210` | a 30-byte block, constant in the blob (same in every blob that has it) | - | GPU power controller: configuration (byte 5 = 1 switches the boost on at start; CPU part 35 W; power table per GPU) [C] | part of the driver on `MSHW0216` |
| `0B7B5350/64` (LS2) | 0-100, 0 below 50 degC | clamp(f x `1FB53D4C/21`): f = 0 below 50 degC, 0.5 at 50-51 degC, 1 from 52 degC of sensor 509 (quantised in 2 K steps, 1 K in the iGPU blob). `/21` has no Linux source: the blob then gives the constant 1 [C] | VPU client (user-mode DLL): loads a vendor library named by the device registry, which offers set power level, get power level, get power and get chip temperature [C]. `/64` as the level request and `/21` as the level read-back [H] | none known (3) |
| `349D0E39/1` (LS2) | 8 bit, 255 | copy of the input `1FB53D4C/10` ("CPU maximum frequency 2"); 255 while that input is invalid, which is the Linux case [C] | IHV CPU client (same file in LS1 and LS2): channel 1 is bits 7:0 of one MMIO register (offset `0x5B10`) [C] | none known (3) |
| `349D0E39/4` (LS2) | 0 or 1 | 1 while the dGPU draws more than 25 W and `1FB53D4C/10` is 1-254, else 0. Linux: always 0 [C] | IHV CPU client: one bit of an MMIO register (bit 31 of `0x5B10`, or bit 16 of `0x59A0` / `0x70A8` in other CPU tables; the table is chosen by CPU generation, not decoded), inverted on older generations [C] | none known (3) |

### 2.1 The GPU power controller driver [C]
- One driver family for the SB3, Laptop Studio 1 and 2: its device list holds Turing, Ampere and Ada mobile GPU IDs. It binds
  `ACPI\MSHW0216`.
- **Channel table** (built by the init function of each build; same in `f48fa2d1` and `1657fb42`): 201 (GPU power limit), 202 (budget
  offset), 205 (budget), 208 (current, 2.149 only), `87008365/210` (configuration).
- **GPU side:** it opens NVIDIA's private control device from kernel mode (not NVML, not NVAPI: those are user-mode libraries) and reads
  power, temperature and the GPU's power-limit range through it. The write of 201 goes as a percentage of that range:
  (value - minimum) / (maximum - minimum) x 100, clamped. If the GPU interface is missing it falls back to a thermal-cooling callback.
- **Platform side:** `_DSM` of `MSHW0216` (2.2). The SB3 driver (2.43) has one output only (201).

### 2.2 The write path of the budget (13.12.2026)
**Driver** [C, both Laptop Studio builds]:
- At start: function 7 with 1 (take over), function 1 (boost on or off, from the configuration: on), function 5 (reads rated and
  maximum GPU power on AC and battery). On unload: function 7 with 0.
- For each new 202 or 205: `delta = (202 - 100 W) + 205 - rated GPU power` (AC or battery value).
  - `delta < 0`: GPU power offset = `delta`, boost budget 0.
  - `delta >= 0`: GPU power offset 0, boost budget = `min(delta, CPU part - rated + maximum GPU power)`.
  - Offset: function 3 on AC, function 6 on battery. Budget: function 2. Both in 1/8 W.

**Firmware** [C, ACPI dumps; `MSHW0216` is `\_SB.SGPC`, `_DSM` UUID `a99df1bb-b888-42b7-9ced-12810bfe9d90`]:

| Function | Effect | Values |
|---|---|---|
| 1 | boost on/off (`ENBL`), notifies `NPCF` | 0 / 1 |
| 2 | boost budget (`SPWR`), notifies `NPCF` | 1/8 W |
| 3 / 6 | GPU power offset on AC / battery (`PWRA` / `PWRD`), the other is zeroed | signed, 1/8 W |
| 4 | reads the CPU value of `NPCF` | |
| 5 | rated and maximum GPU power | LS1: 35 / 50 W AC, 30 / 35 W battery; LS2: 60 / 80 W |
| 7 | take over (1) or release (0); sends `0xD1` or `0xD5` to the GPU device, notifies `NPCF` | |
| 8 - 10 (LS2) | current limits: clear, read, request (208) | mA |

Writes 1-3 and 6 take effect only after function 7 with 1.

**Without any write** (which is Linux today) the firmware holds: boost flag on, GPU power offset -15 W on AC and -10 W on battery,
boost budget 0 [C]. That offset is fixed. When the machine is cool, the GPU therefore gets less than under Windows. When it is hot,
Windows can go below it: the budget's range starts at 10 W, which is an offset of -25 W (Laptop Studio 1) or -50 W (2) against the
rated power. In the replay the Laptop Studio 1 stays above the firmware default even at its lowest (205 = 22 W at 50 °C, offset
-13 W). What power the NVIDIA driver applies the offset to is [H].

**Linux** [C, NVIDIA driver source 595.112.07]: `nvidia/nv-acpi.c` finds the `NPCF` device, handles its notification `0xC0`
(`rm_acpi_nvpcf_notify`) and passes notifications of the GPU device ("GPS and D-notifier events") to the driver. The boost budget is
NVIDIA's Dynamic Boost, which needs `nvidia-powerd` [H for these devices; on the SB3, which has no `NPCF`, it reports unsupported [M]].
Nothing here works with `nouveau` [H].

**Missing:** user space cannot call an ACPI method, and no Linux driver binds `MSHW0216` (`modules.alias` of 7.3.6). A driver would be
small: evaluate the functions above, release on unload and suspend. Under the project's rollout rule (no DKMS module) it has to go into
linux-surface.

### 2.3 Why psys does not cover it [C, blobs and engine]
- `54` and `55` read the battery charge level and the adapter rating (LS1) or the input power (LS2), nothing else: no temperature, no
  GPU value. Replay: LS1 118 W and LS2 150 W on AC, 84 W on battery, unchanged at 45 °C skin temperature while 205 falls.
- A psys limit is a RAPL limit: it slows the CPU when the platform draws too much, and cannot lower the GPU. Whether the psys sensor of
  these boards includes the GPU is not measured [H].
- The CPU side of the sharing needs no psys: PL1 (51) reads the dGPU power (`1FB53D4C/3`) and goes down when the GPU draws more
  (replay with 40 W on the GPU: LS1 40 -> 30 W, LS2 50 -> 35 W). The daemon feeds that input from NVML (`inputs.md` 8.10).

## 3. Linux path for each output
| Output | What exists | What is missing |
|---|---|---|
| 201 | the clock-cap stand-in (`adapters/gpu.py`): generic (first NVIDIA display controller, NVML), shared client probe, dry-run, release on every stop | measurement on an Ampere and an Ada GPU: does the lock-clock call work, what is the MHz-per-watt slope, what clock floor; a Windows measurement of the GPU power on the Laptop Studio at known slider states. On the SB3, NVML reports a power-limit range of 1-65 W and still refuses every write [M, 17.11.2026], so a reported range is no evidence that a limit can be set |
| 202, 205, 208, `87008365/210` | the NVIDIA driver side (2.2) | a kernel driver on `MSHW0216`; a tester: `nvidia-smi -q` (power limits, boost) before and after, `nvidia-powerd` |
| 64 | nothing | a VPU power interface: `ivpu` covers the newer Intel VPU generations only; the Laptop Studio 2's is not known to have a driver [H]. Check: `ls /sys/class/accel`, `lspci` |
| 349D0E39/1, /4 | nothing | what the register fields do (`/4` is a dGPU-activity flag, `/1` a pass-through of an unknown input); writing unknown MMIO bits is not acceptable. Check, read-only: the value of MSR `0x610` bit 16 and of MMIO `0x5B10` under Linux while the dGPU idles and loads |

None of these is classified "not needed": the receivers write registers or ACPI arguments, and their effect is not known to be nil.
A Laptop Studio therefore stays in dry-run until each output has a path or an owner decision (`supervisor.md` 2.6).

## 4. What it takes to enable the stand-in on the Laptop Studio safely without a test device
1. Done here: the profile options `dgpu_clock_cap` and `dgpu_clock_cap_dry_run` (`outputs.md` 6.1, 6.2), both off in the Laptop Studio
   profiles; `scripts/dgpu-probe.py` (read-only by default).
2. Owner step 1: `python3 -I scripts/dgpu-probe.py --wake`; then as root `--try-limit` (writes the current value back) and `--try-cap 70`
   with a GPU load running; send the output.
3. Owner step 2: `dgpu_clock_cap_dry_run = true`; the status file shows `would_cap_mhz` against the measured power; nothing is set.
4. Only then `dgpu_clock_cap = true` (or `--dgpu-clock-cap`), still with `--control` and `--allow-partial-outputs` while 205 and the
   other outputs are open. The cap is removed on stop, emergency and yield; a failed NVML call switches the stand-in off.
5. Windows data that would check the reading: dGPU power under a fixed GPU load at slider states 2, 5 and 7 on AC and battery, with the
   blob's 201 values (LS2: 40, 80, 30 W) beside it.
