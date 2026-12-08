# README project and device status through 7 December 2026

Historical snapshot of the [project README](../../README.md). See the [active plan](../plan.md) for current status.

## Status

The full plan, with what is done and what is open per work package and per device, is in [`docs/plan.md`](../plan.md). It is
updated in the same commit as every change of state, together with this section and the device table below.

**Plan at a glance** (07.12.2026; ✅ done · 🔄 in progress · ⬜ open · ⏳ waiting for others · 🙋 help wanted · ⚠️ hard or uncertain):

| Group | State |
|---|---|
| A Foundations: root cause, Windows measurements, SMF decoded, requirements, specs | ✅ |
| B Python reference implementation: loader, engine, adapters, supervisor, tools | 🔄 untested adapters; safety suite per device (B7, local simulation) ✅ full run 02.12.2026 with the final criteria: all 33 blobs pass (among them Pro 10, Pro 9, SB3 15", both Laptop Studio dGPU blobs; the simulation found that the daemon did not hold the "on battery" input when its source is lost, fixed in B25) ([results](../research/17-safety-simulation-results.md)); the suite runs twice as fast with PyPy in a jail and reuses unchanged results; heat requests are followed up and the skin sensors behind computed values are watched (B23) 🔄, thermal commands tested on the SB3 15" 01.12.2026 (suspend, power-off, forced power-off); sensor offset to be limited to channel 509 (B17) ⬜; CPU use ≈1 % against 0.5 % (B8) ⬜; daemon side of the MMIO write path implemented and checked on the SB3 (B11, B12, 24.11.2026: 9.98 W at a 10 W MMIO PL1 against the MSR copy's 30 W); dGPU stand-in raises its clock cap too slowly, step test 01.12.2026, new control law checked in a game on the SB3 01.12.2026; open points in B22 🔄 |
| C Reference device Surface Book 3 15" | 🔄 field tests ✅, control-run soaks C3 and C6 and a long-term observation since 26.11.2026 (about 86 h awake in the first three evaluations, no crash after the watchdog fix B26, all four controllers seen active); **`tested` since 05.12.2026** (plan C4): the daemon runs control there by default; the 13" stays untested (C5) |
| D Kernel interfaces in linux-surface | 🔄 sensors/fans, DPTF data and the suspend fix merged; follow-ups to the DPTF data from the mainline preparation as [kernel#215](https://github.com/linux-surface/kernel/pull/215), waiting for review ⏳; a Pro 9 report of Type Cover problems after resume that named the DPTF patch is closed without a change (not reproducible any more; the failing path is the KIP hub, D12); battery EWMA attribute, MMIO write path ⚠️ (decided 23.11.: preferred PL1/PL2 path via a separate module, prototype first; the prototype passed its tests on the Surface Book 3 15" on 23.–24.11.; MMIO copy enabled on Pro 8, 9 and 10; on 27.11. its module read the enabled copy, then lowered PL1 and restored it on a Pro 8 and a Pro 10, both now in its device table), PL3 under lockdown ⚠️; temperature sensor and fan nodes for the Pro 8, Laptop 4 Intel and Pro 7+ submitted on 02.12.2026 ([kernel#213](https://github.com/linux-surface/kernel/pull/213), waiting for review ⏳), for further devices open; `surface_rapl_mmio` as a linux-surface patch (D13): table devices to be writable directly, questions to the linux-surface maintainer first |
| E Mainline submission | 🔄 ⏳ the merged linux-surface patches (E1: SB3 sensors and fans, battery data and adapter rating) sent as 8 patches on 07.12.2026 ([lore](https://lore.kernel.org/r/20261207-surface-sb3-dptf-v1-0-491025abc4f8@schellhasconsulting.de)), waiting for review; MMIO and PL3 paths ⚠️ |
| F Device validation and profiles | 🔄 Pro 9 and Pro 10 control runs, Pro 8 readings; every x64 SMF device has a profile since 23.11.2026, reports to confirm them 🙋; reports of 18.–21.11. evaluated on 23.11., follow-ups open; first reports of the one-command check (Pro 7+, Pro 8, Pro 10) in a first evaluation on 27.11.; five more results of the reworked check (Pro 8, Pro 9, Pro 10, Laptop 4 Intel) evaluated on 28.11. |
| G Inputs to settle (battery EWMA level, constants and estimates) | 🔄 |
| H Outputs to classify (`/71`, modem and arm64 throttle channels, Laptop Studio dGPU) | ⬜ classification open; sensor offset (H6): SAM firmware of 13 packages read on 27.11.2026, no handler on the Go 3, Laptop 5 and Pro 9, whole-kelvin steps on the Pro 10, Pro 11 Intel and Laptop 6 and 7 |
| I Go 3 / Go 4 (ACPI EC) | 🔄 PL3 target settled 19.11.2026; PROCHOT release ⬜ |
| J AMD, K Snapdragon | ⬜ 🙋 |
| L Production: Python reference complete, then Rust or C, packages, release | 🔄 installer ✅; beta for permanent operation before the release (L9, [guide](../beta.md)): installer checked on the Surface Book 3 05.12.2026, open for no device; rest ⬜ |

**Goal:** a rollout on every Surface that uses SMF on Windows, working with Secure Boot and without setup beyond the normal
linux-surface installation.

### Help wanted 🙋

- **A check of your device** (`sudo ./scripts/surface-power-check`, see "Try it on your Surface" below), so its profile can be confirmed: most profiles are matched by
  SKUs from a public catalogue and have not seen the device yet. Most wanted: Pro 7+, Pro 10 5G, Pro 11 Intel, Laptop 5, Laptop 6,
  Laptop 7 Intel, Laptop 7 5G, Laptop Go 2, Laptop Go 3, Go 3 and Go 4 (with `sudo acpidump`), and the Book 3 13".
- **Dry-runs and Windows comparisons** (HWiNFO PL1/PL2 per mode, on AC and battery) from any SMF Surface.
- **The module steps** of the check on every Intel Surface (passed up to the first write on a Pro 8 and a Pro 10; most wanted: Pro 9 and Pro 7+, whose firmware enables the MMIO copy), **sensor readings** from devices whose kernel registry has no temperature node (Laptop 4 Intel 13", Laptop 4 AMD, Laptop Go 2/3, Laptop 7, Laptop Studio 1; Pro 8 LTE and a Pro 7+ without a fan, if one exists, to check kernel#213), **Linux on a Snapdragon Surface**, and owners of a **Laptop 3/4 AMD**.
- **Owners of a Laptop Studio 2:** the fan 2 profile test (`sudo python3 scripts/fan2-profile-test.py results`, about 10 minutes at idle), results in [linux-surface#2392](https://github.com/linux-surface/linux-surface/issues/2392).
- **Owners of a Pro 9 Intel with a dead Type Cover after resume** on 7.3.6: suspend counts on 7.3.5-1-surface and 7.3.6-1-surface and one traced cycle, in [surface-aggregator-module#29](https://github.com/linux-surface/surface-aggregator-module/issues/29).
- **Review** of the kernel patches before they go to mainline.

The full list, with what each item unblocks, is in [`docs/plan.md`](../plan.md) section 4.

### Current state in detail

- **Specs and a Python reference implementation** (`docs/specs/`, `src/`, 416 unit tests):
  - Loader: reads all known blob forms; MPTF configurations (2025/26 models) are recognised and rejected.
  - Engine: all block types of the SMF blobs from 2020 to 2025, including expressions with channel references and the variable-setpoint PID, with the PID in both core variants. All 41 SMF blobs of the local corpus build completely (`docs/research/09-newer-blobs.md`).
  - Around it: adapters, supervisor, monitoring, the daemon and tools.
- **Surface Book 3 15": control works and matches Windows** (`docs/research/08-field-tests-sb3.md`):
  - skin held at 48 °C and ~32 W system power under 30 min of full load;
  - the same cut and control steps as on Windows;
  - psys at 45/100 W instead of the 25/40 W boot value;
  - dGPU held at the Windows limit (~50 W) through a clock-cap stand-in.
  - A multi-day dry-run (AC-L4) runs before the device profile is marked tested. Until then the default is dry-run.
- **Kernel side** (merged into linux-surface `v7.3-surface-devel` on 17.11.2026):
  - SB3 sensor and fan nodes, main and base: [kernel#190](https://github.com/linux-surface/kernel/pull/190).
  - The EC's DPTF battery data and adapter rating in sysfs: [kernel#195](https://github.com/linux-surface/kernel/pull/195). Without it, the daemon reads these values through the SSAM debug device, which needs root.
- **Inputs of the newer blobs** (`docs/specs/inputs.md` 8): display brightness, external display, camera, docks, battery current, the
  EC's battery EWMA level and max-charge flag, standby phase, USB-C source power (estimate), and the Laptop Studio's dGPU inputs. Every
  SMF blob now has a source for each input that reaches a limit. They are tested on a fake sysfs and partly on the SB3, not yet on the
  devices that need them.
- **Next:** the soak test (AC-L4) on the SB3 15" with all outputs, then test reports from other devices
  (`docs/research/10-outputs.md`): the fan outputs (`scripts/fan-test.py`) and the throttle caps (`scripts/throttle-test.py`). Also reports from devices other than the SB3, and a kernel attribute for the
  EC's battery EWMA level and max-charge flag.

## Device overview

What is done per device, as of 23.11.2026. Source: the local blob corpus, one or more blob versions per device from the Surface driver
packages (`scripts/corpus-report.py`, `docs/research/09-newer-blobs.md`). Only the Surface Book 3 15" has been run and measured.

- **Blob runs:** the engine builds and runs every line of the device's blob(s).
- **Profile:** device profile in `src/surface_power/profiles/`, with the PID variant (`classic` / `direct`). Without a profile: `direct`.
- **Inputs:** where the inputs come from that the blob needs for PL1, PL2, PL4 or psys (`docs/specs/inputs.md` 8). An input without a
  source keeps the daemon in dry-run on that device. "Debug device" means `/dev/surface/aggregator`, which needs root and the
  `surface_aggregator_cdev` module until a kernel attribute exists.
- **Outputs written:** how many of the blob's outputs Linux writes; the link opens the device page with the full list. A device is
  ready for control only when all of them are written. Otherwise the blob would regulate, for example, the CPU while its fan, throttle
  or safety outputs go nowhere.
- **On device:** Linux side (sensors, batteries, outputs) checked on real hardware and compared with Windows measurements.

| Device | Blob runs | Profile | Inputs | Outputs written | On device | State |
|---|---|---|---|---|---|---|
| Book 3 15" | ✓ | classic, **tested** (05.12.2026, plan C4) | all from sysfs and the EC data (kernel#195 or debug device) | [9 of 9](../devices/surface-book-3-15.md) | ✓ field tests match Windows; kernel#190, #195 merged, sent to mainline 07.12.2026 ([lore](https://lore.kernel.org/r/20261207-surface-sb3-dptf-v1-0-491025abc4f8@schellhasconsulting.de)) | all outputs written; control as a service on the MMIO path since 25.11.2026, long-term observation until 24.12.2026; all four controllers seen active, the dGPU clock cap follows them; CPU 0.43 – 0.56 % (B8); **`tested`**: control by default |
| Book 3 13" | ✓ | classic (shared with 15") | all from sysfs | [9 of 9](../devices/surface-book-3-13.md) | – | all outputs written; dry-run, not checked on a device |
| Pro 7+ | ✓ | direct, untested (SKU from the driver-pack catalogue, 23.11.2026) | temperatures: no kernel sensor node yet (invalid on Linux; node submitted as [kernel#213](https://github.com/linux-surface/kernel/pull/213)), rest from sysfs | [12 of 12](../devices/surface-pro-7-plus.md) | check (tester, 25.11.2026): SKU 1960, blob equal to the corpus, EC data answered, firmware MMIO copy 30/60 W enabled (equal to the MSR copy); check (02.12.2026, 7.3.6): EC data through the kernel, all 12 sensors answer the read-only probe | all outputs written (PL3 since 23.11.2026); dry-run only until the kernel has the temperature sensor node |
| Pro 8 | ✓ | classic, untested | battery EWMA level: debug device (root); temperatures: no kernel sensor node yet (the sensors answer the check's read-only probe; node submitted as [kernel#213](https://github.com/linux-surface/kernel/pull/213)) | [13 of 14](../devices/surface-pro-8.md) | PL1/PL2 copies read (tester, 18.11.2026): the firmware's MMIO PL1 30 W caps package power at 30 W while the MSR copy (what the daemon writes) says 35 W; check (second tester, 25.11.2026): same copies, EC data answered; reworked check (27.11.): under full load the package settled at the MMIO PL1 30 W; the module showed the enabled copy, lowered its PL1 to 24 W (package 23.9 W) and left the register unchanged after unloading | dry-run only |
| Pro 9 Intel | ✓ | direct, untested (SKUs `Surface_Pro_9_for_Business_2038` and, from the catalogue, `Surface_Pro_9_2038`) | EC power data and battery EWMA level: debug device (root) | [16 of 17 + 1 not needed](../devices/surface-pro-9-intel.md) | control run (tester, 17.11.2026): limits, skin controller and fan frames behave as expected; 59-hour dry-run (tester, 18.–21.11.): stable, 0.98 % CPU (criterion 0.5 %), computed limits equal the engine's; the firmware's MMIO copy (30/60 W, enabled) will cap PL1 at 30 W where the blob says 35 W [H]; MSR reads failed with EIO on this machine in earlier runs, cause unknown; check (28.11.): all MSRs readable, full load held at the MMIO PL1 30 W (MSR copy 35 W), module not built there | all outputs covered; dry-run by default |
| Pro 9 5G (arm64) | ✓ | – (direct) | all from sysfs | [7 of 9 + 1 not needed](../devices/surface-pro-9-5g.md) | – | dry-run only; no Linux path for its limits yet |
| Pro 10, Pro 10 5G | ✓ | direct, untested (Pro 10: product name from a report; Pro 10 5G: SKUs from the catalogue, 23.11.2026) | battery EWMA level and max charge: debug device (root) | [16 of 17 + 1 not needed](../devices/surface-pro-10.md), [16 of 20 + 1 not needed](../devices/surface-pro-10-5g.md) | Pro 10: control run (tester, 17.11.2026, AC): limits written and read back, controllers 1 and 9 switched as on Windows' blob; PL1/PL2 above the firmware's MMIO copy (28/35 W) do not take effect: the lower copy is in force, measured with four MSR values (tester, 18.11.); check (25.11.): the read-only MMIO test module showed the register's values and left it unchanged; reworked check (27.11.): full load held at the MMIO PL1 28 W, the module lowered it to 23 W (package 23.0 W) and the register was unchanged after unloading; control test (28.11.): 36 minutes with the daemon writing through the module (PL1 30 W, PL4 109 W) including one suspend, no warning, the register back at its firmware value after the stop; second control run (posted 04.12.2026): five resumes without a warning, the blob's temperature controllers never engaged, no time on battery | Pro 10: all outputs covered, [tester checklist](../research/12-remaining-outputs.md); dry-run by default. Pro 10 5G: dry-run only (modem throttle requests `9BBB8910/103–105` have no Linux path) |
| Pro 11 Intel | ✓ | direct, untested (SKU from the catalogue and user reports, 23.11.2026) | as Pro 10 | [15 of 16 + 1 not needed](../devices/surface-pro-11-intel.md) | – | all outputs covered (PL3 since 23.11.2026); dry-run by default, untested on a device |
| Pro 11 Snapdragon (arm64) | ✓ | – (direct) | USB-C source power: upper-bound estimate | [11 of 20 + 1 not needed](../devices/surface-pro-11-snapdragon.md) | – | dry-run only; no Linux path for its limits yet |
| Pro 12" 1st Ed. (arm64) | ✓ | – (direct) | USB-C source power: upper-bound estimate | [6 of 16 + 1 not needed](../devices/surface-pro-12-1st-edition.md) | – | dry-run only; no Linux path for its limits yet |
| Laptop 3 AMD | ✓ | classic, untested (core 2.51 not compared) | temperatures: no kernel sensor node yet; rest from sysfs | [2 of 5](../devices/surface-laptop-3-amd.md) | – | dry-run only; no Linux path for its limits yet |
| Laptop 4 AMD | ✓ | classic, untested | temperatures: no kernel sensor node yet; rest from sysfs | [3 of 8](../devices/surface-laptop-4-amd.md) | – | dry-run only; no Linux path for its limits yet |
| Laptop 4 Intel | ✓ | direct, untested (SKUs from the kernel, a tester report and the catalogue, 23.11.2026) | temperatures: no kernel sensor node yet (`surface_temp` does not bind; the tester used a local fallback; node submitted as [kernel#213](https://github.com/linux-surface/kernel/pull/213)); EC data: debug device | [12 of 12](../devices/surface-laptop-4-intel.md) | report from a 15" (tester, 20.11.2026, stock kernel): EC clamp at `I_VTS1` 52.1 °C seen; control only with a local sensor fallback and `--allow-partial-outputs`; check (27.11., stock kernel): sensors answer the read-only probe, MMIO copy 30/60 W enabled, full load held by the platform limit psys 45 W (package 27.8 W) | all outputs written (PL3 since 23.11.2026); dry-run by default; blocked by the missing sensor node |
| Laptop 5 | ✓ | direct, untested (SKUs from the catalogue and user reports, 23.11.2026) | all from sysfs | [15 of 16 + 1 not needed](../devices/surface-laptop-5.md) | – | all outputs covered (PL3 since 23.11.2026); dry-run by default, untested on a device |
| Laptop 6 | ✓ | direct, untested (SKUs from the catalogue, 23.11.2026) | as Pro 10 | [16 of 17 + 1 not needed](../devices/surface-laptop-6.md) | – | all outputs covered (PL3 since 23.11.2026); dry-run by default, untested on a device |
| Laptop 7 Intel, Laptop 7 5G | ✓ | direct, untested (SKUs from the catalogue, 2107 also from a user report, 23.11.2026) | as Pro 10 | [15 of 16 + 1 not needed](../devices/surface-laptop-7-intel.md), [15 of 19 + 1 not needed](../devices/surface-laptop-7-5g.md) | – | Laptop 7 Intel: all outputs covered (PL3 since 23.11.2026), dry-run by default, untested on a device; Laptop 7 5G: dry-run only (modem throttle requests `9BBB8910/103–105` have no Linux path) |
| Laptop 7 Snapdragon (arm64) | ✓ | – (direct) | USB-C source power: upper-bound estimate | [11 of 18 + 1 not needed](../devices/surface-laptop-7-snapdragon.md) | – | dry-run only; no Linux path for its limits yet |
| Laptop 13" (arm64) | ✓ | – (direct) | USB-C source power: upper-bound estimate | [11 of 25 + 1 not needed](../devices/surface-laptop-13.md) | – | dry-run only; no Linux path for its limits yet |
| Laptop Go 1 | ✓ | classic, untested | temperatures: no kernel sensor node yet ([kernel#198](https://github.com/linux-surface/kernel/pull/198) by a tester adds it for Go 1, 2 and 3, under review; our review posted 28.11.); rest from sysfs | [10 of 10](../devices/surface-laptop-go.md) | tester (20.11.): sensors, fan and offset interfaces tried with an own controller; the Go 1 firmware reads the offset sensor from the payload, so the Windows frame should work too (not measured) | all outputs written; dry-run by default, untested with the daemon |
| Laptop Go 2 | ✓ | direct, untested (SKU from the catalogue, 23.11.2026) | temperatures: no kernel sensor node yet; rest from sysfs | [13 of 14](../devices/surface-laptop-go-2.md) | – | dry-run only (`0B7B5350/71` not classified) |
| Laptop Go 3 | ✓ | direct, untested (SKU from the catalogue, 23.11.2026) | temperatures: no kernel sensor node yet; rest from sysfs | [16 of 17 + 1 not needed](../devices/surface-laptop-go-3.md) | – | all outputs covered (PL3 since 23.11.2026); dry-run by default, untested on a device |
| Go 3 | ✓ | classic, untested | all from sysfs | [10 of 12](../devices/surface-go-3.md) | – | dry-run only (battery-mode output needs an ACPI EC path; `0B7B5350/71` not classified) |
| Go 4 | ✓ | direct, untested (SKU from the catalogue, 23.11.2026) | all from sysfs | [11 of 13 + 1 not needed](../devices/surface-go-4.md) | – | dry-run only (battery-mode output needs an ACPI EC path) |
| Laptop Studio 1 | ✓ | classic, untested | battery EWMA level: debug device (root); dGPU power and temperature: NVML | [13 of 16](../devices/surface-laptop-studio.md) | – | dry-run only |
| Laptop Studio 2 | ✓ | direct, untested | as Laptop Studio 1 | [17 of 25 + 1 not needed](../devices/surface-laptop-studio-2.md) | tester (21.11.): the minimum-fan-speed request `FAN 0x0B` works per fan; the EC takes the higher of it and its own curve | dry-run only |
| 2025/26 models (MPTF) | – | – | – | – | – | not covered (Windows MPTF, [linux-surface#2384](https://github.com/linux-surface/linux-surface/issues/2384)) |

Notes:
- For devices with several blobs (sizes, LTE/Wi-Fi, iGPU/dGPU, LCD/OLED), the table covers all of them.
- Since 16.11.2026 Linux also writes PL4 (where powercap reports it, or where the profile switches it on), PL3 (MSR 0x615, root; since
  17.11.2026 only where the profile switches it on, i.e. where Windows' write is verified in the driver: since 18.11.2026 the SB3,
  Pro 8, Pro 9 Intel, Pro 10, Laptop Go 1 and Laptop Studio 1/2; since 23.11.2026 also the Pro 7+, Pro 10 5G, Pro 11 Intel, Laptop 4 Intel,
  Laptop 5, Laptop 6, Laptop 7 Intel, Laptop 7 5G, Laptop Go 2/3, Go 3 and Go 4, whose profiles match by the SKUs of the public driver-pack
  catalogue until a report confirms them; for Go 3/4 the platform type comes from the ACPI `_DSM` value of the public dumps) and
  the thermal-policy requests: at `O_HOT` / `O_CRT` = 2 the daemon hibernates (else suspends) or powers off, as Windows does (on the
  SB3 from about 54 °C and 56 °C skin temperature). With PL3 and PL4 measured on the SB3 15", the Surface Book 3 is the first device
  whose outputs are all written. Throttle requests (`9BBB8910`) are written as cpufreq and GPU frequency caps since 16.11.2026
  (`docs/specs/outputs.md` 8; not yet run on a device that has such an output). The fan outputs (`B620798F`) are sent as SAM requests
  through the debug device (root), and the kernel sends the fan profile and fan state (`docs/specs/outputs.md` 9; implemented and tested on
  fakes only, `scripts/fan-test.py` is the test for owners of a Pro 10, Laptop 6 or newer). The temperature thresholds of the arm64 Laptop 13" and
  Pro 12" (302-311) stay off unless a profile opts in, so these two are not ready. Since 16.11.2026 (second change) the PL1 time window (`CF2F6076/61`) is written through powercap, the sensor offset (`A79674B4/509`) as a
  SAM TMP request, and battery mode (`0B7B5350/70`) and `O_MINPWR2` (`110DF2A4/3`) are classed "not needed on Linux" with evidence
  (`docs/research/12-remaining-outputs.md`); the Pro 10 has a profile (`tested = false`) and a tester checklist there. Elsewhere still without a Linux path: a few
  SoC values of other interfaces (see the device pages). The counts in the table follow the device pages.
- Nothing beyond the SB3 15" has run on a device. The newer input adapters are only tested on a fake sysfs and on this SB3.
- **AMD and Snapdragon devices:** the blob runs and every input has a source, but Linux has no write path for these limits: powercap
  limits exist on Intel only. On Snapdragon the blobs regulate mainly through thermal throttle requests per CPU cluster and GPU; these now become cpufreq
  and GPU frequency caps (implemented, untested on the device). The per-device pages in [`docs/devices/`](../devices/README.md) list every output.
- Older devices (Book 2, Pro 7, Laptop 3 Intel, …) use Intel DTT, not SMF, and are out of scope.
