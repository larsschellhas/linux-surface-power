# Historical notes from tester-kit.md

See the [current document](../specs/tester-kit.md).

# Spec: tester kit (one command for a device check)

Version 0.6, 06.12.2026 (0.6: S5 also writes PL2 and the PL1 window, the report names the thermal framework, 6.5, 9.1, 11; 0.5: build steps K1–K6 implemented; where the build differs from the design of 0.4, the text below says what is built).
**State:** implemented and tested on a simulated machine (`tests/test_kit_run.py`, `test_kit_parts.py`, `test_check_eval.py`, `test_module_guard.py`).
On the Surface Book 3 without root: the module builds against 7.3.6-1-surface, the replay of `check-eval.py` equals the running daemon's six computed
limits, and the kit's start up to its last question behaves as described [M, 27.11.2026]. **With root on the Surface Book 3, 27.11.2026 [M]:**
S1–S5 all passed in one run (S2: package power steady at 11.37 W at the platform limit 25 W; S3: zone equals the register; S4: unchanged; S5: with the
MMIO PL1 at 8 W the package held 8.07 W, each write changed only its bits, after the unload the register was bit-identical and 12.1 W were back; no
kernel warning, no new taint). Ctrl+C (idle phase) and SIGKILL (in the load, watchdog) undid everything. SIGKILL during the first write (module loaded): the watchdog unloaded the module within about 4 s and a later
run's own read of the register showed the firmware value; the leftover markers then locked S5 only, while S3 and S4 passed again. That completes the
check of 6.2 ("before testers get it"). **Not run on any device:** S4 and S5 on a copy the firmware has switched on (simulation only, 6.2), the
signing cases A, C and D, builds with clang, distributions other than Ubuntu's family. Wish of the maintainer (25.11. and 27.11.2026): a tester runs one script with `sudo`; it
does every check the device needs as automatically as possible, runs the tests cleanly, and delivers all the data we need. Markers as in
`blob-format.md`.

### 4.2 What 0.2 did not deliver [C]; all addressed in 0.3
- Only PL1/PL2 are shown. PL4, PL3, psys, their windows and the raw registers are missing, so the firmware state (procedure step 10) is incomplete.
- Nothing watches the limits during the run. The two Pro 10 runs of #3, with and without the tester's own PL4 service, agree in every reported value.
- The dry-run keeps `state`, `pl_path` and the invalid inputs. The input values and computed outputs are thrown away, so measurement against expectation
  (step 11) is impossible.
- With the kernel attributes, EC values are not printed, and the report calls the inputs "provided" because the attributes exist, not because a value was read.
- The zone comparison leaves out the time window and the energy counter.
- The module test runs next to thermald. With an MMIO zone, thermald 2.5.6 in adaptive mode writes `enabled=0` to the MSR copy at its start
  (`../knowledge/rapl-power-limits.md` 6) [C]; whether a running thermald reacts to a zone that appears is [H]. Test plan rule KM-13 stops it.
- The kernel's MSR and machine-check lines come from `dmesg`, whose older lines can be gone: two lines of the run of 11:47 on the SB3 were missing from the
  run of 11:52 in the same boot [M]; that the ring buffer had dropped them is [H]. The journal of the current boot is the better source (matters for F10).
- No load: no report says which limit is actually in force on the device.

## 10. Decisions of the maintainer (27.11.2026)
| ID | Question | Decision |
|---|---|---|
| E1 | Signing: may the kit help enrol a key (8), changing decision 2 of 25.11.2026 ("no new MOK is enrolled")? | Yes, as proposed: case A needs no key; the setup is a separate command that the tester runs. Before it is built: the key restriction is checked |
| E2 | May the kit stop the writers for the measurement and start them again (6.4)? | Yes, asked once, with the watchdog of 7 |
| E3 | Who releases the module and write stages? | **Not the maintainer per device:** the unlock chain (6.2), with what is known about the model and a disclaimer (6.3). Replaces the proposed release table and release order |
| E4 | Computed limits and sensor values in the public result (9.1)? | Yes |

E1, E2 and E4 were accepted with the concept as a whole ("grundsätzlich klingt das gut"), E3 was changed. Decisions of 25.11.2026 that stay: module test
on every Intel device with a profile (the platform type per profile is in `check.PLATFORM`, a test keeps it complete), the debug device module loaded for
the run and unloaded again, one issue per model.

## 11. Build state
| Step | Content | State (27.11.2026) |
|---|---|---|
| K1 | S0/S1: full snapshot, signing cases, unsigned load in case A, JSON result, privacy check, disclaimer and consent | built; tests on fakes |
| K2 | `scripts/check-eval.py` | built; tests on fakes; replay equal to the SB3 daemon's limits [M] |
| K3 | undo stack with services, watchdog, watch | built; watchdog tested with a real shell and a killed process, not with systemd as root |
| K4 | S2: load, samples, abort | built; run on the SB3: steady plateau at the platform limit, peak 25 W package [M]; whether the load reaches the limits of other devices is [H] |
| K5 | S3, S4, unlock chain, markers, `kit-evidence.toml`, KM-A5 test | built; S3, S4 passed on the SB3 [M] |
| K6 | S5 | built; passed on the SB3 (disabled copy) and, as PL1 only, on a Pro 8 and a Pro 10 (enabled copies) [M]. **Changed 06.12.2026** (PL2 and window). **Whole chain passed on the SB3 07.12.2026 10:01 [M]** (S5: all four writes, 8.92 W at 9 W, restore bit-identical, 14.32 W again); testers may get it (6.2) |
| – | **SB3 run of the whole chain** (6.2, with killed kit and leftover marker) | passed 27.11.2026, steps A–G [M] (`kit-sb3-test/TESTPLAN.md` in the working folder) |
| K7 | signing setup and removal (8) | built 27.11.2026; certificates tested with real `openssl`, `mokutil` simulated; **one complete cycle on the SB3 passed** 27.11.2026 (own key: enrol, module accepted, remove; 8); the other paths in simulation only |

Testers get K1–K4 as soon as they pass on the SB3. They get S4 and S5 once the check of 6.2 ("before testers get it") has passed.

## Original hand-off from S5 to the control test

- **Not part of the chain:** the control run of the daemon. It sets the blob's limits, which can be higher than the firmware's, unlike every kit stage. Its
  gate is designed with the stage [proposal: S5 passed on the machine, the safety suite B7 passed for the profile, its own consent; no per-tester release].
  **Maintainer, 28.11.2026:** outside the kit, a supervised control test by hand (`../control-test.md`) is open now to devices in the module's table
  whose module stages passed, before B7 exists.
