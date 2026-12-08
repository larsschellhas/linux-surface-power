# Prototype and related work

The [initial prototype](../archive/initial-prototype.md) predates the current daemon. The [source overview](../../src/README.md) describes the current implementation.

## Related projects
- [ikegam/surface-ultra-misc](https://github.com/ikegam/surface-ultra-misc) (`thermal/`), Surface Laptop Ultra, MPTF:
  - `n1x-thermald` uses a PI loop on VTS1 (45 °C) and a secondary skin sensor (51 °C) and acts through `scaling_max_freq`;
  - an extra ACPI thermal zone is the Tj safety net.
  
  Same principle, other framework; see linux-surface#2384.
- [linux-surface#2328](https://github.com/linux-surface/linux-surface/issues/2328) (Laptop Studio): `SGPC._DSM`/`SACT` gate a 10 W dGPU emergency
  limit after D3cold. The SB3 `SGPC` has no `_DSM` or `SACT`; it only receives on/off notifications. A different mechanism.
- [besiple/surface-laptop-studio-dgpu-fix](https://github.com/besiple/surface-laptop-studio-dgpu-fix): the `acpi_call` fix for #2328.
- thermald: not suitable for SMF behaviour (no EC skin input, own PL1 changes); see intel/thermal_daemon#616.

## Upstream threads
- [linux-surface#2383](https://github.com/linux-surface/linux-surface/issues/2383): tracking issue for SMF, with the related reports per device.
- [linux-surface#2384](https://github.com/linux-surface/linux-surface/issues/2384): MPTF placeholder.
- [kernel#117](https://github.com/linux-surface/kernel/issues/117): SB3 psys, measurements, change of approach.
- [kernel#190](https://github.com/linux-surface/kernel/pull/190): SB3 sensor and fan nodes.
- [surface-aggregator-module#29](https://github.com/linux-surface/surface-aggregator-module/issues/29) "Power event 0x53" (open since 2019):
  - On the SP7/SL3 the EC also sends `0x53` as an event. Decoded there as u8 + u32 + u32 + u16 + u16 + u32 + u32, which is the same layout as our request answer (`specs/inputs.md` 6).
  - Values recorded there: `(1, 108360, 76500, 99, 7479, 0 → 60000, 13000)`. The sixth value goes from 0 to 60000 when a charger is plugged in.
  - This independently supports our field names: peak/sustained power in mW, resistance in mΩ, idle voltage in mV, available input power in mW, rest-of-platform power.
  - Nobody has handled the event in Linux yet. A client driver for it would replace our root-only debug requests (NFR-11).
- [surface-aggregator-module#59](https://github.com/linux-surface/surface-aggregator-module/issues/59) "Support for Thermal Subsystem":
  - Origin of the `surface_temp` hwmon driver, which needs registry nodes per device (for the SB3: kernel#190).
  - The sensor names come from command 14 (`I_RTS1–8`, `I_VTS1–3`), and values are in 0.1 K.
  - The stated aim there was values in sysfs so that "behavior similar to Windows" becomes possible. This project picks that up.
- [surface-aggregator-module#18](https://github.com/linux-surface/surface-aggregator-module/issues/18): performance modes (now `platform_profile`).
  - Also reports that on the SB2/SB3 the dGPU is limited on battery much more on Linux than on Windows.
  - The ACPI path for a dGPU power limit ends in an unknown SAN `RQSG` call. [H] This may be where Windows applies the SMF dGPU output (201, DV-5).
- Collection of org-wide references: `raw/arbeitsordner/recherche/querverweise-organisation.md`.
