# Spec: supervisor

Version 0.9, 08.12.2026 (0.9: clarify repeated resume and how to verify restoration; 0.8: startup gates and held-input safety rules clarified; 0.7: section 8, commands get no notify socket; 0.6: section 5, the PL4 write of `surface-rapl.service` is logged but not counted (plan L8); the start line names SKU and profile file, `monitoring.md`; 0.5: section 4.2, an emergency only lowers limits; `yielded` stays `yielded`; a temperature emergency recovers on readings only; 0.4: section 4, held sensor values, `inputs.md` 7.1; 0.3: section 7, the restore before sleep is waited for, B16; 0.2: absent inputs, 2.5 and 4.1, work package B13). Implements FR-D1 – FR-D3, FR-S1 – FR-S7, FR-M4, NFR-5. Tests: AC-S1 – AC-S8. Markers as in `blob-format.md`.
It takes over the proven parts of the prototype service (`../research/06-prototype-and-related-work.md`).

## 1. States
```
start ─► detect ─► (unsupported) ─► idle (no writes, exit 0)
             │
             ▼
         snapshot ─► dry-run ◄──────────────┐
             │          (untested device,  │
             ▼           or --dry-run)     │
         control ─► yielded (foreign change, read-only) │
             │  ▲                           │
             ▼  │ recover                   │
         emergency (only lower limits) ───────┘
             │
             ▼
         stop: restore snapshot, remove it
```
- **control:** engine outputs are written through the output stage.
- **dry-run:** everything is computed and logged; nothing is written (FR-M4).
- **emergency:** limits are only lowered, never raised (4.2); the engine keeps running, so that recovery is possible.
- **yielded:** firmware values are written once, then nothing more until restart, also when an emergency rule triggers. The engine keeps running for the status file.

## 2. Device detection (FR-D1 – FR-D3)
1. **DMI:** `sys_vendor == "Microsoft Corporation"`; the product name and SKU come from `/sys/class/dmi/id`.
2. **SMF presence:** any of
   - an ACPI device `MSHW0187` (`/sys/bus/acpi/devices/MSHW0187:*`);
   - the ACPI thermal zone `\TPOL`. On the SB3, `MSHW0187` is the `_HID` of this thermal zone; Linux enumerates it as `LNXTHERM:00` with path `\TPOL`, so the HID itself is not visible in sysfs [M];
   - a non-empty UEFI variable `SMF_DATA_BLOB-…`.

   A blob source is needed in any case: the UEFI variable or a configured file.
3. **Profile lookup:** the device profile is looked up by product name and SKU (6).
   - No profile, but SMF and a blob: this is an "untested SMF device". The default is dry-run (FR-D3); `--control` overrides it.
   - No SMF or no blob: idle, with a clear message (FR-D2).
4. **Blob check:** the blob is loaded and checked (`blob-format.md`). Any error leads to idle with the error (G-4).
5. **Requested mode and input checks:**
   - `--dry-run` selects dry-run. Otherwise `--control` or a tested profile requests control. A profile still needs the checks below.
   - An unavailable input blocks control if it reaches an active Linux output path, including a thermal action. The trace follows
     internal nodes. The documented brightness fallback (DV-3), log-only outputs and outputs classified as unnecessary do not
     block through this input check.
   - An unavailable input to the dGPU stand-in disables that stand-in. The dGPU output then goes through the coverage check below, and any other active paths from the input are checked as usual.
   - A temporarily absent base sensor blocks startup only if it reaches a written limit other than the dGPU stand-in or a thermal
     action. If it reaches the stand-in, the stand-in waits for the sensor to reappear. See [base detachment](#41-absent-inputs-b13-c-windows-client-lifetime-d-linux-rule).
6. **Output and profile checks:**
   - Every blob output needs a Linux route or an evidence-backed classification as [unnecessary](outputs.md#10-outputs-that-need-no-linux-path-adaptersnotneededpy).
     Coverage includes powercap, MSR, thermal actions, throttle caps, fan and charging routes and the dGPU stand-in where enabled.
     An unsupported blob line that reaches a device output also prevents control.
   - `--allow-partial-outputs` bypasses the coverage check for field tests. Missing inputs to the remaining active paths,
     unsupported blob lines, and the startup PL4 guard still apply. The status file lists `outputs_without_linux_path`.
   - When the profile enables `pl4_requires_ec` and there are EC inputs on the active PL4 route, the
     [PL4 startup guard](outputs.md#32-profile-option-pl4_requires_ec-d) must pass.
7. **Conflicts:** if control was requested and thermald is active (`systemctl is-active thermald`, or its D-Bus name), the daemon exits idle (FR-S6). Dry-run can still report competing writers. systemd `Conflicts=` together with `After=thermald.service` normally prevents this (`Conflicts=` alone does not order the stop before the start: on 18.11.2026 a restart found thermald still running, `OnFailure=` started it again and the daemon stayed off for 25 min [M]). In every mode, the daemon logs a warning and writes `competing_writers` to the status file while thermald, tuned, TLP or power-profiles-daemon runs (checked at start and every 60 s): they write limits too, so the sysfs values of a dry-run differ from the computed ones. `surface-power-report` prints the same warning.

## 3. Snapshot and restore (FR-S1, FR-S2)
- **Contents:** before the first write, the supervisor saves every value it may write:
  - package PL1, PL2, PL4 with their time windows;
  - psys PL1, PL2;
  - the MSR 0x615 value, if PL3 is written (snapshot key `msr:<device>@0x615`, the full register as hex);
  - `scaling_max_freq` of the cpufreq policies and the GPU maximum-frequency file, if throttle requests are written (`outputs.md` 8);
  - for the fan and charging outputs (`outputs.md` 9), which cannot be read back: the neutral frame of every channel the daemon has
    sent (key `fan:<channel>`, section `fan` of the file). It is written before the first send of the channel. Channels without a
    known neutral value (the opt-in temperature thresholds) are listed as `unrestorable`.

  The file is `/run/surface-power/snapshot.json`, written atomically (write a temp file, then rename).
  On the MMIO path (`kernel-mmio-daemon.md`) the snapshot also holds the MMIO zone's PL1, PL2, window and `enabled` and the MSR copy's PL1, PL2 and window, and the
  raw MMIO register under `info` where it is readable (never written back); the restore writes an `enabled` that was 0 first and never touches one that was 1, and
  skips the keys of a zone that is gone (`kernel-mmio-daemon.md` 5, 15).
- **Predecessor:** if a snapshot from a crashed predecessor exists, it is kept and used as is. The current values may be the daemon's own. Keys it does not have
  (the predecessor ran on the other PL path) are added with their current values, because the predecessor never wrote them.
- **Restore:**
  - on normal exit;
  - on any unhandled exception;
  - on `PrepareForSleep(true)`;
  - on entering yielded;
  - on entering emergency only the fan frames (4.2).

  Order: time window before PL1. Only values that differ are written. The fan frames are always sent (nothing can be compared),
  once, and then dropped from the snapshot; the daemon sends everything again on the first cycle after a resume or after the emergency ends.
- **After restore on exit:** the snapshot is deleted.
- **Reset tool:** `surface-power-reset` (`ExecStopPost`) restores from the file if it still exists, then deletes it. If the marker `gpu-cap` is left, it first asks the clock helper to remove the GPU clock cap (`dgpu-standin-service.md` 6). It does not import the engine.

## 4. Emergency rules (FR-S4) [D]
These are Linux safety rules. The numeric thresholds are fixed. The blob graph determines which device inputs the rules monitor.

| Rule | Trigger | Recovery |
|---|---|---|
| Skin hot | any SAM skin sensor the blob reads (`2E8B14C2/501-699`), or a temperature behind a controller, ≥ 60 °C for 10 s | below 55 °C for 60 s |
| CPU hot | package temperature ≥ 105 °C for 10 s (TjMax is 100 °C on the SB3; the hardware already throttles there) | below 95 °C for 60 s |
| Core inputs lost | The monitored input set contains an invalid or held channel for 60 s. | The set is clear of invalid and held channels for 10 s. |

The monitored set includes process inputs of controllers, temperatures feeding computed controller inputs, and the slider if used.
An absent input reaching a written limit also counts, with the same exclusions as at startup. Permanently unavailable inputs, other
absent inputs, internal nodes and power-tracker channels (`28B7BD85`) are excluded. The latter have a separate
[PL3/PL4 output guard](outputs.md#31-holding-pl4-and-pl3-while-their-ec-inputs-are-invalid-d).
For a monitored sensor that uses a cached reading, the safety timer starts on the first failed read, so the input-loss rule can
lower limits in the cycle the 60 s adapter hold expires.

A held value can start the skin or CPU rule but never ends it: neither recovers while one of its sensors is held.

A temperature rule recovers only on readings: not while a core input is invalid or held, and the CPU rule not without a CPU
temperature (since 29.11.2026; before, a skin sensor that failed during a heat emergency ended it after 60 s, and the daemon wrote
released limits for one cycle [M, fake sysfs]).

The engine keeps running in an emergency. The CPU channel is the `coretemp` package temperature.

**Computed controller inputs (since 30.11.2026).** Some blobs regulate on a computed value, not on a sensor: Pro 8, Laptop 4 Intel,
Go 3, Laptop Go 2 and Laptop Studio 1 (a skin sensor plus offsets for posture and power mode) [C, engine graph]. The daemon follows
every controller input back through the internal nodes to the temperatures behind it. Before, only sensors that are a controller input
themselves counted, so for these blobs the skin rule watched nothing and a lost skin sensor was not a lost core input. On the fake
machine with the Pro 8 blobs the daemon stayed in `control` at 65 °C skin, and 60 s after sensor 509 failed at 52 °C it released PL1
from its lowest value to 35 W [M, fake sysfs]. By the plan's matrix none of these devices could run control then (a missing sensor
node or output) [C].

### 4.1 Absent inputs (B13) [C Windows client lifetime, D Linux rule]
Some inputs come from a part that can be taken off. On the Surface Book 3 the base sensors (`2E8B14C2/601-699`, SSAM target KIP `01:03:02:…`, hwmon `surface_thermal`
below the base hub) exist only while the base is attached. Windows removes the base thermal client together with the base (`SurfaceHotPlug`), so its channels are
offline and the blob runs on its block defaults; there is no device-wide fallback in the SMF core [C, raw note `b13-basis-sensoren-2026-11-24.md` 2, 12].
- **Absent:** a base channel the blob reads whose source device is not present. It is invalid (block defaults: controller OFF with `U_off`, window comparator 1, min
  over the remaining nodes) and does not count for "core inputs lost". The transition is logged once; `status.json` lists it as `inputs_absent`.
- **Read failure with the source still present:** see the [sensor hold rule](inputs.md#71-a-temperature-sensor-that-cannot-be-read-d-maintainer-28112026) and the monitored set above.
- **Look-up:** the input adapter looks a missing or vanished base source up again, at most every 5 s, and takes only a `surface_thermal` device with SSAM category `03`
  and target `02`; the kernel may give the re-created device another hwmon index and the old index to another device (7.3.6-1-surface: `hwmon5` → `hwmon11`, `hwmon5`
  then a fan [M, 24.11.2026]). A source that is back is read at once; the transition is logged once.
- **Input-loss recovery:** when detachment removes an input from the monitored set, the same 10 s recovery rule applies (maintainer's decision B13-7, 24.11.2026).
- **SB3 graph:** base sensors can influence the dGPU stand-in and thermal actions [C]. Those paths are handled by the absence rules in 2.5.
- **Not used:** the posture (3 = no valid form factor) as a criterion: on 19.11.2026 it was 3 for one second while the sensors stayed missing [M].
- Only the SB3 13" and 15" blobs of the corpus read base channels [C, 24.11.2026]. Tested on a fake sysfs (`tests/test_base_detach.py`) and with a real detach on the SB3 15" 25.11.2026 (7.3.6-1-surface, daemon in control, raw `b13-messung-2026-11/results/b13-check-20261125-0959.txt`): 605/609 absent at 10:00:17, back at 10:00:41 under `hwmon8`, 90 of 90 samples in control, no emergency [M].

### 4.2 The emergency only lowers [D, maintainer 29.11.2026]
Writing the firmware values on entry, as before, could raise limits when it was hot: on the fake sysfs a skin emergency took PL1
from 8.5 W back to a firmware 28 W [M], and it also removed frequency caps and the dGPU clock cap. Now, for an emergency that
starts from `control` (a dry-run writes nothing):
- **Power limits** (PL1, PL2, PL4, psys, PL3) and the **PL1 window** (shorter counts as lower): each cycle a target goes to the
  lowest of the value it reached earlier in this emergency, the value in force, the firmware value of the snapshot and the blob's
  value. It is written only when it reads above that, so nothing is ever raised; a lower value of another writer stays, a higher
  one is taken back.
  - The blob's value counts in every emergency. With a lost sensor the blob runs on its block defaults, which can only lower here;
    its other controllers go on working. For a held channel (PL4, PL3 without EC data, `outputs.md` 3.1) the blob's value does not
    count.
  - **No firmware value:** none in the snapshot, 0 (the SB3's PL4), or a value of an MMIO copy that the firmware had switched off
    (`kernel-mmio-daemon.md`; the MSR copy stays at its snapshot value and in force). Nor does such a disabled copy count as "in
    force" after the restore before a sleep; the daemon switches it on again with the lowered values.
- **Frequency caps** (throttle requests): never above the cap in force or one reached earlier in this emergency; a request that
  ends does not release the cap.
- **dGPU clock cap:** it stays. The stand-in goes on regulating to the lowest target seen from the entry on.
- **Fans and sensor offsets:** their neutral frames are sent on entry, as before: the EC controls the fans [H for the meaning of
  the neutral frames, `outputs.md` 9.5].
- **Thermal actions** stay armed.
- **End:** back to `control` the blob's values apply again at once. A controller restarts there as after a resume, so a limit can
  be higher than it was before the fault (for example the set's `U_on`).
- **Firmware values** are restored as before at stop, on an error, on yield and before a sleep (FR-S1), also out of an emergency;
  after the resume the emergency lowers again to what it had reached.
- **Limitation:** an input without a held value that is lost (battery readings, EC data, brightness, lid) is invalid at once; the
  blob's block default applies, without an emergency unless it is a controller input of a temperature or the slider, which are held
  (`inputs.md` 7.1, 7.2). A controller on the battery current is released this way. Absent inputs (4.1) give block defaults too.
- **Windows:** no device-wide fallback was found in the SB3 core [C, string search only]. The rule is ours (DS-2).
- **Tests:** `tests/test_emergency_lower.py` on a fake sysfs. Not run on a device.
  EL-1 hot skin: stays and goes on lowering; stop restores. EL-2 a limit above the firmware value comes down to it. EL-3 cooling
  raises nothing before control is back. EL-4 a new emergency has no memory of the last. EL-5 a lost sensor never loosens. EL-6 a
  sensor lost during a heat emergency does not end it. EL-7 sleep restores, the ceiling stays. EL-8 foreign raise taken back,
  foreign cut left. EL-9 yielded stays. EL-10 dry-run writes nothing. EL-11 disabled MMIO copy. EL-12 held and PL3 targets, a
  firmware value of 0. EL-13 frequency caps. The dGPU cap: `tests/test_daemon.py`.

### 4.3 Backstop: hibernate without the blob's request [D, 30.11.2026]
Any watched skin sensor between **60 °C** and 125 °C for **30 s** makes the daemon request hibernate itself (`outputs.md` 7: the
same chain: hibernate where set up, suspend, power off). It stays quiet while the blob requests hibernate itself, and a critical request of the
blob wins over it.
- **Why:** every blob of the corpus requests hibernate from about 54 – 55 °C and shutdown from 56 – 60 °C, depending on the sensor
  [C, engine, 33 blobs]. Above about 100 °C all but the two Pro 7+ blobs request nothing (outside the comparators' range) [C, engine].
  And a defect in the engine or in the way to its outputs would otherwise leave a hot machine with lowered limits only.
- 60 °C is the skin rule's own value; no blob requests a shutdown later than that.
- A reading above 125 °C is taken for a broken sensor. It still starts the emergency (4).
- After a sleep the 30 s start anew.
- **What no rule can do:** with every skin sensor lost, nothing here can see the heat. The limits then only stay or fall (4.2), the
  CPU rule remains, and the protection of the EC and the firmware [H].

## 5. Foreign changes (FR-S5)
- **Detection:** before each write cycle, the output stage compares each owned target with the last value it wrote or read back. A difference beyond the hardware rounding (PL1/PL2/psys: 0.2 W) is a foreign change. A changed PL1 time window is one too.
- **First two changes within 60 s:** logged, then the own value is written again.
- **Third change within 60 s:** the supervisor yields. It restores firmware values once, writes nothing more, logs it and shows it in the status file.
- **Known writer (plan L8, maintainer 04.12.2026):** `surface-rapl.service` (package surface-control) writes PL4 = 0 at boot and after
  every suspend (`/usr/libexec/surface-rapl.sh` writes 0 to `intel-rapl:0/constraint_2_power_limit_uw` [C, SB3]). A change of PL4 to 0
  found within 30 s after that unit last started (systemd's `InactiveExitTimestampMonotonic`, CLOCK_MONOTONIC like the daemon's clock) is
  taken as its write: logged as a warning naming the unit, PL4 written again, **not counted** towards the three. Any other value, or 0 later
  than 30 s after the start, counts as before. Reason: quick sleep cycles made the daemon yield for 88 min on 30.11.2026 [M, long-term
  observation]. The unit goes once the daemon replaces it (plan L8). Only on the real root is systemd asked; elsewhere the unit never ran.
- Foreign changes are counted in `control` only. In an emergency a higher value of another writer is taken back and a lower one left (4.2).
- On the MMIO path the MMIO zone's `enabled` (where the daemon set it) and the MSR copy left at its snapshot value count as owned targets too (`kernel-mmio-daemon.md` 10).

## 6. Device profiles (FR-D3)
A profile is a small TOML file in `profiles/`. It holds no limit values (G-2). Fields:
- **Match:**
  - `match.product_name` and/or `match.sku` (one SKU or a list; the device's DMI `product_sku` must be one of them). At least one is needed.
    A profile that matches by SKU wins over one that matches by the product name alone. The Surface Book 3 has both: the 15" by its SKU
    (`surface-book-3-15.toml`), every other variant, the 13" included, by name (`surface-book-3.toml`, `tested` stays false there); the two
    differ only in the match and in `tested` (checked by a test);
  - `blob.source`: `efivar` or a file path (form C devices).
- **Engine and I/O:**
  - `engine.variant`: `classic` or `direct`;
  - `inputs.overrides`: proposed channel-to-source overrides. The Python reference uses its built-in channel mappings; this field has no runtime effect;
  - `inputs.panel_max_nits`: optional;
  - `outputs.pl3`: `false` by default;
  - `outputs.fan_thresholds`: `false` by default; `true` lets the daemon send the fan, PROCHOT and charge-rate temperature thresholds (302-311, `outputs.md` 9). No shipped profile sets it;
  - `outputs.pl4_requires_ec`: `false` by default; `true` refuses control unless the EC inputs on the PL4 path are valid within `outputs.pl4_ec_wait_s` (default 10) of the start (`outputs.md` 3.2). Pro 10 only;
  - `outputs.kernel_fan_profiles`: 1 by default; 1–3 = number of fans the kernel sends the fan profile to (`outputs.md` 9.3). No shipped profile sets it above 1 (Laptop Studio 2: 1 until a kernel with `fan_count` is released);
  - top-level `notes`: lines the report (`note: ...`) and the daemon log print for the device;
  - `outputs.narrow`: optional upper limits per target (FR-S7, only narrowing);
  - `outputs.mmio`: unset or `true` by default (the MMIO path where a writable MMIO zone exists, `kernel-mmio-daemon.md` 2); `false` keeps PL1/PL2 and the window
    on the MSR zone. No shipped profile sets it.
- **Status:** `tested`, `true` when the device was validated against Windows (NFR-1).

The SB3 15" profile is the only tested one in phase 4.

## 7. Suspend and resume (FR-E5, NFR-5)

- `packaging/system-sleep/surface-power` sends `SIGUSR2` before sleep and `SIGUSR1` after resume, only to the
  main process of an active unit. The signal wakes the daemon from its cycle wait.
- Before sleep, the daemon attempts to restore firmware values, including the MMIO copy where applicable, then
  publishes `state: paused`. The hook waits up to 5 s for that state and logs a warning if it times out.
  The state records that the restore attempt finished. Check the journal for restore errors.
- `surface-power-sleep.service` starts the pause before `nvidia-suspend.service`. The daemon makes no NVML or
  helper call as part of the pause, so a held dGPU cap stays in effect. The next sample can reapply or release it.
- After resume, the daemon resets the engine, clears held and last sensor values, requests EC data again and
  takes a new energy reference. The first cycle reapplies the output targets. Signals pending together are processed
  as one resume. If another resume signal is handled in a later cycle, the handler repeats the scheduler reset and clears
  input holds again. The daemon keeps the resumed mode.
- A jump of more than 5 s in `CLOCK_BOOTTIME − CLOCK_MONOTONIC` detects a resume without the hook. It cannot
  restore firmware values before sleep. The thermal actions and their backstop use a jump of more than 1 s to
  recognise a sleep cycle. This also happens after a failed hibernation ([outputs](outputs.md) section 7).
- Tests are in `tests/test_sleep.py`. Five SB3 cycles on 26.11.2026 confirmed the pause before NVIDIA suspend
  [M], including two cycles immediately after a GPU load. Details and failures before the fix are in the
  [sleep history](../archive/supervisor-sleep-history.md).

## 8. Watchdog (FR-S3)
- **systemd watchdog:** `Type=notify`, `WatchdogSec=30`. The loop sends `WATCHDOG=1` after a complete cycle. See the pause and re-arm behaviour below. 30 s lies above the kernel's 20 s limit for freezing tasks: a suspend that hangs in the freezer (seen on the SB3 with a FUSE mount, 16.11.2026) stops the loop for up to 20 s [M].
  The loop can also stall under system-wide memory pressure: on 18.11.2026 a OneDrive client grew to 14 GB, swap filled and the loop missed the watchdog (SIGABRT, 25 min on thermald) [M for the sequence, H for the stall's mechanism]. The unit therefore sets `MemorySwapMax=0`, `MemoryLow=64M` and `OOMScoreAdjust=-500`, and the daemon enables Python's `faulthandler`, so that a hang ended by the watchdog leaves the stacks in the journal.
- **Off during a system sleep [D]:** systemd measures the deadline on `CLOCK_MONOTONIC` [C, systemd v255 `service.c`,
  `service_start_watchdog`]. That clock can run on during s2idle while the daemon is frozen: on the SB3 by 283 s in a sleep of 14 h
  (1.3 – 4.4 s in the eight other cycles of 28.11. – 01.12.2026) [M]. After that sleep the watchdog killed the daemon 30 ms after
  it had logged the resume [M]; that the deadline had passed at the thaw, before the first cycle could send its ping, is [H]. Why
  the clock ran so far is not examined. So `before_sleep` sends `WATCHDOG_USEC=0` after the restore, and `after_resume` first
  sends the unit's interval again, each with `WATCHDOG=1` in the same message. 0 switches the watchdog off, and arming it this way
  starts a full interval [M, temporary user units, systemd 255]. Only after a restore without errors: then a daemon
  that hangs while paused is no longer ended, and the firmware values are in force. After a failed restore the watchdog stays on (a
  warning is logged), so that a kill lets `surface-power-reset` try again. Not covered: a sleep without the hook (7, Fallback). Not yet seen on the device after such a sleep.
- **Restart limits:** `Restart=on-failure` with `StartLimitBurst=3`, `StartLimitIntervalSec=600`. After that the unit stays failed and the device stays on firmware values. `OnFailure=thermald.service` is offered as an option in the unit, not set by default [D].
- **Commands the daemon starts get no notify socket (05.12.2026):** `systemctl` and `busctl` of systemd 255 send `EXIT_STATUS=` to
  `NOTIFY_SOCKET` when they exit [M, SB3, probe with an own socket]; under the unit (`NotifyAccess=main`) systemd dropped those and logged
  "Got notification message from PID …, but reception only permitted for main PID" at each `systemctl show` of plan L8 and each command of
  the thermal actions [M journal]. Every command now runs with the daemon's environment minus `NOTIFY_SOCKET`, `WATCHDOG_USEC` and
  `WATCHDOG_PID` (`actions.child_env`).

## 9. Main loop
Once per second:
1. Read the adapters.
2. Run `scheduler.step(now, inputs)`.
3. Apply the supervisor rules and start the thermal actions (`outputs.md` 7), before anything is written.
4. Apply the outputs, or log them in dry-run.
5. Update the monitor.
6. Notify the watchdog.

The loop sleeps until the next full second on `CLOCK_MONOTONIC`.
