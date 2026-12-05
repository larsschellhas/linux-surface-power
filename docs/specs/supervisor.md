# Spec: supervisor

Version 0.7, 05.12.2026 (0.7: section 8, commands get no notify socket; 0.6: section 5, the PL4 write of `surface-rapl.service` is logged but not counted (plan L8); the start line names SKU and profile file, `monitoring.md`; 0.5: section 4.2, an emergency only lowers limits; `yielded` stays `yielded`; a temperature emergency recovers on readings only; 0.4: section 4, held sensor values, `inputs.md` 7.1; 0.3: section 7, the restore before sleep is waited for, B16; 0.2: absent inputs, 2.5 and 4.1, work package B13). Implements FR-D1 – FR-D3, FR-S1 – FR-S7, FR-M4, NFR-5. Tests: AC-S1 – AC-S8. Markers as in `blob-format.md`.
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
         emergency (firmware values) ───────┘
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
5. **Missing inputs:** the daemon reports every input the blob reads but this system never provides. Each one is checked against the outputs it can reach, directly or through internal nodes:
   - **It reaches only log-only outputs:** allowed. Their controllers stay OFF.
   - **Absent inputs (4.1)** are classified the same way, with one difference: the thermal actions (`110DF2A4/1, /2`) do not count as written for them. On the SB3
     the base sensors 605/609 reach only the dGPU limit and the thermal actions [C], so a start with the base detached is allowed (approved by the
     maintainer 25.11.2026); the dGPU stand-in waits for 609
     and starts when it is back. (Before 25.11.2026 a missing base sensor was "unavailable" and the thermal actions forced dry-run, contrary to this text.)
   - **It reaches a limit that Linux writes:** control is not allowed, only dry-run, and the reason is logged. An output classified as not needed
     (`outputs.md` 10) is not written and does not count (corrected 25.11.2026; before, `110DF2A4/3` blocked several devices). Otherwise the blob would run on a fallback that is meant for a lost sensor, not for normal operation.
   - **Documented deviation with a Windows fallback:** never blocks control. This is the case for the display brightness (DV-3).
   - **Gets a Linux target later:** once an output gets one (e.g. a dGPU stand-in), its inputs become required automatically.
6. **Outputs without a Linux path (2.6) [D]:** control is allowed only when every output of the blob is written: a powercap or MSR
   target, the dGPU stand-in, a thermal action, a frequency cap for a throttle request, or a fan and charging output with a path on this
   machine: a SAM request through the debug device (root and `surface_aggregator_cdev`), or the kernel's own path for 201 and 301
   (`outputs.md` 9), or an output that needs none, with evidence (`outputs.md` 10). Otherwise the blob would regulate, for example, the CPU while its fan,
   throttle or safety outputs go nowhere. The daemon then runs in dry-run and logs the outputs. `--allow-partial-outputs` overrides
   this for field tests; the status file lists the outputs in `outputs_without_linux_path`.
7. **Conflicts:** if thermald is active (`systemctl is-active thermald`, or its D-Bus name), the daemon refuses to start (FR-S6). systemd `Conflicts=` together with `After=thermald.service` normally prevents this (`Conflicts=` alone does not order the stop before the start: on 18.11.2026 a restart found thermald still running, `OnFailure=` started it again and the daemon stayed off for 25 min [M]). In every mode, the daemon logs a warning and writes `competing_writers` to the status file while thermald, tuned, TLP or power-profiles-daemon runs (checked at start and every 60 s): they write limits too, so the sysfs values of a dry-run differ from the computed ones. `surface-power-report` prints the same warning.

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
These do not depend on the blob. They are generous, so that Windows-parity behaviour never triggers them.

| Rule | Trigger | Recovery |
|---|---|---|
| Skin hot | any SAM skin sensor the blob reads (`2E8B14C2/501-699`), or a temperature behind a controller, ≥ 60 °C for 10 s | below 55 °C for 60 s |
| CPU hot | package temperature ≥ 105 °C for 10 s (TjMax is 100 °C on the SB3; the hardware already throttles there) | below 95 °C for 60 s |
| Core inputs lost | a controller input, a temperature behind a computed controller input, or the slider stays invalid or held for 60 s while its source is present. A held value (`inputs.md` 7.1, 7.2: the last value of a temperature sensor or of the power mode that cannot be read) counts like an invalid one. Inputs this system does not provide from the start and absent inputs (4.1) do not count; their controllers stay OFF and the blob runs on its block defaults. An absent input that reaches a written limit counts as lost | valid and not held again for 10 s, or the input becomes absent |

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
- **Lost:** a channel whose source device is present but whose reads fail (e.g. `EIO`). It keeps its last value for 60 s (`inputs.md` 7.1) and counts from the first failed read (60 s, then emergency).
- **Look-up:** the input adapter looks a missing or vanished base source up again, at most every 5 s, and takes only a `surface_thermal` device with SSAM category `03`
  and target `02`; the kernel may give the re-created device another hwmon index and the old index to another device (7.3.6-1-surface: `hwmon5` → `hwmon11`, `hwmon5`
  then a fan [M, 24.11.2026]). A source that is back is read at once; the transition is logged once.
- **Emergency:** a running emergency ends 10 s after its inputs are valid or absent (maintainer's decision B13-7, 24.11.2026).
- **Reach:** an absent input that reaches a written limit (2.5, without the thermal actions) counts as lost; for the SB3 the base sensors reach no limit [C].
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
  - `inputs.overrides`: channel → source, for example a different hwmon sensor;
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
The reference implementation uses only the Python standard library, so it does not listen on D-Bus. A systemd sleep hook
(`packaging/system-sleep/surface-power`) sends `SIGUSR2` before sleep and `SIGUSR1` after resume [D].
- **Before sleep:** `SIGUSR2` (logind `PrepareForSleep(true)` in a later version) → restore the firmware values, pause the loop, confirm it in the status file.
- **After resume:** `SIGUSR1` →
  1. `engine.reset()`;
  2. forget held and last sensor values (`inputs.md` 7.1), request EC data (`inputs.md` 6);
  3. a fresh energy reference for power readings;
  4. continue.
- **The dGPU is not touched before sleep (26.11.2026):** the sleep hook runs after `nvidia-suspend.service`, where a call to the NVIDIA
  driver hangs until the resume. On the SB3 the release of the clock cap there held up the whole restore: the daemon logged `paused` only
  after the resume [M]. The cap stays; after the resume it is sent again (`dgpu-standin-service.md` 6).
- **The pause comes before `nvidia-suspend.service` (B16, second part, 26.11.2026):** with the idle gate the daemon talks to the GPU, and
  `nvidia-suspend.service` wakes it before suspending the driver. In the first series test (wheel with the first part, 26.11.2026 17:20) the
  signal was sent right after that service, the daemon did not take it for the whole 5 s the hook waited, in three of three cycles read, and
  logged `paused` only after the resume [M]. Most likely it was stuck in an NVML call made when it saw the GPU awake [H, the daemon's state
  during the wait was not recorded; the hook records it now]. The unit `surface-power-sleep.service` (`Before=sleep.target`,
  `Before=nvidia-suspend.service` …, `StopWhenUnneeded=yes`) runs the hook's `pre` first and its `post` when the sleep is over or given up. A
  second sleep or resume signal changes nothing.
  **On the SB3 (wheel `8852f9a4…`, 26.11.2026 17:56) [M]:** three s2idle cycles with the GPU idle: `paused` and the restore 1 ms after the signal,
  both before `Starting nvidia-suspend`; the hook's second signal changed nothing; control and the stand-in back after each resume. This fits the
  explanation above but does not show where the daemon was stuck before. Two further cycles right after a GPU load (cap set until the load ended, GPU awake, 18:01) passed the same way: restore 4 ms and 1 ms after
  the signal, before `nvidia-suspend`. The second resume signal
  (the unit's stop) comes after `surface-rapl.service`; in two of the three cycles the daemon logged the unit's PL4 write as a foreign change
  and wrote PL4 again (plan L8: until 04.12.2026 such lines counted towards the three within 60 s that make the daemon yield; since then they are logged and not counted, section 5).
- **The restore before sleep is waited for (B16, 26.11.2026):**
  - The daemon's wait between two cycles ends at once on a signal (`signal.set_wakeup_fd`). Before, `time.sleep` went on after the signal
    handler [C] while the hook waited 1 s and returned: signal to `paused` took 0.1 – 0.9 s in twelve cycles, and in two cycles of 26.11.2026
    the line came only after the resume, so nothing was restored before sleep [M; one explained by the GPU release, the other not [H]].
  - After the restore the daemon writes its status with `state: paused` and logs the time since the signal.
  - The hook signals only an active unit, before and after the sleep, and only its main process (`--kill-who=main`). Before
    29.11.2026 the resume signal also reached `surface-power-reset`, running as `ExecStopPost` after a watchdog kill, and ended
    it (`status=10/USR1`) [M, SB3]. A unit that is starting is not signalled either: its signal handlers are not installed yet [C].
  - The hook returns when the status says `paused`, after 5 s at the latest; then it says in the journal that
    the values may not be restored. A hanging daemon never blocks a sleep.
  - Tests `tests/test_sleep.py` (signal wake-up, confirmation, the real loop in its own process: below 0.4 s; with the old wait up to 0.74 s),
    the hook with a fake `systemctl`. Not yet tested on the device.
- **MMIO path:** the restore before sleep includes the MMIO copy; after the resume the first cycle writes it again (`kernel-mmio-daemon.md` 7).
- **Fallback:** without the hook, a `CLOCK_BOOTTIME − CLOCK_MONOTONIC` jump of more than 5 s counts as a resume [D]. In that case
  the firmware values are not restored before sleep.
- **Real sleep:** a jump of more than 1 s of the same two clocks tells the thermal actions and the backstop that the machine has slept A hibernation that failed makes the same jump, so the thermal actions take it only as "that command had its turn" (`outputs.md` 7).
  (`outputs.md` 7); a resume signal alone does not.

## 8. Watchdog (FR-S3)
- **systemd watchdog:** `Type=notify`, `WatchdogSec=30`. The loop sends `WATCHDOG=1` once per cycle, only after a complete cycle, and also while paused for sleep. 30 s lies above the kernel's 20 s limit for freezing tasks: a suspend that hangs in the freezer (seen on the SB3 with a FUSE mount, 16.11.2026) stops the loop for up to 20 s [M].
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
