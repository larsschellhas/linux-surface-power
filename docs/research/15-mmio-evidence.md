# Evidence for the MMIO write path of PL1/PL2 (per platform type)

23.11.2026, updated 24.11.2026 (SB3 module tests), 28.11.2026 (tester kit runs) and 05.12.2026 (access width). Basis of `specs/kernel-mmio-rapl.md`. Markers as in `README.md`: [C] driver code or kernel source, [M] measured, [H] hypothesis.
Nothing here names Windows functions or reproduces code; it states behaviour, registers and parameters.

## 1. What the Windows CPU client writes [C]
The Surface CPU SMF client (`SurfaceIhvCpuSmfClient.sys`) has one descriptor table per platform type. Read for seven distinct Intel builds by
parsing the descriptor tables (23.11.2026): `8030e5ac` (Book 3), `dee1fad5` (Laptop Go 1), `18ed0894` (Pro 7+, Pro 8), `0d5efa50` (most 2021–2025
devices), `463d42bc` (Pro 10), `3db5fe38` (Pro 10 5G), `f884dca0` (Laptop 7 5G). In **every** build:

| Channel | Meaning | Target | Mask | OR-ed bits |
|---|---|---|---|---|
| 51 | PL1, package long-term | MMIO `MCHBAR + 0x59a0` (bits 14:0) | `0x7fff` | `0x18000` = enable (bit 15) and clamp (bit 16) |
| 52 | PL2, package short-term | MMIO `MCHBAR + 0x59a4`, or `0x59a0` shifted by 32 in two tables of `0d5efa50` and `f884dca0` (same bits) | `0x7fff` | `0x18000` |
| 61 (`CF2F6076`) | PL1 time window | MMIO `0x59a0`, bits 23:17 | `0x7f` | none |
| 53 | PL4 | MSR `0x601`, bits 12:0 | `0x1fff` | none |
| 54, 55 | psys PL1, PL2 | MSR `0x65c` | `0x7fff` | `0x18000` |
| 56, 57 | PL1, PL2 in the MSR copy `0x610` | MSR | `0x7fff` | `0x18000`; **no blob of the corpus has these channels** (a statement about the blobs, grep over `smf-blob/geraete`, not about the driver) |
| 62 (`CF2F6076`) | window of the MSR copy | MSR `0x610`, bits 23:17 | `0x7f` | none; not used by any blob |
| `349D0E39/3` | – | MSR `0x610` bit 16 | – | not used by any blob; `349D0E39/1, /2` target `0x5b10`, `/4` MMIO `0x59a0` bit 16 or `0x5b10` bit 31 depending on the table (used by the Laptop Studio 2 blob: the table of that device must be resolved before it enters the module's table); further `0B7B5350/60, /61` and `CF2F6076/65` target `0x5e90`. `research/10-outputs.md` lists `349D0E39` as AMD and not analysed: it is present in every Intel table |
| 59 | PL3 | MSR `0x615`, bits 12:0 (Gemini Lake: MMIO `0x71f0`) | `0x1fff` | none |

- The Gemini Lake table (PL1/PL2 at `0x70a8`) exists in every build but no package of the corpus creates that platform type.
- Written value = (mW × scale / 1000 & mask) | OR-bits, read-modify-write of the target.
- **Access width: 64 bit** [C, decompiled and checked in the disassembly, 05.12.2026, builds `8030e5ac` (Book 3), `18ed0894` (Pro 7+, Pro 8), `463d42bc`
  (Pro 10)]: each MMIO entry maps 8 bytes uncached at `MCHBAR` + its offset, and a write is one 64-bit read and one 64-bit write there. PL1 and the window access
  `0x59a0`; PL2 accesses `0x59a4`, so it covers the PL2 half of the limit register and the four bytes at `0x59a8`, which are written back as read. The kernel's own
  MMIO zone (`rapl_mmio_write_raw`) and the module read and write 64 bit at `0x59a0` also for PL2 [C, `v7.3-surface-devel`]. The PL2 bits changed are the same;
  only the address of the access differs. Checked a second way (05.12.2026): each of the three builds maps registers at four places; apart from the write
  function above, the other three only read, and the only store through a mapped pointer found in the disassembly is that 64-bit write. Replaces the earlier "dword at `0x59a4`", which was never established. The other four builds are not re-read for this.
- **Windows leaves the MSR copy `0x610` alone** as far as the SMF client goes (channels 56/57 unused). Other Windows components writing it: not checked [H].

## 2. MCHBAR per platform type [C, Windows constant; M for four devices]
| Type | Hardware ID | Table | MCHBAR the client assumes | Devices (client build) |
|---|---|---|---|---|
| 1 Ice Lake | `SurfaceSmfIcelakeClient` | A | `0xfed10000` | Book 3 13"/15" (`8030e5ac`), Laptop Go 1 (`dee1fad5`) |
| 2 Tiger Lake | `…TigerlakeClient` | A | `0xfedc0000` | Pro 7+, Pro 8 (`18ed0894`), Laptop 4 Intel, Laptop Go 2, Laptop Studio 1 (`0d5efa50`) |
| 4 Alder Lake | `…AlderlakeClient` | C | `0xfedc0000` | Pro 9 Intel, Laptop 5, Laptop Go 3 (`0d5efa50`); re-checked for the Pro 9 package 22.12.2026: client sha256 `0d5efa50…`, prepare code sets table C and `0xfedc0000` for types 4 and 5, table C has 51/52 → MMIO `0x59a0`/`0x59a4` and 61 → `0x59a0`; the Pro 9 integration driver (`385cf1ae…`, 93.52.12.0) names only `SurfaceSmfAlderlakeClient` [C] |
| 5 Alder Lake (EC) | `…AlderlakeClientEc` | C | `0xfedc0000` | Go 4 (type from an ACPI `_DSM`, 5 in the public dump [H firmware]) |
| 6 Raptor Lake | `…RaptorlakeClient` | D | `0xfedc0000` | Laptop Studio 2 (`0d5efa50`) |
| 7 Meteor Lake | `…MeteorlakeClient` | E | `0xfedc0000` | Pro 10 (`463d42bc`), Pro 10 5G (`3db5fe38`), Laptop 6 (`0d5efa50`), Laptop 7 5G (`f884dca0`) |
| 8 `MSHW0600` | – | F | `0xfedc0000` | Pro 11 Intel, Laptop 7 Intel (`0d5efa50`) |
| Go 3 | – | via ACPI `_DSM` | type 1 in the public dump [H firmware] | Go 3 |
The assignment of device to type comes from the integration driver of each package (`pl3-treiberbeleg`, earlier work); only the Pro 10 table (E) was re-read on 23.11.2026. **Verified on 23.11.2026:** both constants occur once in every client binary. **Re-checked on 28.11.2026 for the Pro 8 and the Pro 10 [C, pefile and disassembly of the packages' drivers]:** the integration driver of each package names exactly one CPU client hardware ID (Pro 8, `49a04ebf`: Tigerlake; Pro 10, `62d2a88e`: Meteorlake); the client's hardware-ID table gives type 2 and type 7; in both builds (`18ed0894`, `463d42bc`) the preparation code keeps table A and sets MCHBAR `0xfedc0000` for type 2, takes table E and `0xfedc0000` for type 7, sets `0xfed10000` for types 1 and 3 and `0xfedc0000` for types 4–6; in the two tables used, channels 51, 52 and 61 go to MMIO `0x59a0`, `0x59a4` and `0x59a0` bits 23:17 with the masks and OR bits of section 1. **Not re-verified:** the device-to-type mapping of the other devices (taken from the earlier notes); the names "Alder Lake (EC)", Raptor Lake and Lunar Lake are the notes' labels. The module's MCHBAR check can only tell Ice Lake from the others.
Both constants appear once in every client binary. Tables for types 3 (Gemini Lake) are not used.
- **Linux reads the real MCHBAR** from the host bridge 00:00.0, config `0x48`/`0x4c` (bit 0 enable, address bits 41:15). Compared with the client's constant:
  Surface Book 3 15" `0xfed10000` [M, 18.11.2026, script `mmio-pl-read.py`]; Pro 10 `0xfedc0000` (config `0xfedc0001`) [M, tester, 18.11.]; Pro 9 `0xfedc0000` [M, tester]; Pro 8: the tester read the MMIO copy with the script, which reads the address from the same config register (it has no constant); the values are plausible [M, tester]. For the other types the match is [H].

## 3. What Linux has [C, kernel source `v7.3-surface-devel` and 7.3.4-2-surface headers, 23.11.2026]
- `processor_thermal_rapl.c` creates the zone `intel-rapl-mmio` from `mmio_base` of the processor thermal PCI device (00:04.0): registers `0x59a0` limit, `0x5938` unit, `0x593c`
  energy, `0x58f0` perf status, `0x5930` info, `0x59b0` PL4 (and DRAM `0x58e0…`). Bits: PL1 14:0, enable 15, clamp 16, window 23:17, lock 31; PL2 the same +32. This is the Windows address and bit layout.
- PCI IDs with the RAPL feature: Skylake, Ice Lake, Tiger Lake (legacy driver); Alder Lake, Raptor Lake, Meteor Lake, Lunar Lake and later (new driver). So the kernel already covers the generation of
  every x64 SMF device **when the firmware shows 00:04.0**.
- 00:04.0 is absent from the PCI bus on: Surface Book 3 15" [M], Pro 8 [M, tester], Pro 9 Intel [M, tester], Pro 10 [M, tester]; present on a Laptop 3 (linux-surface#1917) [M]. Why the firmware hides it is unknown [H].
- The public API for an out-of-tree zone is `include/linux/intel_rapl.h` (`rapl_add_package`, `rapl_remove_package`, `rapl_default_*`, exported in the namespace `INTEL_RAPL`); the private
  `proc_thermal_rapl_add()` needs a header that is not installed. `read_raw`/`write_raw` signatures and the register enum changed between kernel versions (a `RAPL_DOMAIN_REG_PL2` entry exists in 7.3.4); any
  build is therefore tied to a kernel version.
- Powercap writes go through `write_raw` with a mask. The zone attribute `enabled` is not a single bit: it sets PL1 enable, PL1 clamp, PL2 enable and PL2 clamp, and the core clears enable and clamp of every limit when a package is removed [C, `intel_rapl_common.c` `set_domain_enable`, `rapl_default_set_floor_freq`, `rapl_remove_package_cpuslocked`, verified 23.11.2026].

## 3a. Sources for every hardware constant of the module (21.12.2026)
Read in Intel's public datasheets: **ICL** = 10th generation, Ice Lake U/Y (Book 3), document 341078, revision 004; **TGL** = 11th generation, Tiger Lake UP3/UP4/H35
(Pro 8), document 631122, revision 003; **MTL** = "Core Ultra Processors for H-series and U-series Platforms CFG and MEM Registers" (Pro 10), content ID 795258,
[edc.intel.com](https://edc.intel.com/content/www/us/en/design/publications/14th-generation-core-processors-cfg-and-mem-registers/). In-kernel sources: **int340x** =
`processor_thermal_rapl.c`, **gfx** = `include/drm/intel/mchbar_regs.h`, **EDAC** = `drivers/edac/igen6_edac.c` (`v7.3-surface-devel`). Printed page numbers.

| Constant | ICL | TGL | MTL | Further sources |
|---|---|---|---|---|
| MCHBAR register, config `0x48`, 64 bit (so `0x4c` is the upper half), enable bit 0 | p. 65-66 | p. 71-72 | yes | EDAC |
| MCHBAR address bits | 38:16 | 38:17 | 41:17 | EDAC: the same three ranges. The prototype's 41:15 is in none of them; the additional bits are reserved, so its comparison is only stricter. The linux-surface patch uses the documented range of each generation since 21.12.2026 |
| `0x58f0` performance status | p. 154-155 | p. 174-175 | yes | int340x |
| `0x5930` power info | **not listed** | **not listed** | **not listed** | int340x (used for all three generations), gfx (`PCU_PACKAGE_POWER_SKU`); SB3 reads 15 W, the CPU's TDP [M]. Read only, for `max_power_uw` |
| `0x5938` units (power 3:0, energy 12:8, time 19:16) | p. 162-163 | p. 182-183 | yes | int340x, gfx |
| `0x593c` energy | p. 163 | p. 183 | yes | int340x, gfx |
| `0x59a0` limit: PL1 14:0, enable 15, window 23:17, PL2 46:32, PL2 enable 47, lock 63 | p. 168-169 | p. 187-189 | yes | int340x, Windows (section 1) |
| PL1 clamp, bit 16 | reserved | reserved | yes | int340x, Windows; effect of `enabled=1` measured on the SB3 |
| PL2 clamp, bit 48 | reserved | reserved | reserved | int340x, Windows; the bit can be set on the SB3 (`0x000181e800dd8050`) [M] |
| Lock, bit 31; PL2 window, bits 55:49 | reserved | reserved | reserved | int340x. The module never writes them |

- The ICL and TGL datasheets state that the limits of this register and of the MSR are evaluated separately, which supports DV-8 (two independent copies).
- The 3 W floor is a choice of the module, not a processor limit: it is the lowest PL1 and PL2 minimum in the blobs of the listed devices (Pro 10 3 / 3 W; Pro 8 5 / 4 W;
  Book 3 15" 7.5 / 15 W; range columns of the device pages) and of all blobs with a range.
- `0x5000` and `0x1000` are not hardware values: they are the 4 KiB page that holds all five registers.
- The MCHBAR addresses are chosen by the firmware, not by Intel: sources are the Windows constants and the readings in section 2.
- None of this holds for every Intel processor (Gemini Lake: PL1/PL2 at `0x70a8`, section 1). A new generation needs its own datasheet check before a table entry.

**Further generations of the Surface devices (datasheets read 21.12.2026, Intel's web pages).** ADL = 12th generation, IDs 767625 and 767626; RPL = 13th generation, ID 767624;
LNL = "Core Ultra 200V Series Processors CFG and MEM Registers", ID 831649 (all under `edc.intel.com/content/www/us/en/design/publications/`);
ADL-N = Processor / Core i3 / Core 3 N-Series, Volume 2, document [759604](https://cdrdv2.intel.com/v1/dl/getContent/759604), revision 003 (January 2025).

| Item | ADL (both documents) | ADL-N (Go 4) | RPL | LNL |
|---|---|---|---|---|
| MCHBAR `0x48`, enable bit 0, address bits | 41:17 | 41:17 (section 3.1.14) | 41:17 | 41:17 |
| `0x5938` units, `0x593c` energy | same as TGL | same (3.3.20, 3.3.21) | same | same |
| `0x59a0` PL1 14:0, enable 15, clamp 16, window 23:17, PL2 46:32, enable 47, lock 63 | same | same (3.3.30) | same | same |
| PL2 clamp 48, PL2 window 55:49 | reserved | **documented** | reserved | **documented** |
| `0x58f0` performance status | listed (corrected 22.12.2026) | listed (3.3.14) | not listed [H, see below] | listed |
| `0x5930` power info | not listed | not listed | not listed | not listed |

- So the limit register is documented with one layout for Ice Lake to Lunar Lake. Not checked: which processor lines each RPL document covers [H].
- **ADL re-read 22.12.2026** for the Pro 9 entry of the module (D13), both documents, revision 1.3 of 07/13/2023: MCHBAR `0x48` 41:17 with enable bit 0; `0x58f0`, `0x5938` (power unit default 3, 1/8 W), `0x593c`, `0x59a0` as in the table; PL1 lock 31 and 62:48 reserved, lock 63 locks the whole register. The `0x58f0` page exists in both ("Package RAPL Performance Status"); its address has no offset number, which is why the 21.12. reading missed it. The same may apply to RPL [H]. Neither document says which processor lines it covers; both chapters are named `ADL_P_LStep_Uncore` (address of the pages only). The Pro 9 has a Core i5-1245U (U-series); whether these documents cover it stays [H], without effect on the mask, because no Alder Lake document gives other address bits.
- "Reserved" in these tables means that Intel documents no function; it does not prove that the bit does nothing. The PL2 clamp is marked reserved and read-only for Ice Lake,
  yet `enabled=1` sets bit 48 on the SB3 (`0x000181e800dd8050`) [M]. What the bit does on the generations where it is reserved is not known [H]. ICL to MTL and RPL: Intel's own
  int340x driver and Windows write it. The module keeps every bit it does not own as read (read-modify-write).
- A datasheet does not say where the firmware puts the MCHBAR, whether it enables or locks this copy, whether 00:04.0 is hidden, or which SKU a device reports. Those come from a
  reading on the device, so the evidence list for a table entry (`docs/specs/kernel-mmio-rapl.md` 6.1) stays.

## 4. Measured firmware state of the MMIO copy [M, readings by testers and on the SB3]
| Device | MMIO PL1 / PL2 | enabled | MSR copy PL1 / PL2 (firmware) |
|---|---|---|---|
| Book 3 15" | 25 / 61 W | **no** (both enable bits 0; PL1 clamp 1, PL2 clamp 0; both lock bits 0; register `0x000001e800dd00c8`, [M] 23.11.2026, also seen through the module's zone) | 30 / 61 W (read during a control run, not the firmware value) |
| Pro 8 | 30 / 60 W | yes | 35 / 60 W |
| Pro 7+ | 30 / 60 W | yes | 30 / 60 W |
| Pro 9 Intel | 30 / 60 W | yes | 35 / 60 W |
| Pro 10 | 28 / 35 W | yes | 35 / 64 W |
| Laptop 4 Intel 15" | 30 / 60 W | yes | 30 / 60 W (through powercap, after the tester's daemon had stopped; MSR not readable there) |
Further registers read on the SB3 [M, 24.11.2026, read-only through `/dev/mem`]: info `0x5930` = `0x78` (thermal spec 15.000 W, min 0, max 0, window 0, so no upper bound can be derived from the device), units `0x5938` = `0x000a0e03` (1/8 W, 1/16384 J, 1/1024 s), MMIO PL4 `0x59b0` field 87.625 W (effect unknown, the module does not touch it).
The lower enabled copy limits (`specs/deviations.md` DV-8): measured on the Pro 10 with four MSR values below the MMIO value, and on the SB3 with the copy enabled through the test module (PL1 8 W in the MMIO copy, 30 W in the MSR copy: package 8.0 W) [M, 24.11.2026]; Pro 7+ row: one tester, read only, 25.11.2026 (issue #2 of this repository).
**Tester kit runs of 27.–28.11.2026** [M, testers; issues #3, #4, #6, #7]: registers Pro 10 `0x0000811800dd80e0`, Pro 8, Pro 9 and Laptop 4 Intel
`0x000081e000dd80f0` (PL1 clamp 1, PL2 clamp 0, both lock bits 0); MCHBAR `0xfedc0000` on all four. Full load settled at the MMIO PL1 with a higher MSR
PL1 on the Pro 10 (28.0 W), Pro 8 (29.9 W) and Pro 9 (29.6 W). First writes through the module on enabled copies: Pro 10 28 → 23 W (package 23.0 W),
Pro 8 30 → 24 W (23.9 W); only the PL1 field changed (XOR `0x58`, `0x30`, recomputed), register bit-identical after the unload, no kernel warning.
For about 28 s after the write the package stayed above the new PL1 (Pro 10 at 35 W, its MMIO PL2; Pro 8 at about 40 W while psys power sat at its
psys PL1 of 52 W), then held it, consistent with the 28 s window [M for the course, H for the explanation]. The Laptop 4 was held by psys PL1 45 W
(package 27.8 W). For the Pro 10 and Pro 8 code version: taken as `0ac2dd5`, the commit that was current when the results were posted (maintainer's decision, 28.11.2026); the results themselves say "local changes" (Pro 10) and name no commit (Pro 8).
On the SB3 [M, 24.11.2026, `specs/kernel-mmio-rapl.md` 5.4]: a limit in the copy takes effect when its **enable** bit is set, with or without clamp, for PL1 and PL2 independently; the clamp alone does nothing; the firmware's state (PL1 enable 0, clamp 1) leaves a written limit without effect. The register survives s2idle; a cold boot restores the firmware value.

## 5. Open
- The clamp on CPUs other than Ice Lake (on the SB3 not needed [M]); the enabled firmware copies of the Pro 8, 9 and 10 have PL1 clamp 1 and PL2 clamp 0 (raw registers above).
- Whether the firmware's lock bit (31/63) is set on any device (raw registers show lock 0 on the SB3 [M 23.11.2026], Pro 8, Pro 9, Pro 10 and Laptop 4 Intel 15" [M, testers]).
- MCHBAR of types 4–8 on devices other than the Pro 9 and Pro 10; Lunar Lake in particular.
- Whether writing the MMIO copy has side effects beyond the limit: none seen in the SB3 tests of 23.–24.11.2026 (energy counter equal to the MSR zone's, MSR copy and the untouched register bits unchanged [M]); on the Pro 10 and Pro 8 first writes of 27.11.2026 the other register bits were unchanged and no kernel message appeared; suspend with a written enabled copy is not measured there.
- The window rounding table of the SB3 client `8030e5ac` (read in the Pro 10 client, `research/12` 2.1).
