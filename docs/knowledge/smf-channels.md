# Tracing an SMF input or output

An SMF channel is identified by its interface GUID and channel number [C].
The documentation shows the first eight characters of the GUID, for example `0B7B5350/51`.
The number alone does not identify a channel. See the [blob format](../specs/blob-format.md)
for line types and channel references.

1. Find the channel in the [generated channel index](../devices/channels.md) to see its meaning,
   reference Linux mapping, and which devices use it.
2. Open the device page for its adapter coverage and follow the firmware filename to the individual
   blob. The blob page shows which controllers use the configuration and which device inputs can
   influence each output, including through internal nodes [C, decoded graph].
3. Read the [input](../specs/inputs.md) or [output](../specs/outputs.md) spec for units, conditions
   and profile options. Check [rollout evidence](../plan.md#5-rollout-matrix-per-device) for the
   actual device.

## Example: Intel package PL1

`0B7B5350/51` is the package's long-term power limit [C,
[Intel output research](../research/10-outputs.md)]. On the
[Surface Book 3 15-inch device page](../devices/surface-book-3-15.md#outputs), the channel leads
to the package powercap constraint. The [MMIO daemon spec](../specs/kernel-mmio-daemon.md)
defines how the daemon selects between MSR and MMIO. The
[RAPL findings](rapl-power-limits.md) explain why an enabled firmware copy can still cap package
power and link to measurements.

A graph connection describes a possible influence. The current controller state, input validity
and branch conditions determine which value is selected. On Linux, adapter availability, the
device profile and the supervisor determine whether that value can be used for a write. See the
[engine](../specs/engine.md) and [supervisor](../specs/supervisor.md) specifications.

## When a value is missing

The [input spec](../specs/inputs.md#7-polling-and-cost-nfr-4) defines how supported adapters hold a last
good reading. The [supervisor](../specs/supervisor.md#2-device-detection-fr-d1--fr-d3) uses the channel's
output paths to decide whether control can start. During a run the
[emergency rules](../specs/supervisor.md#4-emergency-rules-fr-s4-d) track monitored inputs.
PL3 and PL4 also have a [separate output guard](../specs/outputs.md#31-holding-pl4-and-pl3-while-their-ec-inputs-are-invalid-d)
when EC power data on their path is invalid.

## Windows' own name for a channel

The Surface Power Tracker driver carries a table of interface, channel, category and name: 791 rows in the build with sha256
prefix `90ecc3be` (`0B7B5350/70` = `O_BATT_MODE`, `0B7B5350/71` = `O_MINPWR`) [C,
[remaining outputs 2.7](../research/12-remaining-outputs.md#27-0b7b535071-o_minpwr-on-the-pro-8-go-3-laptop-go-2-and-laptop-studio-13122026-c)].
A name says what Windows calls the channel, not what a driver does with it, and it counts only for a device that ships that build.

A channel for which the CPU client has no register can still have several receivers: the client itself (to pass it on), the power
tracker and the telemetry driver. Before calling an output unneeded, search its interface GUID in every file of the complete driver
package, not only in the drivers already decompiled [C, the telemetry driver had been missed for channel 71].

An output that all of its receivers only record is listed as "Windows telemetry only" ([spec outputs 10](../specs/outputs.md#10-outputs-that-need-no-linux-path-adaptersnotneededpy)).
Two are known: `0B7B5350/71` and `110DF2A4/3` [C].
