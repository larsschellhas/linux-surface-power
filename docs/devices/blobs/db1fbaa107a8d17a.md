# Surface.SMF.129.0.0_129.0.0.32.bin

Generated from the decoded SMF graph. Connections show where an input can influence an output. See the device page for Linux adapter coverage and the [rollout matrix](../../plan.md#5-rollout-matrix-per-device) for hardware validation.

- **Decoded text SHA-256 (first 16):** `db1fbaa107a8d17a`
- **Algorithm lines:** 109
- **Runnable blocks:** add_sub_scale (8), conditional_table (2), ewma (2), hysteresis_quantiser (1), hysteresis_table (2), linear_map (4), lookup_table (25), min_max (10), multiplexer (2), multiply_divide (4), pass_through (19), pid_sets (3), window_comparator (5)

## Devices and engine variants

| Device | Package file | Variant | Engine graph usable |
|---|---|---|---|
| [Surface Pro 11 (Intel)](../surface-pro-11-intel.md) | `Surface.SMF.129.0.0_129.0.0.32.bin` | `direct` | yes |

## Controllers

| Controller | Instance | Block | Device outputs affected |
|---|---|---|---|
| 1 | 1 | `pid_sets` | `0B7B5350/51`, `110DF2A4/3` |
| 6 | 1 | `pid_sets` | `0B7B5350/51`, `110DF2A4/3` |
| 9 | 1 | `pid_sets` | `0B7B5350/51`, `110DF2A4/3` |

## Inputs

| Channel | Name | Meaning |
|---|---|---|
| `1FB53D4C/42` | I_DISP_PERCENT1 | display brightness, % |
| `28B7BD85/1` | I_BATT1_RSOC | charge level of battery 1, % |
| `28B7BD85/2` | I_BAT_PEAK1 | battery peak power, mW |
| `28B7BD85/3` | I_BAT_MAX1 | battery sustained power, mW |
| `28B7BD85/6` | I_ROP_DYN | rest-of-platform power, mW |
| `28B7BD85/7` | I_PSU_SIZE | power supply rating, mW |
| `28B7BD85/8` | I_IPL_TOP | available input power, mW |
| `28B7BD85/12` | I_BCDR1_I | battery current, mA (+ discharging) |
| `28B7BD85/13` | I_BDR_EWMA1_LVL | discharge-rate EWMA level |
| `28B7BD85/16` | I_BAT1_MAX_CHARGE | max charge reached, 0/1 |
| `2DD6960F/1` | I_SLIDER | power slider 1–10 |
| `2E8B14C2/505` | – | SAM sensor 5 |
| `2E8B14C2/509` | – | SAM sensor 9 |
| `5D0EE597/1` | I_LID | lid open/closed |
| `8060B17F/1` | I_POSTURE | posture 1–5 |
| `8060B17F/2` | I_EXT_DISPLAY | external display connected |
| `8060B17F/3` | I_CAMERA | camera in use |
| `8060B17F/9` | I_SURF_DOCK | Surface Docks attached |
| `87008365/112` | I_CPU_TEMP_AVG | averaged CPU temperature (client-computed) |
| `99999999/1` | I_NULL | placeholder, never provided |
| `DEF1AB69/100` | I_MS_NOTIFY | Modern Standby phase 1–5 |

## Outputs and their inputs

Outputs are grouped by their SMF interface. An empty input column indicates that the static graph has no path from a device input to that output. Ranges use the units of the blob.

| Channel | Interface | Name | Meaning | Default / max / min | Inputs that can affect it |
|---|---|---|---|---|---|
| `0B7B5350/51` | power limits | O_CPU_AVG | PL1, package long-term | 15000 / 65000 / 3000 | `28B7BD85/3`, `28B7BD85/8`, `28B7BD85/12`, `28B7BD85/13`, `28B7BD85/16`, `2DD6960F/1`, `2E8B14C2/509`, `5D0EE597/1`, `8060B17F/1`, `8060B17F/2`, `8060B17F/3`, `8060B17F/9`, `DEF1AB69/100` |
| `0B7B5350/52` | power limits | O_CPU_MAX | PL2, package short-term | 25000 / 100000 / 3000 | `2DD6960F/1`, `DEF1AB69/100` |
| `0B7B5350/53` | power limits | O_CPU_PEAK | PL4, package peak | 120000 / 150000 / 15000 | `1FB53D4C/42`, `28B7BD85/2`, `28B7BD85/6`, `28B7BD85/8` |
| `0B7B5350/54` | power limits | O_SYS_AVG | psys PL1, platform long-term | 45000 / 250000 / 15000 | `99999999/1` |
| `0B7B5350/55` | power limits | O_SYS_MAX | psys PL2, platform short-term | 90000 / 250000 / 15000 | `28B7BD85/1`, `28B7BD85/8`, `99999999/1` |
| `0B7B5350/59` | power limits | O_SYS_PEAK | PL3, platform peak with duty cycle | 90000 / 250000 / 15000 | `28B7BD85/3`, `28B7BD85/8` |
| `0B7B5350/70` | power limits | O_BATT_MODE | battery mode (1 = adapter rating 0, i.e. on battery) | – | `28B7BD85/7` |
| `110DF2A4/1` | thermal notifications | O_HOT | hibernate request at 2 (thermal policy of zone `TPOL`) | – | `28B7BD85/1`, `28B7BD85/7`, `2E8B14C2/505`, `2E8B14C2/509` |
| `110DF2A4/2` | thermal notifications | O_CRT | critical shutdown request at 2 (thermal policy of zone `TPOL`) | – | `2E8B14C2/505`, `2E8B14C2/509` |
| `110DF2A4/3` | thermal notifications | O_MINPWR2 | minimum-power flags (bit mask 0-7 of three controllers) | – | `28B7BD85/3`, `28B7BD85/8`, `28B7BD85/12`, `28B7BD85/13`, `28B7BD85/16`, `2DD6960F/1`, `2E8B14C2/509`, `5D0EE597/1`, `8060B17F/2`, `8060B17F/3`, `8060B17F/9`, `99999999/1` |
| `9BBB8910/62` | thermal throttle requests | O_WTMF_PARK | passive limit of zone `TPOL`, % (processor aggregator device) | – | `2DD6960F/1`, `2E8B14C2/509`, `5D0EE597/1`, `8060B17F/2`, `8060B17F/3`, `8060B17F/9`, `DEF1AB69/100` |
| `A79674B4/509` | sensor offsets | O_SEN9_OFFSET | virtual temperature offset of sensor 9, 0.1 K | – | `28B7BD85/8`, `5D0EE597/1` |
| `B620798F/114` | fan and charging | O_FAN1_MAX_SONES | fan loudness upper limit, sones (fan 1) | – | `28B7BD85/7`, `DEF1AB69/100` |
| `B620798F/124` | fan and charging | O_FAN1_ACTIVE_SONES | active fan loudness, sones (fan 1) | – | `87008365/112`, `99999999/1` |
| `B620798F/201` | fan and charging | O_FAN1_PROFILE | fan profile, 1-4 (fan 1) | – | `2DD6960F/1`, `2E8B14C2/509` |
| `B620798F/301` | fan and charging | O_FAN_CS_REQUEST | fan state, 1 normal / 2 standby | – | `DEF1AB69/100` |

See the [channel index](../channels.md) and [engine specification](../../specs/engine.md).
