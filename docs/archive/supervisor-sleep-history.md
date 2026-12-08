# Historical notes from supervisor.md

See the [current document](../specs/supervisor.md).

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
