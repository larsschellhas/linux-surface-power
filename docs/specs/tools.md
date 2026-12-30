# Spec: tools

Version 0.3, 07.12.2026 (0.3: current tester workflow and S5 references; 0.2: load for the control run). Implements FR-B9, FR-M6, FR-M7. Tests: AC-B2, AC-B3, AC-E9, AC-M2. Markers as in `blob-format.md`.
All tools run without root, except reading EC data for the report.

## 1. `surface-power-blob`
```
surface-power-blob [PATH] [--graph] [--outputs] [--dot] [--json]
```
- **Input:** `PATH` defaults to the UEFI variable. It may be a raw blob, a capsule or a text file (`blob-format.md` 2).
- **Default output:** source, form, decoded size, line counts, the block types with counts, unknown GUIDs with the outputs they reach (AC-B3), instances used, and errors and warnings with line numbers.
- **`--graph`:** one line per block, with stage, id, inputs → outputs and parameters, in evaluation order.
- **`--outputs`:** for every device output, the chain of blocks that feeds it.
- **`--dot`:** a Graphviz graph of the blocks and nodes.
- **`--json`:** a machine-readable version of the above.
- **Exit codes:** 0 ok; 1 the blob has errors; 2 no blob found.
- **Privacy:** these outputs show parameter values. They are meant for local review. The report tool (3) is the one meant for sharing.

## 2. `surface-power-replay`
```
surface-power-replay BLOB INPUT.csv [--variant classic|direct] [--out OUT.csv]
```
- **Input CSV:**
  - Header: `t_ms` followed by channel names (`2E8B14C2/509`, `2DD6960F/1`, …). Other columns, such as the run kind or output columns from a recorded series, are ignored.
  - One row per second. An empty cell means invalid. Values are in blob units.
  - The special column `event` may hold `reset`, which applies a resume reset at that time.
- **Run:** the replay runs the scheduler exactly as the daemon does, with the row times as `now`.
- **Output CSV:**
  - Columns: `t_ms`, `kind`, then every controller (`ctl<id>.state`, `ctl<id>.set`, `ctl<id>.u`) and every device output (rounded, as delivered to the adapters).
  - One row per engine run. The output is deterministic (AC-E9).
- **Helper:** `--from-linux-log` converts a prototype or measurement log (°C, W) into the input format.

## 3. `surface-power-report` (FR-M7)
```
surface-power-report [--with-ec]
```
Prints a short text that contains no blob content and no serial numbers:
- the device (DMI product name and SKU), the kernel version, linux-surface modules present;
- the blob: found yes/no, form, size, a SHA-256 of the decoded text (to tell versions apart), the block types used, unknown GUIDs, the outputs and the instances used;
- the inputs: for each input channel the blob reads, whether a Linux source exists; an absent one (base detached, `supervisor.md` 4.1); for a missing one
  whether it is an accepted deviation (DV-3), reaches an output written on Linux (then the daemon stays in dry-run) or reaches none;
- the outputs: for each output, its target as the daemon sees it at its start (powercap zone or MMIO zone, MSR, stand-in, thermal action, fan path,
  not needed with the reason);
- the default mode (control only with a tested profile, else dry-run unless `--control`) and **the daemon's own verdict** whether control is possible on
  this machine, with its reasons (25.11.2026, plan B10: the report builds the daemon in dry-run, writing nothing, and takes the verdict from it, so that
  both cannot disagree); as a normal user it says that the answer under the unit needs root;
- with `--with-ec` (root): whether the `0x53` and DPTF requests answer, and through the debug device their values;
- with `--with-ec`, where the blob reads SAM temperature sensors and the kernel has no sensor node (DV-10): the read-only sensor probe (mask, names,
  temperatures; `tester-kit.md` 1); `--probe-sensors` forces it on a device with the node. The probe is not an input source of the daemon;
- where the blob reads the posture or the lid: one line that compares the lid switch input device with ACPI (`inputs.md` 4): how many
  devices are named `Lid Switch`, and, if the one can be read (root), whether it agrees; only "open" or "closed" is printed;
- the PL1/PL2 copies: presence of 00:04.0 and of `intel-rapl-mmio`, the PL path the daemon would choose at its start with the reason (`kernel-mmio-daemon.md` 2),
  the MMIO copy (register as root, else the zone, else why it is not readable) and the MSR copy; on an AMD CPU only "not applicable";
- running writers (thermald, tuned, TLP, power-profiles-daemon) with what each of them changes (ppd: platform profile and EPP/EPB, not the power limits [M]);
- as root, a read-only probe of the RAPL MSRs on CPU 0 (`0x17`, `0x606`, `0x610`, `0x611`, `0x614`, `0x615`, each "ok" or the error, e.g. `EIO`) and the CPU's
  `hypervisor` flag (plan F10); PL3 shows "no Linux path: MSR 0x615 not readable" where the profile switches it on but the register does not read.
The tester kit (`tester-kit.md`) runs this report as one part of its snapshot.

## Tester kit and its evaluation
- `scripts/surface-power-check` (`tools/check.py`, `tools/kit/`): the staged device check, spec `tester-kit.md`. Not read only: it pauses services,
  loads a test module and, in its last stage, lowers PL1 and can lower PL2 and shorten the PL1 window. See the [S5 rules](tester-kit.md#65-s5-in-detail).
- `scripts/check-eval.py FILE | --issue N` (`tools/check_eval.py`, no root): from a result of the kit (JSON block, treated as data) the skeleton of the
  evaluation along the procedure of `CLAUDE.md`: stages, profile, the blob found by its hash in the local corpus (else it stops there), firmware state,
  changes seen, the tester's computed limits against our replay, the blob's limits per slider state, the module comparison recomputed from the raw
  registers, the kernel registry changes the controller's answers give evidence for (D9–D11), proposed `kit-evidence.toml` entries, and the manual steps that remain.

## Installing from a checkout
All of them put a root-owned copy of the checkout in a venv under `/opt/surface-power`, with the sleep hook and `surface-power-sleep.service`;
the control-test and beta installations also with the dGPU clock helper (`surface-gpu-clockd.socket` and `.service`) where the
device's blob has `0B7B5350/201` (`python3 -m surface_power.tools.dgpu_output`; installed too where the blob cannot be read).
- `scripts/install-dry-run.sh`: `surface-powerd-dryrun.service`, enabled (long dry-run, AC-L4).
- `scripts/install-control-test.sh` (04.12.2026): for `../control-test.md`; `surface-powerd.service` as packaged, with `--control` added, **not
  enabled** (the module is loaded by hand; a daemon started at boot without it would control through the MSR copy). It refuses without a
  writable `surface_rapl_mmio` module (the prototype with `allow_write=Y`, or the kernel's own, which has no such parameter), next to any other installation of the daemon, and where `/usr/lib/systemd/system-sleep` cannot be
  written. `--remove` removes only what it installed. Tests `tests/test_install_control_test.py` (fake root, every system tool replaced).
  Run as root on the SB3 15" as part of the beta installation (05.12.2026), not yet on a tester's device.
- `scripts/install-beta.sh` (04.12.2026, plan L9): for `../beta.md`. On top of the control-test installation (which it calls): the module built
  for the running kernel in a temporary copy, signed where signatures are enforced (`tools/kit/signing.py`), installed under
  `/lib/modules/<release>/updates` with `options surface_rapl_mmio allow_write=1`; a drop-in of `surface-powerd.service` that loads it by name
  (`modprobe@`) and starts the daemon only if the module is loaded and `allow_write` reads `Y` or does not exist (the kernel's own module, plan D16)
  (`ExecCondition=`: otherwise the unit is skipped, firmware values; all four cases checked with transient user units, systemd 255, 20.12.2026 [M]); the unit enabled, thermald disabled until `--remove`. No DKMS. **Where the running kernel ships the module** (a file under `/lib/modules/<release>/kernel`) **and has loaded it** (no parameter `allow_write`),
  that one is used [D, D16]: nothing is built, signed, unloaded or configured, and a copy of ours for this kernel is removed, because `updates` comes before the
  kernel's own modules. Where the kernel's module is not loaded (the device is not in its table), ours is built as before and takes precedence. After an update from
  a kernel without the module to one with it, the installed beta goes on without the installer: the options file stays, and the kernel ignores the unknown
  parameter with a warning [C, `kernel/module/main.c`]. `--remove` leaves the kernel's module loaded. This path ran only on the fake root. It refuses before any change
  next to tuned, another installation or another setup of the module, and without headers, build or signature. Tests
  `tests/test_install_beta.py` (fake root). Checked on the SB3 15" 05.12.2026: install, suspend, reboot, start without the module (skipped),
  reinstall, removal, all passed; not run on another device, no real kernel update yet. The unit allows 3 starts in 10 minutes: every
  installer and `scripts/thermal-action-test.py` call `systemctl reset-failed` before they restart it.

## Load for the control run (plan L9 b, 06.12.2026)
`scripts/control-load.py` (`tools/control_load.py`), without root, while the daemon is in `control`; refuses otherwise. 10 minutes by default. The [beta guide](../beta.md#who) specifies the complete entry criteria. CPU: the tester kit's load (`tools/kit/load.py`, one SHA-512 process per CPU). dGPU: only where the running
daemon's blob writes `0B7B5350/201` (from its status file, as `dgpu_output` decides for the installers), as the ffmpeg CUDA + NVENC load of
`knowledge/sb3-test-practice.md` on the NVIDIA GPU, ended by `-t` and by the parent's death signal. Where the GPU part is required but cannot
run (no NVIDIA GPU, no ffmpeg, or an ffmpeg without `hevc_nvenc`, `hwupload_cuda` and `bilateral_cuda`), nothing starts: it names what is
missing, the install command of the distribution family (`/etc/os-release`: Debian/Ubuntu, Fedora, Arch, SUSE) and asks to start again
(exit 3; `--cpu-only` runs anyway, and the run does not count; maintainer, 06.12.2026). If ffmpeg ends early during the run, the CPU load
goes on, the result says the run does not count, and a hint follows. Stops when the daemon
leaves `control`, its status file is gone for 10 s, or the CPU package stays at 105 °C or more for 15 s. Schedule suspend after the load finishes. Writes `control-load-<time>.json`
(times, parts, samples every 2 s: daemon state, highest skin sensor 5xx/6xx, CPU package, dGPU power and cap, AC). Tests
`tests/test_control_load.py`. Tried on the SB3 15" 06.12.2026 for 18 s: GPU part ran (dGPU 50.4 W, cap 1410 MHz), daemon in control, nothing
left running afterwards [M]. With ffmpeg hidden from `PATH` it refused with the `apt` hint and started nothing [M].
A second run recorded 601 s under load and `counts_for_beta: true` [M]. Local source: `raw/arbeitsordner/langzeit/2026-12-07-material/control-load-20261206-190628.json`. The other beta entry conditions are tracked separately in L9.

## Safety suite (plan B7, gate R6)
`python3 -I scripts/safety-sim.py [--profile NAME ...] [--only open,loop,daemon] [--quick] [--jobs N] [--out FILE] [--fresh]
[--cache DIR | --no-cache]` (no root, run by
hand, not part of the unit tests, not in CI): every profile with every blob of its devices through the criteria AC-R1 – AC-R17 of
`../requirements/acceptance-criteria.md`. Exit code 0 only if every selected profile passes. A report quotes values computed from
device blobs: write it to a git-ignored place (`docs/research/raw/`).
- **Needs** the local blob corpus (git-ignored); the assignment of driver packages to profiles is the table of
  `scripts/device-docs.py`. A profile without a blob is listed and fails the run.
- **Parts:** `open` (AC-R1 – R5: engine and the clamp of the output stage), `loop` (AC-R6 – R9 and the report R16: engine and the
  plant), `daemon` (AC-R10 – R15 and R17: the real daemon in control on a fake machine, `scripts/safetysim/machine.py`, built on the fake
  sysfs of the unit tests). A run of only some parts, or with `--quick`, is not a full result.
- **Safety of the run:** a Python audit hook (`scripts/safetysim/sandbox.py`) stops the run at any attempt to start a process, load a
  library, send an ioctl, open a socket, or open anything below `/sys`, `/dev`, `/proc`, `/run`, `/etc`, `/var`, `/boot` or
  `/usr/local`, and at any write outside the run's temporary directory (on the RAM disk `/dev/shm`). It tests itself before the first
  check. The thermal actions of the daemon under test are recorded instead of run; besides, a daemon on another root than the
  machine's own starts no command at all (`outputs.md` 7).
- **PyPy (since 01.12.2026):** `pypy3 -I scripts/safety-sim.py ...` computes the closed loop about 5 times as fast as CPython, a whole
  blob about twice as fast; the daemon checks run as fast as before. The full run of all 33 blobs took 27 min under PyPy
  against about 63 min under CPython [M, SB3, 01.12.2026; the machine was busy at the start of the first]. Where both interpreters
  ran the same blob with the same code, the reports were identical (Laptop Go, Pro 8 both, Pro 10) [M]; the two full runs agree in
  AC-R1 – R8 and R12 – R16 in status, number of checks and text for every blob (they differ where the criteria and the daemon
  checks were changed in between) [M]. Needs PyPy for Python 3.11 or newer (Ubuntu
  24.04's `pypy3` is 3.9). **The audit hook does not hold on PyPy** (8.0.1: it does not report `os.system`, `os.fork`, `os.kill`,
  `os.remove`, `os.mkdir`, `ioctl` or loading a library, and its flags for opening a file differ, so that reads count as writes
  [M]). There the suite starts itself inside a bubblewrap jail (`scripts/safetysim/jail.py`): the file system read-only except the
  report and the result store, an empty `/run`, a `/dev` without the machine's devices, no network. It checks the jail before the
  first check and does not run without it. PyPy is for the suite only: as the daemon's interpreter it used 2 - 3 times the CPU time
  at one cycle a second and 114 MB instead of 28 MB [M, fake machine, 6 min].
- **Copies of the engine:** AC-R3 and AC-R5 copy the engine state many times. The copy is a pickle round trip (2 to 3 times as fast
  as `copy.deepcopy` for AC-R5, identical results); an engine with computed expressions holds functions that pickle cannot take
  (the blobs of the Laptop 7, among others) and is copied by `copy.deepcopy`. The fake machine of the daemon checks lies on the RAM
  disk, and the daemon's status is only serialized there, not written.
- **Reusing results (since 01.12.2026):** per blob, the parts open loop, closed loop, daemon and the daemon replay of AC-R5 are
  stored (`docs/research/raw/safety-sim-cache/`, git-ignored) and computed again only when something they depend on has changed:
  the blob, the profile and platform, the interpreter and `--quick`, every source file of the repository that the part's modules
  import (read from the imports, `scripts/safetysim/cache.py`), for the daemon parts every profile file, and the code that calls the
  checks. A check that crashed is not stored. The report says per blob what was reused, and from which commit and time. Not part of
  the key: the interpreter's standard library and the machine. **A result to be published comes from a run with `--fresh`.**
- **Limits of the suite:** the fake machine provides every Linux source the daemon knows, so a missing kernel node (DV-10) is not
  seen here; the firmware values are those of the Pro 10 and Pro 9 testers, for other devices the Pro 9's [H]; the plant is the
  SB3's model with ranges per device family (Surface Pro from tester load tests; the others wide) [H]; fan and charging effects and the dGPU's heat are not modelled; NVML is a fake (steady power and temperature, can fail) behind the daemon's idle gate, only for blobs that read the dGPU's power or temperature.

## Generated device, blob and channel references

Run `python3 -I scripts/device-docs.py [CORPUS]` with the full local corpus. It writes the reference pages in
`docs/devices/` and refreshes the marked table in the root README. From a separate worktree, pass the path to the
original checkout’s `docs/research/raw/tools/fw` as `CORPUS`. With `--out DIRECTORY`, the generator writes only
the reference files in that directory unless `--readme FILE` is also specified.

Device pages describe the configured Linux mappings. The [blob pages](../devices/blobs/README.md) describe
individual configurations and static graph dependencies. The [channel index](../devices/channels.md) collects
inputs and outputs across models. Tester measurements, Secure Boot and rollout gates are maintained in the
[project plan](../plan.md#5-rollout-matrix-per-device).
