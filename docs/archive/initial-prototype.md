# Historical notes from 06-prototype-and-related-work.md

See the [current document](../research/06-prototype-and-related-work.md).

# Prototype and related work

## Existing prototype (`raw/arbeitsordner/dienst/`, Python)
Built before the SMF analysis. It reproduces the Windows behaviour from measurements, not from the blob:
- **Controller V2:** P on the measured skin value, I on a predicted skin value, a CPU target of 75 °C, anti-windup, a TjMax guard
  (PL1+PL2 → 21 W), and a profile table per `platform_profile`.
- **Service structure, reusable as is:**
  - states regulate / fallback (VTS1 missing → PL1 15 W) / emergency (firmware values) / off;
  - sensor plausibility checks (10–70 °C, jumps > 3 K/s rejected);
  - detection of foreign PL1 changes and of resume (`CLOCK_BOOTTIME`);
  - `sd_notify` with a watchdog, `ExecStopPost` reset from `original.json`;
  - daily CSV, `status.json`, and a user notifier (battery draining on AC, state changes).
- **Tests:** 13 simulation scenarios with 32 checks, all passing. A probe run on the device restored the firmware values after a clean end
  and after `kill -9`.
- **Known deviations from SMF:**
  - the CPU target of 75 °C (SMF has none);
  - the skin target of 45 °C (SMF: 48 °C);
  - a warm start at 12 W instead of the fixed cut-in;
  - psys fixed per profile instead of from the available power.

The new implementation replaces the controller with the SMF engine and keeps the service structure.
