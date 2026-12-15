# Device names that get mixed up

Established 15.12.2026 after the numbering of the firmware tables in `research/12` 2.5 and 2.6 had read "Go 1/2/3" for the Surface **Laptop** Go
models, next to the Surface Go 3 and Go 4, which are other machines.

| Name | What it is | Controller | Where it appears |
|---|---|---|---|
| Surface **Laptop Go** 1, 2, 3 | clamshell laptops (Intel), SAM controller `MSHW0084` | SAM (SSAM) | `docs/devices/surface-laptop-go*.md`, registry group `slg1` / `slg2`, plan rows "Laptop Go 1/2/3" |
| Surface **Go** 3, 4 | 10" tablets, ACPI embedded controller (`MSHW0301`, method `DPHT`), no `MSHW0084` in the public dumps [C, `acpidumps` `surface_go_3`, `surface_go_4`; H for a tester's firmware] | ACPI EC | `docs/devices/surface-go-3.md`, `surface-go-4.md`, plan rows "Go 3", "Go 4" |

Rules:
- Write "Laptop Go 3" or "Surface Go 3", never a bare "Go 3", wherever both could be meant. A bare "Go 1" or "Go 2" always means the Laptop Go
  (the tablets of those generations have no profile here); say so in the text when you use it.
- Everything about SAM requests, `surface_thermal`, the SSAM debug device, `temp9_offset` and `has_offset` concerns the Laptop Go models. For the
  Surface Go 3 and Go 4 these paths do not exist until a dump or report shows a SAM controller (plan I3).
- A finding for one of the two pairs is not a finding for the other, not even with the same SMF client or blob family.
- Check a source's naming before copying a row: SAM firmware tables, registry groups and driver-package names say "Laptop Go"; ACPI dumps use
  `surface_laptop_go_*` and `surface_go_*` in separate folders.
