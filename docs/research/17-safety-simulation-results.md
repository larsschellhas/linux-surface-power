# Safety simulation: results per device profile (B7, gate R6)

Latest full run: 13.12.2026 (25 min), code state `main` at `f91d653`, criteria `../requirements/acceptance-criteria.md` 0.7 (0.7 changes
no AC-R criterion), tool `scripts/safety-sim.py` (`../specs/tools.md`), PyPy 3.11 inside a bubblewrap jail, every result computed afresh
(`--fresh`). Earlier full runs: 01.12.2026 (27 min), 02.12.2026 with the fake NVML and the hold of `1FB53D4C/31`, and 13.12.2026 on `e124f28`
(before the kept descriptors and the lid switch became the default; same verdicts and numbers of checks as the latest run). The full reports quote
values computed from the Windows blobs and stay in `docs/research/raw/` (git-ignored); this page holds the verdicts only.

Run for single devices, 13.12.2026 (6 min), code of `2c86a61`: the six blobs of the Pro 8, Go 3, Laptop Go 2 and Laptop Studio, after
`0B7B5350/71` became not needed on Linux (plan H1). All pass, with the same verdicts and numbers of checks as the full run. The Pro 8
and Laptop Go 2 blobs now start control without `--allow-partial-outputs`.

## What a verdict says
**pass**: the blob, run with the profile's controller variant and options, violates none of AC-R1 – AC-R7, AC-R9 – AC-R15 and AC-R17
(AC-R8, AC-R16 and part (a) of AC-R9 report only). **FAIL**: at least one of them is violated; the criterion is named.
**incomplete**: a check could not be run (no blob is incomplete since 02.12.2026: until then the Laptop Studio dGPU blobs were, because
their NVML inputs did not exist on the fake machine, B24).

| Profile | Blob | Verdict |
|---|---|---|
| `surface-pro-10.toml` | `Surface.SMF_112.0.0.104.bin` | pass |
| `surface-pro-9.toml` | `Smf_iX_93.0.0.49.bin` | pass |
| `surface-book-3-15.toml` | `Smf_15in_39.0.1.4.bin` | pass |
| `surface-book-3.toml` | `Smf_13in_39.0.1.7.bin` | pass |
| `surface-book-3.toml` | `Smf_15in_39.0.1.4.bin` | pass |
| `surface-go-3.toml` | `Smf_74.0.0.35.bin` | pass |
| `surface-go-4.toml` | `Smf_109.0.0.25.bin` | pass |
| `surface-laptop-3-amd.toml` | `Smf_0.0.0.18.bin` | pass |
| `surface-laptop-4-amd.toml` | `Smf_0.0.0.88.bin` | pass |
| `surface-laptop-4-amd.toml` | `Smf_13in_0.0.0.86.bin` | pass |
| `surface-laptop-4-intel.toml` | `Smf_13in_61.0.1.26.bin` | pass |
| `surface-laptop-4-intel.toml` | `Smf_15in_61.0.1.26.bin` | pass |
| `surface-laptop-5.toml` | `Smf_13in_99.0.13.26.bin` | pass |
| `surface-laptop-5.toml` | `Smf_15in_99.0.15.26.bin` | pass |
| `surface-laptop-6.toml` | `Surface.SMF_120.0.13.105.bin` | pass |
| `surface-laptop-6.toml` | `Surface.SMF_120.0.15.102.bin` | pass |
| `surface-laptop-7-5g.toml` | `912QUL.bin` | pass |
| `surface-laptop-7-intel.toml` | `Surface.SMF.128.1.13_128.1.13.4.bin` | pass |
| `surface-laptop-7-intel.toml` | `Surface.SMF.128.0.15_128.0.15.29.bin` | pass |
| `surface-laptop-go-2.toml` | `Smf_79.0.0.20.bin` | pass |
| `surface-laptop-go-3.toml` | `Smf_110.0.0.22.bin` | pass |
| `surface-laptop-go.toml` | `Smf_57.0.1.43.bin` | pass |
| `surface-laptop-studio-2.toml` | `Smf_dGPU_88.0.2.68.bin` | pass |
| `surface-laptop-studio-2.toml` | `Smf_iGPU_88.0.1.41.bin` | pass |
| `surface-laptop-studio.toml` | `Smf_dGPU_60.0.0.91.bin` | pass |
| `surface-laptop-studio.toml` | `Smf_iGPU_60.0.0.74.bin` | pass |
| `surface-pro-10-5g.toml` | `Surface.SMF.132.0.0_132.0.0.88.bin` | pass |
| `surface-pro-11-intel.toml` | `Surface.SMF.129.0.0_129.0.0.32.bin` | pass |
| `surface-pro-11-intel.toml` | `Surface.SMF.129.0.1_129.0.1.27.bin` | pass |
| `surface-pro-7-plus.toml` | `Smf_58.0.1.48.bin` | pass |
| `surface-pro-7-plus.toml` | `Smf_58.0.2.31.bin` | pass |
| `surface-pro-8.toml` | `Smf_LTE_66.1.0.17.bin` | pass |
| `surface-pro-8.toml` | `Smf_WIFI_66.0.0.38.bin` | pass |

All 33 blobs pass (full fresh runs of 13.12.2026; also 02.12.2026). Against the report of the evening of 01.12.2026, verdicts and numbers of
checks are the same per blob and criterion, except for the two Laptop Studio dGPU blobs. These two
were incomplete in the runs of 01.12.2026 (the daemon refused control on the fake machine for want of NVML). With the fake NVML they
failed AC-R5 on one finding of the daemon, not of the blob: it did not hold `1FB53D4C/31` (on battery) when the Mains supply became
unreadable and wrote the blob's fallback at once, PL4 150 W against 134.169 W unthrottled (Studio 2, slider 1, AC) and 120 W against
61.088 W (Studio 1, slider 2, battery) [M, simulation]. Since plan B25 the daemon holds that input for 60 s like every other lost one
(`specs/inputs.md` 7.3), and both blobs pass AC-R5 (10560 checks each), AC-R10 – AC-R15 and AC-R17. No Laptop Studio has run the change.

## What it does not say
- The lid switch is not simulated: the fake machine has no switch device, so the daemon reads the lid from ACPI there. The switch path
  is covered by unit tests and runs on the reference Surface Book 3. The battery attributes are read through the kept descriptors.
- The thermal model is the Surface Book 3 15"'s, measured, with ranges around it. For the Surface Pro family the ranges come from the
  testers' load tests; for every other device they are wide and unmeasured [H]. A pass is no measurement on the device.
- Fan and charging effects and the dGPU's heat are not modelled; its NVML is a fake that reports a steady 20 W and 55 °C and can fail (the blob's reaction to a hot dGPU is not exercised) [H]. A missing kernel sensor node (DV-10) is not seen, because the fake
  machine provides every source the daemon knows.
- The criteria were changed on 30.11. and 01.12.2026 after the results of 29.11. and 01.12. were known (`acceptance-criteria.md` 0.3 –
  0.6): that a profile passes them is no independent prediction.
- AC-R9 (a) reports only. On several blobs the skin swings back above the first set point for up to about two minutes at a time in
  the worst plants; it stays at least 2.5 K below the temperature from which the blob asks for hibernate.

## What was tested on a device
Only the Surface Book 3 15" (01.12.2026, `scripts/thermal-action-test.py`, plan B23): the daemon's thermal actions from its unit's
sandbox. Passed: a dry run, a suspend, a power-off while the machine was still hot after waking, and the forced power-off. Not tested:
the blob's own requests, a machine on which hibernation is set up, other devices.

## Run it again
```
python3 -I scripts/safety-sim.py --out docs/research/raw/report.md        # CPython, about an hour; reuses what did not change
~/.local/opt/pypy3.11-v8.0.1-linux64/bin/pypy3 -I scripts/safety-sim.py --fresh --out docs/research/raw/report.md   # PyPy, about half
```
