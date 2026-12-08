# Early MSR fallback and MMIO evidence

This snapshot preserves the platform observations and the original MSR-path explanation. See the [current output spec](../specs/outputs.md), the [MMIO daemon spec](../specs/kernel-mmio-daemon.md) and the [MMIO evidence by device](../research/15-mmio-evidence.md). Observations below are dated in context.

### 3.3 PL1/PL2: Linux writes the MSR copy, Windows the MMIO copy [C for Windows, M on one Pro 10, D for Linux]
- **MMIO path (implemented and checked on the SB3 24.11.2026):** where the kernel module `surface_rapl_mmio` (with `allow_write=Y`) or the processor thermal driver
  provides a writable `intel-rapl-mmio` zone, PL1, PL2 and the PL1 window go to the MMIO copy instead and the MSR copy stays at its snapshot value: `kernel-mmio-daemon.md`
  (KM-9, with B11); the path is chosen at start and shown as `pl_path` in `status.json`. Everything below describes the `msr` path,
  which stays the fallback.
- **Windows:** the CPU client writes channels 51/52 (and the PL1 time window `CF2F6076/61`) to the MMIO copy of the package power
  limit, MCHBAR + `0x59a0` (PL2 in its upper half; Gemini Lake: `0x70a8`), bits 14:0, with enable and clamp set, in every descriptor
  table of every client build of the corpus. MCHBAR is a fixed address per platform type in the client (`0xfed10000` Ice Lake,
  `0xfedc0000` the others). The MSR copy (`0x610`) has channels of its own (56/57); no blob of the corpus uses them, so Windows does not
  write it (`../research/10-outputs.md` 4.1).
- **Linux:** `intel-rapl:0` is the MSR copy. The MMIO copy is reachable only through `intel-rapl-mmio`, which needs the processor
  thermal PCI device (00:04.0). The driver ships with the kernel, but the device is absent from the PCI bus on the SB3 [M] and on a
  tester's Pro 10 (8086:7d03); the SB3 has no Intel DPTF ACPI devices either. The daemon therefore writes the MSR copy.
- **Effect:** an enabled MMIO copy below the MSR copy caps the package [M on a Pro 10 and a Pro 8, #2383]; that the lower of the two always wins (and not the MMIO copy always) is a general rule [H]. So:
  - lowering PL1/PL2 (the skin controllers, the battery limits) works as on Windows;
  - raising them above the firmware's MMIO value has no effect. On the Pro 10 the firmware sets 28/35 W there, the blob 30/55 W on AC:
    package power stayed at 28 W while the MSR said 30 W;
  - the firmware's MMIO copy is never changed or restored by the daemon, and a write to it by another agent is not seen.
- **On the Pro 8** (tester, i5-1135G7, 18.11.2026, daemon stopped, `surface-power-report` and turbostat) [M]: 00:04.0 and
  `intel-rapl-mmio` absent; firmware MMIO copy PL1 30 W and PL2 60 W, both enabled; firmware MSR copy PL1 35 W, PL2 60 W. Package power
  under three load phases of ~6.5 minutes settled at 29.9-30.0 W (peaks of 32.7 and 39 W only at a load change, inside PL2), not at 35 W:
  the enabled MMIO PL1 caps. This does not show whether the lower copy wins or the MMIO copy always does (the MSR copy was not set below
  30 W), nor that no other limit sits at 30 W. The blob's own value there is PL1 35 W / PL2 60 W (AC, performance), equal to the firmware
  MSR copy, so Windows (MMIO written, MSR left at 35/60 W) would reach 35 W where Linux (MSR written) stays at 30 W [H, not measured].
  The tester needed `lockdown` = none (Secure Boot off) to read `/dev/mem`.
- **On the SB3 15" (18.11.2026, daemon in control, AC, `scripts/mmio-pl-read.py`) [M]: MCHBAR `0xfed10000` (the client's Ice Lake
  constant); MMIO copy PL1 25 W, PL2 61 W, **both enable bits 0**; MSR copy PL1 30 W, PL2 61 W, both enabled. A disabled MMIO copy
  does not cap, so on the SB3 the MSR copy alone is in force, which fits the measured control runs. Windows' write (base `0x18000`)
  would set enable and clamp there. On the Pro 10 the MMIO copy (28/35 W) is enabled (tester, 18.11.2026, below).
- **Windows' own limit [H]:** Windows leaves the MSR copy at the firmware value, so its effective limit is the lower of the blob
  value and the *firmware MSR* value, not the blob value alone. On the Pro 10 the firmware MSR is 35/64 W [M, tester] while the blob
  allows PL1 up to 65 W and PL2 up to 100 W (channel ranges), so the MSR copy may limit under Windows too. What Windows really
  delivers there is not measured. Writing the MMIO copy and leaving the MSR alone would reproduce Windows; it is not the same as
  "no second limit".
- **On the Pro 10** (tester, 18.11.2026, daemon stopped) [M]: MMIO copy PL1 28 W and PL2 35 W, both enabled; MSR copy PL1 35 W, PL2 64 W; 00:04.0 and `intel-rapl-mmio` absent; MCHBAR `0xfedc0000` (the client's constant). Writing the MSR PL1 at 30.0, 29.2, 27.3 and 25.5 W gave package power of 28.0, 28.0, 27.6 and 25.5 W: the lower copy is in force (measuring method not stated). Windows holds about 30 W on AC in Best performance for the first 3.5 minutes (tester's observation), which fits the blob's 30 W written to the MMIO copy [C blob, engine replay with assumed EC inputs]. The Windows write goes to `0x59a0`/`0x59a4` of this device's client (build `463d42bc`) with mask `0x7fff` and enable and clamp set [C, read 23.11.2026].
- **On the Pro 9 Intel** (tester, 18.–21.11.2026, read-only, unchanged over 59 hours) [M]: MMIO copy PL1 30 W and PL2 60 W, both enabled; MSR copy PL1 35 W, PL2 60 W; no 00:04.0, no `intel-rapl-mmio`. The blob's Slider 5 on AC is PL1 35 W / PL2 60 W (engine replay with assumed inputs), so Linux would give 30 W where Windows gives 35 W [H]. After the Pro 8 and Pro 10 this is the third device other than the SB3 whose firmware enables the MMIO copy.
- **The daemon's own MMIO check does not work under the packaged units** [M, SB3, 24.11.2026]: with the copy enabled at 20 W the running daemon showed `"mmio": null` in `status.json` and logged no warning, while `surface-power-report` run as root read the copy. The MCHBAR is read from the PCI config of 00:00.0 at offset 0x48; without `CAP_SYS_ADMIN` the kernel shows only the first 64 bytes of a PCI config and returns 0 bytes beyond, without an error [C, `drivers/pci/pci-sysfs.c` `pci_read_config`]; the units allow `CAP_DAC_OVERRIDE CAP_SYS_RAWIO` only (a transient unit with the unit's sandbox plus `CAP_SYS_ADMIN` reads the register [M]). Plan B11; options in `kernel-mmio-daemon.md` 8, decided 24.11.2026 (E + C). Since 24.11.2026 (E) the daemon logs once per run why the copy is not readable and puts the reason into `status.json` (`rapl_copies.mmio_unreadable`); since the same day (C) the daemon reads the copy from an MMIO zone wherever one exists, so the warning works there without `CAP_SYS_ADMIN`.
- **Per device:** the firmware state of the copies differs. Read-only visibility, no write:
  - `surface-power-report` (as root) prints the presence of 00:04.0 and of `intel-rapl-mmio`, and both copies (PL1/PL2, enable, clamp, lock);
  - the daemon reads the copies every 60 s (`adapters/rapl_copies.py`; the MMIO register only with `CAP_SYS_ADMIN`, so not under the packaged units, B11, but from an MMIO zone where one exists; the reason is logged once and shown as `mmio_unreadable`), logs a warning when an *enabled* MMIO half is below the
    value computed here, and puts both copies into `status.json` (`rapl_copies`, with `mmio_below_computed` while one limits);
  - `scripts/mmio-pl-read.py` does the same standalone. Without root, `/dev/mem` or the msr module the copies show as "not readable".
- **Not done [D]:** writing the MMIO copy from user space (`/dev/mem`, root, fails under lockdown and with `IO_STRICT_DEVMEM`); it will not be done. The
  kernel path is the module `surface_rapl_mmio` (`kernel-mmio-rapl.md`, tested on the SB3 23.–24.11.2026: with the copy enabled at 8 W the package held 8.0 W
  against the MSR copy's 30 W [M]); the daemon side is implemented and checked on the SB3 (`kernel-mmio-daemon.md`, 24.11.2026: 9.98 W at a 10 W MMIO PL1 written by the daemon, MSR copy 30 W [M]).
