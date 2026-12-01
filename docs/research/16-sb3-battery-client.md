# Surface Book 3: how the Windows battery driver feeds the SMF battery channels

01.12.2026, plan G8. Source: `SurfaceBattery.sys` 2.26.139.0 (DriverVer 13.02.2020), sha256
`9d43666080f02266bb226f2db5b90d0faf3796a749435a4b8d3f9a0f01999ef8`, from Microsoft's package
`SurfaceBook3_Win11_22621_25.013.34389.0.msi` (download.microsoft.com, sha256 `3a579be7653a7cc8ccb27c198612e07a376185e9e6af2b64235a6a02af1c3b95`;
its power tracker, SMF client and SMF framework drivers are byte-identical to the copies held locally before). The same driver version was installed in
the Windows of the reference device when it was measured on 08.11.2026 (driver list of that day; the installed file itself was not compared).
Decompiled with Ghidra 12.2 (760 functions, none failed; raw `tools/fw/decomp/sb3-batt-2026-12-01/`). Markers as in `README.md`.

## Channels [C]
The driver describes the channels of each battery instance under `28B7BD85-B4CD-49F1-B02B-F84E5AA09889`: base 1 for the display part (SAM),
101 for the base (KIP); one routine sends all ten together and marks each one valid:

| Offset | Value | Source |
|---|---|---|
| +0 | charge level in % | remaining / full capacity |
| +1 | `0x53` byte 1 (peak power) | cached record |
| +2 | `0x53` byte 5 (sustained power) | cached record |
| +3, +4 | `0x53` bytes 9 and 11 | cached record |
| +5 | `0x53` byte 17 (rest of platform) | cached record |
| +6 | adapter rating (`0x0F`) | read when `0x0D` reports a supply, else 0 |
| +7 | `0x53` byte 13 (available input power) | cached record |
| +8 | full-charge capacity | |
| +9 | minus the battery rate while discharging, else 0 | |

This is the mapping the daemon uses (`../specs/inputs.md` 6), including `/110` and the 0 on `/7` without a supply. The two batteries are **not** combined
in this driver. A 0 in a field gets no special treatment.

## When the values change and when they are sent [C]
- **The driver asks for `0x53` only when it starts** (the routine with the trace text `UpdateTp`; its only caller is the battery registration; the trace text says it should happen once
  during boot).
- An unsolicited `0x53` event (handled in the routine that processes the EC's battery notifications) overwrites the whole cached record. It starts a send **only if byte 17 differs** from the cached value;
  otherwise the new values wait for the next send.
- The driver's notification worker sends all ten channels on every dynamic-information event (battery percent, after reading the state), after a power-source
  event (it reads `0x0D`, then `0x0F`; **not** `0x53`) and after a `0x53` event that changed byte 17. A resume from hibernation sends the cached values.

Linux differs: `surface_battery` (kernel#195) asks for `0x53` again whenever it updates the battery state after a notification, so it replaces the
record with a fresh answer where Windows keeps the one from the last event.
That is deliberate: the patch says that the EC does not send the event for every power source change [C]. The maintainer (01.12.2026) holds that
old values on Windows would then be a flaw of the Windows driver, not behaviour to copy. **Decided after the capture below (01.12.2026):** the daemon keeps
computing with the values last reported; recorded as DV-13 with its open points (`../specs/deviations.md`).

## What this could explain [H]
- On the SB3 the EC did not send `0x53` from both parts at every source change: going from the Surface PSU to battery, only the display part sent one
  (`/8` 45.72 W); no event came from the base in that capture (`raw/arbeitsordner/Ergebnis-psys-Test.md`, tests 4 and 4b, 08.11.2026; few repetitions).
- If the base sends none while on battery, Windows keeps the base record from its start or last event, taken on a charger. The base's sustained power
  on a charger was 78 – 86 W on the days measured, against 61 – 68 W asked live on battery (01.12.2026).
- With such a cached value the blob's budget `/103 + 0 − /8` would be about 33 – 40 W (78 – 86 − 45.7). The Windows limit on battery was 31.7 – 50.3 W;
  the formula needs `/103` of 77 – 96 W for that range.
- **Not shown:** which events the base sends while on battery, what Windows had cached during the 08.11. runs, and that its steps fall at such events.
  Test: record the raw `0x53` and battery events on Linux through an unplug, a load and a replug, apply the driver's rules above to them, and compare the
  budget with the Windows range.

## Capture of the EC events on Linux, with the driver's rules applied [M, 01.12.2026 18:34 – 18:48]
Raw `raw/arbeitsordner/akkuwert-2026-12/` (`ereignisse.py`, two runs): every battery event of both parts, Linux's values and an own `0x53` request every
5 s; beside them an emulation of the rules above. The main battery phase lasted 4.5 min with a game (18:40:28 – 18:44:56).
- **The base does send `0x53` on battery:** six events: 66.9, 61.2, 57.1 W, **0** (18:40:56, base discharging 49 W), 59.8 W (18:43:27), 63.7 W. All six
  had byte 17 unchanged (13 000).
- **The base sent no dynamic-information event (`0x16`) on battery** in either run (on a charger it did, 10 in the second run); only its power-source
  event at the unplug, which came before its first new `0x53`. The display part sent both.
- **So under the driver's rules nothing new from the base reaches the blob on battery:** its channels would stay at the record of the last send before
  or at the unplug (73.81 W in this run, which came from the script's own start request on a charger). Not even the 0 would arrive.
- **The 0 is the EC's value:** all 30 own requests between the 0 event and the next event also answered 0; in that record the peak power (byte 1) was
  0 too, while the base delivered 50 – 64 W. Why the EC reports 0 is not known.
- **Budget on battery in the 4.5 min:** with Linux's values 15.0 – 27.3 W (mean 16.5); with the emulated rules 15.0 – 31.6 W (mean 27.2; 27.9 – 31.6
  once the display part's new value had been sent). The emulated budget rises with time, because the display part's value falls (45.95 → 42.22 W) and
  is sent. After the Surface PSU the base sent 84.4 – 84.7 W: with such a cached value the budget would be about 38 – 42 W [computed]. Windows' limit
  was 31.7 – 50.3 W and rose over its 8 min run.
- **Limits:** the events were captured under Linux. That Windows receives the same ones, and what it had cached on 08.11., is [H]. The USB-C steps of
  this capture cannot be assigned to actions with certainty and are not evaluated.
