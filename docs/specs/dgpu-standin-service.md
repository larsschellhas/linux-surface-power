# Spec: the dGPU stand-in under the daemon's unit (B15): clock helper and idle gate

Version 0.6. Implemented and checked under the installed units on the SB3 15" on 26.11.2026.
The helper implements B15 and the stand-in described in [output adapters section 6](outputs.md#6-dgpu-stand-in-through-a-clock-cap-opt-in-do-1-idea-i-4).
The [validation history](../archive/dgpu-standin-validation.md) contains the original unit failure,
measurements M1–M4 and the decision about M5. Markers are as in `blob-format.md`.

## 1. Scope

The SB3 uses a graphics-clock cap to approximate the blob’s dGPU power target. The daemon keeps its existing
capabilities. The helper owns the privileged clock operations and the idle gate controls when the daemon samples the GPU.

## 3. Overview [D]
```
blob ─► output 201 (W) ─► surface-powerd (unchanged rights)
                            │  idle gate (section 4): may NVML be opened now?
                            │  NVML read: power, clock, utilisation
                            │  control law (outputs.md 6)
                            └─ "cap 1290" / "reset" ──► surface-gpu-clockd (CAP_SYS_ADMIN) ──► NVML locked clocks
```
Reading stays in the daemon: power, clock, utilisation and temperature are readable under its unit's capabilities and sandbox [M, archived 9.2]. Only the two
privileged calls move into a separate service.

## 4. Idle gate: no search for clients [D]
It replaces `ClientProbe` for the stand-in and for the dGPU sensors. `CAP_SYS_PTRACE` is needed nowhere.

**Premise [M, archived 9.1]:** sampling keeps an otherwise idle GPU awake, in one open session as with a new session per sample. An open session without further queries does not.

**Why not the base temperature (considered 26.11.2026):** only controller 4 reads sensor 609. The slider, posture, adapter and budget branches limit
the dGPU with a cold base (SB3: 50 W on AC, 25 W lid closed, 35 W battery saver) [C blob, M]. In the run of 26.11. the 50 W limit applied from the
first second, controller 4 was READY after 2 min.

| State | Entered | NVML | Leaves to |
|---|---|---|---|
| **asleep** | `power/runtime_status` reads `suspended` | no NVML calls | **sampling** at once when the status is no longer `suspended` |
| **sampling** | GPU awake | one session, a sample every 2 s | **quiet** after `IDLE_SAMPLES` idle samples in a row; **asleep** |
| **quiet** | idle in sampling | closed | **asleep** when the GPU suspends; **sampling** after `QUIET_MS` if it is still awake |
| **gone** | no `power/runtime_status` (base detached) | closed | **sampling** or **asleep** when a device is back |

- Reading `power/runtime_status` needs no capability and does not wake the GPU and does not keep it awake [M, archived 9.1]. It is read every daemon cycle.
- **Close before the pause, then no NVML call at all.** In M2b the GPU slept with the session still open, and the later `nvmlShutdown` woke it again [M]. The gate closes the session on the cycle after the last idle sample if the GPU is still awake. If it has already suspended, the gate leaves the session alone. In **quiet** and **asleep** it makes no NVML calls.
- **Idle sample:** GPU utilisation ≤ `IDLE_UTIL` %, and power below `T − 2 W`. A sample above the target is never idle.
- **Values:** `QUIET_MS` = 35 000 (sleep delay after the last query at most 21.5 s [M], margin above 50 %). First values [H, M5]: `IDLE_SAMPLES` = 5, `IDLE_UTIL` = 1.
- **gone:** the daemon forgets its cap (a re-added device is treated as uncapped [H, M4]), looks the PCI address up again, and does not disable
  the stand-in.
- **dGPU sensors** (`inputs.md` 8.10): asleep reads 0 W with an invalid temperature (as today); quiet keeps the last sample; gone is invalid.

**What this accepts:**
- A load that starts during **quiet** on a GPU that never slept runs for at most `QUIET_MS` with the cap as it is: the last one, or none if
  none was set since the driver was loaded.
- A new target (lid closed, slider) reaches a sleeping or quiet GPU at the next sample. The cap stays in force across D3cold [M, `research/08`].
- A program that only holds the device (GNOME Resources) no longer makes the daemon sample forever. Whether the GPU then sleeps is up to that program.
- Work that shows no GPU utilisation (video decode or encode alone [H]) counts as idle only while its power is below `T − 2 W`.

## 5. The clock helper `surface-gpu-clockd` [D]
### 5.1 Task
Set or remove the graphics-clock cap of the first NVIDIA display controller. Nothing else: no blob, no EC, no sysfs writes, no network, no
configuration file, no measurement, no control law. Standard library and the NVML wrapper only.

### 5.2 Interface
- Unix stream socket `/run/surface-gpu-clock/sock`, owner root, mode 0600, created through systemd socket activation (`surface-gpu-clockd.socket`).
- The peer must have UID 0 (`SO_PEERCRED`). Root processes cannot be told apart; the socket does not claim to admit only the daemon.
- One request per connection, one line of ASCII, at most 32 bytes; one answer line. Anything else is refused and the connection closed.

| Request | Action | Answer |
|---|---|---|
| `ping` | none; does **not** open NVML (never wakes the GPU) | `ok 1` (protocol version) |
| `cap <mhz>` | decimal integer; refused below 300 or above the GPU's maximum graphics clock; sets the locked-clock range 300 … mhz | `ok` |
| `reset` | removes the locked clocks | `ok` |
| any failure | – | `error <kind> <text>` with `kind` one of `request`, `range`, `permission`, `no-gpu`, `nvml` |

- NVML is opened for the one call and closed. Requests are served one after another; an idle connection is dropped after 2 s.
- The helper can only lower the clock or give it back. It cannot raise a clock or power limit above the driver's own.
- It logs every refused request and every NVML error; successful caps are not logged one by one.

### 5.3 Unit
Measured as a whole on the SB3 [M, archived 9.2]; with exactly these lines the cap can be set and removed:
```
CapabilityBoundingSet=CAP_SYS_ADMIN
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
PrivateNetwork=yes
RestrictAddressFamilies=AF_UNIX
RestrictNamespaces=yes
RestrictRealtime=yes
RestrictSUIDSGID=yes
ProtectKernelModules=yes
ProtectKernelTunables=yes
ProtectKernelLogs=yes
ProtectControlGroups=yes
ProtectClock=yes
ProtectHostname=yes
ProtectProc=invisible
ProcSubset=pid
LockPersonality=yes
MemoryDenyWriteExecute=yes
SystemCallArchitectures=native
SystemCallFilter=@system-service
SystemCallFilter=~@mount @module @reboot @swap @debug @raw-io @obsolete
DevicePolicy=closed
DeviceAllow=/dev/nvidia0 rw
DeviceAllow=/dev/nvidiactl rw
InaccessiblePaths=-/sys/firmware/efi/efivars -/dev/surface
MemoryMax=64M
```
- `CAP_SYS_ADMIN` alone is enough; `CAP_DAC_OVERRIDE` and `CAP_SYS_RAWIO` are not needed [M].
- **The helper runs as root.** With `DynamicUser=yes` and `CAP_SYS_ADMIN` as an ambient capability the call returns 4 [M]; why is not shown [H].
- The socket server is not part of the measurement; `AF_UNIX` stays allowed. M3 shows that the lines are compatible with NVML; that each of them
  takes effect is not tested here. The archived device test checks efivars, `/dev/surface` and other device nodes from inside the unit.
- Other NVIDIA devices, driver versions and distributions may need other lines: a failing call is reported (6, 7), not silent.

**Remaining risk, stated plainly:** `CAP_SYS_ADMIN` is very broad. A flaw that lets an attacker run code inside the helper is serious despite the
sandbox. The protection is the size of the code and of its input: one short line from root only. A daemon with `CAP_SYS_ADMIN` would instead
hold it next to the blob parser, the EC transport and all other outputs.

## 6. Daemon side [D]
- **Start:** in control mode with an active, non-observe-only stand-in, the daemon sends `ping` with a 5 s timeout. Without a helper the stand-in is off for this run, with one warning that names the
  reason. The dGPU target still names the stand-in and reports why it is off. The other limits are controlled as with a missing dGPU input (`supervisor.md` 2.5).
- **Setting:** the control law sends `cap` only when the value changes, and `reset` where `outputs.md` 6 releases. Time-out 1 s per request; the
  loop must stay well inside the watchdog time.
- **Errors:** `permission`, `request`, `range`: the stand-in is off for the rest of the run (a defect or a setup fault). `no-gpu`, `nvml`, socket
  errors and time-outs: logged, tried again at the next sample; off after 5 in a row. A device that goes to **gone** resets the count.
- **Stop and crash:** before the first `cap` the daemon writes a marker `gpu-cap` into its run directory and removes it after a successful
  `reset`. `surface-power-reset` sends `reset` if the marker exists, after a kill. If the helper fails, the reset tool still restores the snapshot, retains the marker and returns an error.
- **Stop order (29.11.2026):** the daemon's unit is ordered `After=` the helper's socket **and its service**, so a stop of both stops the daemon
  first (systemd stops in the reverse of the start order, `systemd.unit(5)`). With the socket alone both stopped at once at the shutdown of
  27.11.2026 19:46 on the SB3: the daemon's `reset` got `Connection reset by peer`, `surface-power-reset` exited with 1, the unit failed and
  triggered `OnFailure=thermald.service`, which systemd refused during the shutdown [M journal]. At that time a cap of 1320 MHz was held with the
  GPU asleep [M time series]. Unit test in `tests/test_gpuclockd.py`; not yet tested on the device.
- **Sleep:** the daemon pauses before `nvidia-suspend.service` (B16, [supervisor section 7](supervisor.md)). It leaves the cap set
  and makes no NVML or helper call during the pause. The next sample after resume sends the cap or its removal again.
- **Release failures:** only a permanent error (6, errors) or five in a row end the stand-in; until then the cap stays remembered and marked.
- **Sampling errors (B27):** five failed samples in a row end the stand-in for now, not for the run: it tries again every minute through the gate
  and comes back at the first good sample (`outputs.md` 6, failures). A release failure and a permanent error stay as they were.
- **Dry-run and observe-only** (`outputs.md` 6.2): the gate and the readings as above; the daemon does not contact the helper.

## 7. Saying that it does not act (G4) [D]
- Status `dgpu`: `gate` (asleep, sampling, quiet, gone), `helper` (ok or the error), `cap_mhz`, `power_w`, `target_w`, `acting` (false with a reason).
- The output's target text says "clock-cap stand-in, off: <reason>" when it cannot act.
- Time series: columns `dgpu.gate`, `dgpu.cap_mhz`, `dgpu.power_w`. These columns record live observations alongside the computed limit.
- Warning, once per run: in sampling, `P > T + 5 W` for 30 s although a cap was sent ("the cap has no effect").

## 8. Packaging
`surface-gpu-clockd.service` and `.socket` next to the daemon's units; the daemon's unit gets `Wants=` and `After=` on the socket. The helper is
installed and enabled only for the stand-in; without an NVIDIA GPU its socket stays unused. The daemon's `CapabilityBoundingSet` is unchanged.
The dry-run unit needs no helper.
The installers from a checkout (`tools.md`) install it only where the device's blob has output 201 (`tools/dgpu_output.py`), so that the
choice does not depend on whether a Surface Book's base is attached at that moment; where the blob cannot be read, they install it.

## 9. Hardware checks

On the SB3 15", the installed-unit test verified the helper could set the cap, and system sleep and detach passed on re-test.
The [validation history](../archive/dgpu-standin-validation.md) records the measurements. The [SB3 clock-cap notes](../knowledge/sb3-dgpu-clock.md) track later measurements, including battery
behaviour. M5 was not pursued, so the idle thresholds remain [H].

## 10. Tests
**Fake sysfs, fake NVML, fake helper socket** (written first):
- Gate: no NVML while suspended; sample at once on wake; quiet after `IDLE_SAMPLES`; no NVML during quiet; back after `QUIET_MS`; a sample above
  the target is never idle; gone forgets the cap and does not disable the stand-in.
- Helper protocol: every refusal of 5.2 (length, garbage, range, second line, peer not root); `ping` opens no NVML; one call per request.
- Daemon: no helper → stand-in off, reason in log and status, control of the other limits; error kinds of 6; marker and reset tool;
  warning "the cap has no effect"; series columns.

**On the device, under the installed units** (not as plain root): a scripted GPU load; pass if the mean power of the last 5 minutes is within
2 W of the target, the cap is gone after a stop and after `SIGKILL` of the daemon, and the GPU reaches D3cold after the load with no other
holder. **Rule [D]:** an output counts as "checked on the device" only after a test under the shipped unit.

