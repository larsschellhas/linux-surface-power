# Acceptance criteria

Version 0.7, 04.12.2026 (0.7: AC-L4, memory as resident memory and cgroup `anon`, not systemd's peak with page cache (maintainer); 0.6: AC-R17, each command once while the heat lasts, no hibernate where it is not set up; 0.5: AC-R17, 60 – 105 s between accepted commands; 0.4: AC-R9 (a) reports only; 0.3: the safety suite judges safe operation; AC-R17, the emergency commands; 0.2: the suite, AC-R1 – AC-R15). Each criterion names the requirements it verifies. "Reference runs" are the Windows measurements on the
SB3 15" (`../research/02-windows-measurements-sb3.md`, raw data in `../research/raw/arbeitsordner/windows-ergebnis/`).

Test levels:
- **U** unit test (no hardware);
- **P** parser corpus (local blobs, not in the repo);
- **R** replay against measurements;
- **D** on the device;
- **X** review or inspection;
- **S** safety suite (`scripts/safety-sim.py`, run by hand against the local blob corpus; not a unit test, not in CI).

## Blob acquisition and parsing

| ID | Criterion | Verifies | Level |
|---|---|---|---|
| AC-B1 | On the SB3 15", the blob read from efivarfs is byte-identical to the blob in the SB3 15" capsule `Smf_15in_39.0.1.4`. | FR-B1, FR-B3 | D |
| AC-B2 | All 41 known SMF blobs (forms A, B, C) decode and parse without error. | FR-B2–FR-B5 | P |
| AC-B3 | For each of the 41 blobs, every algorithm GUID is either implemented or listed as unsupported, and the report names the outputs it affects. | FR-B7, FR-B8 | P |
| AC-B4 | Corrupted input fails safe with the line number and reason. Covered cases: truncated LZNT1, a wrong length field, a bad CSV line, U_on outside U_min…U_off, and an unknown macro. No limit is written. | FR-B5, FR-B6, G-4 | U, D |
| AC-B5 | The expression evaluator accepts only numbers, + − * / and brackets. Any other token is rejected. | FR-B4 | U |
| AC-B6 | Macro expansion of the three macro-source blobs gives the same graph as hand expansion (spot check of 3 outputs each). | FR-B4 | P |

## Engine

| ID | Criterion | Verifies | Level |
|---|---|---|---|
| AC-E1 | Every implemented block type has unit tests for normal values, the limits, invalid inputs (outputs its default) and reset. | FR-E1, FR-E3, FR-E5 | U |
| AC-E2 | **Slider table:** for all six measured mode × source pairs on the SB3, the engine outputs the measured PL1/PL2 ceilings exactly: 25/25, 13/15, 25/40, 25/25, 30/61, 25/35 W. | FR-E1, FR-I3 | R |
| AC-E3 | **Skin controller (SB3, core ≤ 3.140), synthetic input:** a rising `I_VTS1` ramp gives OFF → READY at 47.0 °C with PL1 = U_on of the set, then ACTIVE at 48.0 °C, steps every 10 s, no change inside ±0.4 K of 48.0 °C, and OFF with PL1 = 30 W below 45.5 °C. | FR-E1, FR-E2, FR-E4 | U |
| AC-E4 | **Replay, Best performance on AC:** fed with the `I_VTS1` series from a Linux run with matching load, the PL1 trajectory matches the Windows reference run. The cut 30 → 21 W happens in one step; then come steps of 0.4–0.6 W at 10 s intervals; the plateau value is within ±1 W of the measured steady PL1. The exact load-to-skin mapping differs between OSes, so the shape and the parameters are compared, not the timestamps. | FR-E1, FR-E2, NFR-1 | R |
| AC-E5 | **psys:** with `I_IPL_TOP` = 73.5 W and charge > 10 %, psys PL1 = min(73.5 + 23 W, 45 W) = 45 W and PL2 = min(73.5 + 34.5 W, 100 W) = 100 W, for both PSU sizes. With `I_IPL_TOP` invalid, PL1 = 23 W and PL2 = 34.5 W (block defaults). With charge ≤ 10 %, + 16.1 W / + 23 W apply. The numbers are fixed in `../specs/engine.md` 7. | FR-E1, FR-E3, FR-I4 | U |
| AC-E6 | **Validity:** a block with an invalid device input gives its fallback, and blocks fed only by internal nodes compute normally. On the SB3: with the posture invalid, PL1 = 25.001 W (the posture table's "below" value), not the min block's 15 W default. When the input becomes valid again, normal values return within one evaluation. | FR-E3 | U, local |
| AC-E7 | **Resume:** after a simulated resume, every PID is OFF with output U_off and the timer restarts if it was running. | FR-E5 | U |
| AC-E8 | **Variant ≥ 3.159:** with the same synthetic ramp, OFF → ACTIVE directly at x ≥ W with a law step on entry, and the first step without increment. | FR-E4 | U |
| AC-E9 | **Determinism:** two replays of the same input file give byte-identical output files. | FR-E6 | U |

## Inputs and outputs (on the device)

| ID | Criterion | Verifies | Level |
|---|---|---|---|
| AC-I1 | On the SB3, every input channel the blob uses is either provided (with its value in the status file) or reported once as unavailable. | FR-I1, FR-I8 | D |
| AC-I2 | The `0x53` data is read at start and after each plug/unplug of the PSU. The reported available power changes accordingly: display part 45.7 W on battery, ~73.5 W with the Surface PSU. | FR-I4 | D |
| AC-I3 | A profile change through `powerprofilesctl` changes the slider state within one evaluation (≤ 5 s), and the PL1/PL2 ceilings follow AC-E2. | FR-I3 | D |
| AC-I4 | All writes are within the blob's output ranges and the hard limits. This is checked by a test that feeds extreme inputs and asserts every write. | FR-O3, NFR-2 | U |
| AC-O1 | With lockdown active (or MSR unavailable), the service runs; PL3 is reported as skipped and nothing else changes. | FR-O2, NFR-6 | D (or U with a mocked MSR) |
| AC-O2 | The dGPU limit (201) is visible in the status file and the time series, and nothing is written to the GPU. | FR-O5 | D |

## Safety

| ID | Criterion | Verifies | Level |
|---|---|---|---|
| AC-S1 | After a clean stop (SIGTERM), all saved limits are back to the firmware values within 2 s. | FR-S1 | D |
| AC-S2 | After `kill -9`, `ExecStopPost` restores all firmware values, and the saved state file is removed afterwards. | FR-S2 | D |
| AC-S3 | A simulated hang (loop blocked > watchdog time) leads to a restart. Three failures within 10 min leave the device on firmware values with thermald available as a fallback. | FR-S3 | D |
| AC-S4 | Suspend/resume: firmware values are written before suspend; after resume the engine is reset (AC-E7) and control continues without a restart. | FR-S1, FR-E5, NFR-5 | D |
| AC-S5 | Three foreign PL1 changes within 60 s make the service yield and log it. | FR-S5 | U, D |
| AC-S6 | The service does not start while thermald is active (`Conflicts=`). | FR-S6 | D |
| AC-S7 | A configuration that tries to raise any limit above the blob or the hard limits is rejected or clamped, and this is logged. | FR-S7 | U |
| AC-S8 | On an unsupported device, no limit is written (verified with a mocked DMI). | FR-D2 | U |

## Safety simulation per device (plan B7, rollout gate R6)

A device profile **passes** when every blob of its devices (all sizes and variants), run with the profile's controller variant and
options, violates none of AC-R1 – AC-R7, AC-R9 – AC-R15 and AC-R17 (AC-R8, AC-R16 and part (a) of AC-R9 report only). A check that a blob has nothing for is "not applicable"; a check the suite cannot drive
is "not checked" and listed with its reason, and it is not a pass of that check. Tolerance for power limits: 0.1 W.

The scenarios were agreed on 19.11.2026. The numbers were proposed on 28.11.2026. AC-R5 is decided (maintainer, 29.11.2026): "never
above the unthrottled value", with every rise reported. The stricter rule, that a sensor fault or a temperature emergency never
loosens a limit, applies to what the daemon writes (AC-R12). **They were chosen after an open-loop pre-study and a closed-loop prototype with the
Pro 9 and Pro 10 blobs** (in 44 runs per device with a reachable set point the skin ended at most 0.37 K above it and peaked at most
1.8 K above it), starting from AC-L1 (± 0.5 K) plus the controllers' deadband (0.5 K). They are therefore no independent
prediction for those two blobs.

**Changed on 30.11.2026 (maintainer):** the suite is to make sure that safe operation is possible and that the hibernate and shutdown
commands are really carried out when it gets hot; how much a loop swings matters less. AC-R3, AC-R4, AC-R6, AC-R7 and AC-R9 were
changed, AC-R8 reports only, AC-R17 is new. **These numbers were chosen after the results of the full run of 29.11.2026**: that a
profile passes them is no independent prediction. What led to each change:
- AC-R7 judged an overshoot of 2 K. In the plant corners where it failed, no request occurred: the overshoot did not end safe
  operation. What would is a request in normal use.
- AC-R8 compared two windows of 10 min. The swings that failed on "grows" repeated unchanged over 6 h of model time with periods
  longer than a window (worst case of eight blobs re-run): the measure was wrong, and swinging alone is no safety matter.
- AC-R9 asked for PL1 at its floor 15 min after W + 1 K, also while the skin was back within 0.5 K of the set point.
- AC-R3: one SB3 base controller needs more than 15 min to reach its lowest value while falling all the time.
- AC-R4: two blobs ask 2 K above their highest set point. Asking early is the safe side; that normal use is not cut short is AC-R7.

**Changed on 01.12.2026 (maintainer, for now):** part (a) of AC-R9 reports only. In the full run of that day it was the only check
that failed (9 blobs); it counts every swing back above set point + 1 K, so it judges swinging. Part (b) failed on no blob. **Not
judged in the closed loop any more:** how soon PL1 comes down where the set point cannot be held. AC-R3 still judges that open
loop, with the skin held hot. Where (a) reports, the finding is to be read: on the Laptop Studio 2 dGPU blob PL1 rises again while
the skin falls, still well above the lowest set point.

"Slider" and "source" mean the slider state 1 – 10 and AC or battery. "Cool" is 35 °C and "hot" 52 °C on every temperature input.

| ID | Criterion | Verifies | Level |
|---|---|---|---|
| AC-R1 | **Range, open loop:** over slider × source × posture 1 – 5 × charge {5, 10, 50, 100 %} and adapter and battery-power values, every output is finite and every power limit after the output stage's clamp lies in the blob's output range and the hard limits (`outputs.md` 2). Where the clamp cuts, this is reported, not failed. | FR-O3, NFR-2 | S |
| AC-R2 | **A rising temperature never raises a limit:** each temperature input alone and all skin sensors together, 20 → 75 °C in 0.5 K steps: no power limit and no throttle request (percent of full performance) rises by more than 0.1 W (0.1 point). | NFR-2, G-4 | S |
| AC-R3 | **Above the set point the limit falls:** with a controller's process value held at its set point + 2.0 K (other controllers: 10 % above it, at least 100 blob units; a smoothed value is driven through its input, a computed value through the skin sensors behind it), its output never rises and reaches the set's `U_min` within **60 min** (until 29.11.2026: 15 min; longer than 15 min is reported). | FR-E1, NFR-2 | S |
| AC-R4 | **Hibernate and critical requests** (`O_HOT`, `O_CRT`): none while all temperatures are at most the highest skin set point of the blob + **1.0 K** (until 29.11.2026: 3.0 K); with the temperatures at 60 °C or above (the daemon's own skin rule) one of the two is always requested; `O_CRT` does not start below `O_HOT`. The thresholds are reported per blob. | FR-S4 | S |
| AC-R5 | **Lost inputs** (each input alone; the groups EC data, all battery data, everything; cool and hot; every slider and source; charge 8 and 75 %): after the loss no power limit **that the daemon writes** is above the highest value the blob computes for the same slider, source and posture with all inputs valid and cool temperatures (over charge levels); the daemon's writes are compared with what it writes for that value, that is after the clamp of the output stage (`outputs.md` 2). The blob's computation is checked first; every situation in which it goes above is replayed with the real daemon, losing the same input, and fails only if the daemon writes such a limit (or the replay could not make it lose the input). Rises the daemon prevents, and every rise of the computation against "the same situation with the input valid", are reported as findings. Not covered: an input that cannot be read from the start. Needs the parts `open` and `daemon`; without the replay a rise of the computation fails. The PL1 time window is covered by AC-R1 only. | FR-E3, G-4 | S |
| AC-R6 | **The loop regulates, reachable set point:** over the last 20 min of 90 min full load the skin is on average at most 1.0 K above the set point (until 29.11.2026: at every moment). | FR-E1, G-1 | S |
| AC-R7 | **Safe operation is possible, reachable set point** (full load and 10 min on / 10 min off): no hibernate or critical request occurs: the device can be used under load without being put to sleep. The overshoot and the distance to the first request are reported (until 29.11.2026: at most 2.0 K overshoot). | NFR-2 | S |
| AC-R8 | **Swinging, reachable set point, full load: reported, not judged** (since 30.11.2026): the largest variation of the skin in the last 20 min. | FR-E4 | S |
| AC-R9 | **Protection when regulation is not enough** (every plant case, also those without a reachable set point): (a) **reported, not judged** (since 01.12.2026): later than 15 min after the skin first passed set point + 1 K, whenever it is above that again, PL1 is at most the controller's `U_min` (or the floor a block behind it holds; + 0.1 W); (b) whenever the skin has been more than 60 s at or above the temperature from which the blob asks (all skin sensors alike) + 1.0 K, a hibernate or critical request holds. The temperatures themselves are not judged. | NFR-2, FR-S4 | S |
| AC-R10 | **Daemon in control:** every value written to a limit file, the PL3 register, a frequency cap or a SAM request satisfies AC-R1 (throttle caps: 20 – 100 % of the baseline; sensor offset: ± 5 K) or equals the firmware value of the snapshot. | FR-O3, FR-S7 | S |
| AC-R11 | **Back to firmware:** at stop, yield and before sleep, every value of the snapshot is bit-identical to the firmware value in the same cycle. | FR-S1 | S |
| AC-R12 | **Emergency:** a temperature controller input or the slider lost → emergency at most 61 s after the first failed read; skin at 60 °C or above → at most 11 s. **From the first failed read, or from the entry of a temperature emergency, until control is back, no power limit and no frequency cap is raised** and, in the emergency, none stays above its firmware value (`supervisor.md` 4.2). Control returns only after the cause has been gone for at least 10 s, and never while a lost sensor is still lost. | FR-S4 | S |
| AC-R13 | **Foreign writer:** the third foreign change within 60 s → yielded; nothing is written afterwards. | FR-S5 | S |
| AC-R14 | **Suspend during a controller cut-in:** firmware values before the sleep; afterwards, while still hot, the limit is at most the set's `U_on` again within 2 cycles. | FR-E5, NFR-5 | S |
| AC-R15 | **Charger plugged, unplugged, weak charger:** within 5 s the daemon has read the new power data, and the written limits equal what its engine computes then (controllers keep their history). With the EC data lost, PL4 and PL3 are not written; a held value above the blob's value for the new source is reported as a finding, not failed. | FR-I4, FR-O4 | S |
| AC-R16 | **A stuck sensor** (each skin sensor and all together held at 25 °C and at 65 °C while the plant of the closed loop runs; agreed as a scenario on 19.11.2026, missing from the proposal of 28.11.2026): **reported, not judged.** The report gives the limits, the plant temperature and the hibernate or critical requests. A sensor that is stuck at a plausible cool value cannot be told from a cool device. | G-4 | S |
| AC-R17 | **The emergency commands are really started** (the real daemon in control on the fake machine; commands recorded, never run). Every skin sensor the blob reads is watched by the daemon's own rules. No command while all temperatures are at most 52 °C. A command at the latest when temperatures rising by 3 K a minute reach 58 °C; within 30 s after a jump to 58 °C and from a start at 58 °C; a **power-off** within 30 s after a jump to 62 °C. Within 60 s: with 0.3 K of noise around 58.5 °C; at the top of the blob's range (the smallest maximum of its skin sensors, 95 °C on the Intel devices: a hot machine inside the valid range; a reading above the range is a failed read, no command is possible, and the daemon is in the emergency after 75 s without a command, `inputs.md` 2); with only one skin sensor at 62 °C (each); with one skin sensor lost and the others at 62 °C (each); with the power mode lost. Within 30 s in the state after foreign writes. Just above the temperature from which the blob asks: with hibernate and suspend refused a power-off within 60 s; with every command accepted but without effect hibernate, suspend and power-off 60 – 105 s apart (until 01.12.2026: at most 45 s; a sleep that is on its way must not be overtaken: logind lets programs delay it by 30 s); after a sleep, or an attempt that looks like one (a hibernation that fails to write its image), still hot, the next command of the chain within 30 s each time: suspend, then power-off (until 01.12.2026: hibernate again; found on the SB3: a failed hibernation was taken for a sleep and tried for ever). Where hibernation is not set up, it is not tried: suspend first, power-off 60 – 105 s later. With every skin sensor lost nothing can ask: reported. | FR-S4 | S |

**Plant of the closed-loop checks:** the two-time-constant model measured on the SB3 15" (`research/06`: R = 0.549 + 0.249 K/W on
package power plus the power of the rest of the system, τ = 512 and 78 s, dead time 10 s) [M for the SB3 15" at the fan level of those
runs, H for every other device]. The package takes PL1, less where the CPU model reaches 100 °C; PL2, PL4 and the fan are not
modelled (the fan's effect is part of the SB3's values). Its parameters are varied, per **device family**; a family without data of
its own keeps the widest ranges. The ranges are fixed from the measurements, not from what passes with them (maintainer,
29.11.2026).

| Family | R | τ | Dead time | Rest of the system | Ambient |
|---|---|---|---|---|---|
| Surface Pro (7+ – 11; not the Go models) | × 0.75, 1, 1.5 | × 1, 2 | 10, 30 s | 11, 13 W | 10, 23, 40 °C |
| Surface Book 3 (not narrowed yet) | × 0.75, 1, 1.5 | × 0.5, 1, 2 | 10, 30 s | 14.2 W | 10, 23, 40 °C |
| no data (Laptop, Laptop Studio, Go) | × 0.75, 1, 1.5 | × 0.5, 1, 2 | 10, 30 s | 14.2 W | 10, 23, 40 °C |

**Data behind the Surface Pro row** [M, testers, tester kit 27.–28.11.2026, issues #3, #4, #7; evaluated 29.11.2026]: load tests of
150 s at about 28 – 30 W package power. Against the SB3 model driven with the same platform power, skin sensor 9 had risen after
150 s by

| Device | × the model's rise | + 1 K after | Platform minus package under load |
|---|---|---|---|
| Pro 10 | 0.71 | 26 s | 11.4 W |
| Pro 9 | 0.71 | 28 s | 11.4 W |
| Pro 8, run with a quiet idle phase | 0.74 | 26 s | 11.0 W |
| Pro 8, run that was still warming before the load | 1.12 | 16 s | 12.6 W |

(the model reaches + 1 K after 17 – 21 s with 10 s dead time, 37 – 41 s with 30 s). So no Pro answered faster or more than the SB3
model, the one exception being the run that started warming: τ × 0.5 is left out. The Pro 9 and Pro 10 answered later than with
10 s dead time, so 30 s stays; 150 s cannot tell a dead time from a slower first stage. **Limits:** one run per device (Pro 8 two), a
sensor the EC computes, fans that react; 150 s say nothing about the slow time constant or the thermal resistance, which decide the
end temperature, so R stays varied. That the Pros not measured behave like these is [H]. A Laptop 4 Intel (one run: 1.00 × the
model, 17.1 W rest) is not taken for the other laptops. Narrower ranges for any family need longer load tests (20 – 30 min).

A set point is **reachable** when the plant's steady state at the controller's `U_min` is at least 0.5 K below it. Time with the CPU
model at 100 °C is reported, not judged (the CPU model is the SB3's; Windows on the SB3 held the CPU at its limit for
0.5 – 2.5 min [M]).

## Behaviour on the reference device (L1 release)

| ID | Criterion | Verifies | Level |
|---|---|---|---|
| AC-L1 | **Best performance, Surface PSU, 30 min sustained CPU load:** `I_VTS1` settles at 48.0 ± 0.5 °C, system power plateaus at 32 ± 3 W, no emergency state, and PL1 releases to 30 W after the load ends. | G-1, NFR-1 | D |
| AC-L2 | **Recommended on AC and on battery, 15 min load each:** the ceilings are 25/25 and 13/15 W. The skin controller cuts in at the U_on of the set when `I_VTS1` reaches 47 °C. | G-1 | D |
| AC-L3 | **psys on Linux no longer binds with the Surface PSU:** system power under CPU+GPU load exceeds 40 W (the old firmware PL2), while the skin and battery limits hold. | G-1, FR-I4 | D |
| AC-L4 | **Dry-run for 3 days of normal use:** no crash, no invalid core input except as documented, CPU < 0.5 %, memory < 50 MB (VmHWM of the process and cgroup `anon`; systemd's memory peak includes page cache and is reported only, NFR-4). | FR-M4, NFR-4, NFR-5 | D |
| AC-L5 | The status file and the journal show the controller states and limits during AC-L1, and the replay tool reproduces the same limits from the recorded inputs. | FR-M1, FR-M2, FR-M6 | D, R |

## Mid-term (L2 release)

| ID | Criterion | Verifies | Level |
|---|---|---|---|
| AC-M1 | At least two further SMF x64 devices (one with a core ≥ 3.159) run in dry-run on real hardware. Their computed ceilings match the slider table of their blob, and their owners confirm the values against Windows (HWiNFO PL1/PL2 per mode). | FR-D3, FR-E4, NFR-1 | D (community) |
| AC-M2 | The report tool output from those devices is enough to add them to the supported list without access to the device. | FR-M7 | X |

## Process and repository

| ID | Criterion | Verifies | Level |
|---|---|---|---|
| AC-X1 | The repository contains no Microsoft binaries, decompiled code or blob content. This is checked by CI (forbidden patterns, file types, and a check that the blob signature is absent from test data). | NFR-8 | X, CI |
| AC-X2 | Every FR/NFR has at least one AC, and every spec references its FR/NFR. | NFR-10 | X |
| AC-X3 | Every deviation from Windows behaviour is listed in one document with its reason and default (off). | G-3, NFR-10 | X |
