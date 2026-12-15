# Surface.SMF.117.0.0_117.0.0.94.bin

Generated from the decoded SMF graph. Connections show where an input can influence an output. See the device page for Linux adapter coverage and the [rollout matrix](../../plan.md#5-rollout-matrix-per-device) for hardware validation.

- **Decoded text SHA-256 (first 16):** `fca9a4bb209c63ea`
- **Algorithm lines:** 126
- **Runnable blocks:** add_sub_scale (7), conditional_table (4), ewma (5), hysteresis_quantiser (3), hysteresis_table (4), linear_map (3), lookup_table (26), min_max (20), multiplexer (2), multiply_divide (5), pass_through (19), pid_sets (3), variable_pid (2), window_comparator (5)

## Devices and engine variants

| Device | Package file | Variant | Engine graph usable |
|---|---|---|---|
| [Surface Pro 11 (Snapdragon, arm64)](../surface-pro-11-snapdragon.md) | `Surface.SMF.117.0.0_117.0.0.94.bin` | `direct` | yes |

## Controllers

| Controller | Instance | Block | Device outputs affected |
|---|---|---|---|
| 19 | 1 | `pid_sets` | `110DF2A4/3`, `9BBB8910/5`, `9BBB8910/20`, `9BBB8910/21`, `9BBB8910/22` |
| 20 | 1 | `pid_sets` | `110DF2A4/3`, `9BBB8910/5`, `9BBB8910/20`, `9BBB8910/21`, `9BBB8910/22` |
| 21 | 1 | `pid_sets` | `110DF2A4/3`, `9BBB8910/5`, `9BBB8910/20`, `9BBB8910/21`, `9BBB8910/22` |
| 3 | 1 | `variable_pid` | `9BBB8910/5`, `9BBB8910/20`, `9BBB8910/21`, `9BBB8910/22` |
| 4 | 1 | `variable_pid` | `9BBB8910/5`, `9BBB8910/20`, `9BBB8910/21`, `9BBB8910/22` |

## Inputs

| Channel | Name | Meaning |
|---|---|---|
| `049E36F2/2` | I_SYS_PWR | system power from the power meters, mW |
| `049E36F2/6` | I_MAXIM_SYS_PWR | system power from the Maxim power monitor (name from the table order) |
| `049E36F2/9` | I_USB_SOURCE_PWR | power out of the USB-C ports, mW |
| `28B7BD85/1` | I_BATT1_RSOC | charge level of battery 1, % |
| `28B7BD85/3` | I_BAT_MAX1 | battery sustained power, mW |
| `28B7BD85/5` | I_BAT_VNL1 | battery open-circuit voltage, mV |
| `28B7BD85/7` | I_PSU_SIZE | power supply rating, mW |
| `28B7BD85/8` | I_IPL_TOP | available input power, mW |
| `28B7BD85/12` | I_BCDR1_I | battery current, mA (+ discharging) |
| `28B7BD85/13` | I_BDR_EWMA1_LVL | discharge-rate EWMA level |
| `2DD6960F/1` | I_SLIDER | power slider 1–10 |
| `2E8B14C2/505` | – | SAM sensor 5 |
| `2E8B14C2/509` | – | SAM sensor 9 |
| `5D0EE597/1` | I_LID | lid open/closed |
| `8060B17F/1` | I_POSTURE | posture 1–5 |
| `8060B17F/2` | I_EXT_DISPLAY | external display connected |
| `8060B17F/3` | I_CAMERA | camera in use |
| `8060B17F/9` | I_SURF_DOCK | Surface Docks attached |
| `87008365/112` | I_CPU_TEMP_AVG | averaged CPU temperature (client-computed) |
| `87008365/200` | I_AMBIENT_AI | estimated ambient temperature (client-computed) |
| `99999999/1` | I_NULL | placeholder, never provided |
| `DEF1AB69/100` | I_MS_NOTIFY | Modern Standby phase 1–5 |

## Outputs and their inputs

Outputs are grouped by their SMF interface. An empty input column indicates that the static graph has no path from a device input to that output. Ranges use the units of the blob.

| Channel | Interface | Name | Meaning | Default / max / min | Inputs that can affect it |
|---|---|---|---|---|---|
| `0B7B5350/54` | power limits | O_SYS_AVG | psys PL1, platform long-term | 45000 / 250000 / 15000 | `99999999/1` |
| `0B7B5350/55` | power limits | O_SYS_MAX | psys PL2, platform short-term | 90000 / 250000 / 15000 | `049E36F2/9`, `28B7BD85/5`, `28B7BD85/8`, `2DD6960F/1`, `99999999/1` |
| `0B7B5350/70` | power limits | O_BATT_MODE | battery mode (1 = adapter rating 0, i.e. on battery) | – | `28B7BD85/8` |
| `110DF2A4/1` | thermal notifications | O_HOT | hibernate request at 2 (thermal policy of zone `TPOL`) | – | `28B7BD85/1`, `28B7BD85/7`, `2E8B14C2/505`, `2E8B14C2/509` |
| `110DF2A4/2` | thermal notifications | O_CRT | critical shutdown request at 2 (thermal policy of zone `TPOL`) | – | `2E8B14C2/505`, `2E8B14C2/509` |
| `110DF2A4/3` | thermal notifications | O_MINPWR2 | minimum-power flags (bit mask 0-7 of three controllers) | – | `28B7BD85/1`, `28B7BD85/3`, `28B7BD85/8`, `28B7BD85/12`, `28B7BD85/13`, `2DD6960F/1`, `2E8B14C2/509`, `8060B17F/2`, `8060B17F/3`, `8060B17F/9`, `99999999/1` |
| `87008365/220` | client-computed channels | O_FAST_MAXIM_POLLING | fast power-meter polling | – | `049E36F2/6`, `28B7BD85/8`, `28B7BD85/12`, `2E8B14C2/509` |
| `9BBB8910/5` | thermal throttle requests | O_WTMF_GFX | throttle request for the GPU, % (100 = none) | 100 / 100 / 0 | `049E36F2/2`, `28B7BD85/1`, `28B7BD85/3`, `28B7BD85/8`, `28B7BD85/12`, `28B7BD85/13`, `2DD6960F/1`, `2E8B14C2/509`, `5D0EE597/1`, `8060B17F/1`, `8060B17F/2`, `8060B17F/3`, `8060B17F/9`, `DEF1AB69/100` |
| `9BBB8910/20` | thermal throttle requests | O_WTMF_E_CORES_C1 | throttle request for a CPU cluster, % (100 = none) | – | `049E36F2/2`, `28B7BD85/1`, `28B7BD85/3`, `28B7BD85/8`, `28B7BD85/12`, `28B7BD85/13`, `2DD6960F/1`, `2E8B14C2/509`, `5D0EE597/1`, `8060B17F/1`, `8060B17F/2`, `8060B17F/3`, `8060B17F/9`, `DEF1AB69/100` |
| `9BBB8910/21` | thermal throttle requests | O_WTMF_P_CORES_C2 | throttle request for a CPU cluster, % (100 = none) | – | `049E36F2/2`, `28B7BD85/1`, `28B7BD85/3`, `28B7BD85/8`, `28B7BD85/12`, `28B7BD85/13`, `2DD6960F/1`, `2E8B14C2/509`, `5D0EE597/1`, `8060B17F/1`, `8060B17F/2`, `8060B17F/3`, `8060B17F/9`, `DEF1AB69/100` |
| `9BBB8910/22` | thermal throttle requests | O_WTMF_P_CORES_C3 | throttle request for a CPU cluster, % (100 = none) | – | `049E36F2/2`, `28B7BD85/1`, `28B7BD85/3`, `28B7BD85/8`, `28B7BD85/12`, `28B7BD85/13`, `2DD6960F/1`, `2E8B14C2/509`, `5D0EE597/1`, `8060B17F/1`, `8060B17F/2`, `8060B17F/3`, `8060B17F/9`, `DEF1AB69/100` |
| `9BBB8910/62` | thermal throttle requests | O_WTMF_PARK | passive limit of zone `TPOL`, % (processor aggregator device) | – | `2E8B14C2/509`, `DEF1AB69/100` |
| `9BBB8910/103` | thermal throttle requests | O_MDM_SKIN | throttle request, % (100 = none) | 100 / 100 / 0 | `2E8B14C2/509` |
| `9BBB8910/104` | thermal throttle requests | O_MDM_MJCT | throttle request, % (100 = none) | – | `2E8B14C2/509` |
| `9BBB8910/105` | thermal throttle requests | O_MDM_MBJ0 | throttle request, % (100 = none) | – | `2E8B14C2/509` |
| `9BBB8910/200` | thermal throttle requests | O_WTMF_NPU | throttle request, % (100 = none) | – | `2E8B14C2/509` |
| `B620798F/101` | fan and charging | – | minimum fan speed, rpm (fan 1) | – | `87008365/112`, `99999999/1` |
| `B620798F/111` | fan and charging | – | fan noise upper limit, SPL (fan 1) | – | `28B7BD85/7`, `DEF1AB69/100` |
| `B620798F/201` | fan and charging | O_FAN1_PROFILE | fan profile, 1-4 (fan 1) | – | `2DD6960F/1`, `2E8B14C2/509` |
| `B620798F/301` | fan and charging | O_FAN_CS_REQUEST | fan state, 1 normal / 2 standby | – | `DEF1AB69/100` |

See the [channel index](../channels.md) and [engine specification](../../specs/engine.md).
