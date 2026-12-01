# dGPU of the Surface Book 3 15" (GTX 1660 Ti Max-Q): clock caps and power

Step test of 01.12.2026 (SB3 15", kernel 7.3.6-1-surface, driver 595.99.02, AC, daemon stopped, NVML as root, one run; script and raw data
`raw/arbeitsordner/dgpu-sprung-2026-12/`). Load: ffmpeg `bilateral_cuda` + `hevc_nvenc` (`sb3-test-practice.md`), a compute load, **not a game**.
Nothing here is transferred to another GPU or driver.

## Power after a cap change [M]
- Steps between graphics-clock caps (eight with a power change of 4.7 – 27 W, three repeats each, sampled every 0.1 s): power has left the old value by
  10 % after 0.13 s and stays within 10 % (at least 1 W) of the new value after 0.13 – 0.43 s (means of the repeats). 2 s after the change every step is
  within 2 % of its final value. A controller that samples every 2 s or slower reads the new cap's power at its next sample.

## Power over the cap [M]
| Cap MHz | 300 | 360 | 450 | 600 | 750 | 900 | 1050 | 1200 | 1290 | 1380 | 1470 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| W, caps rising (GPU 49 – 75 °C) | 20.6 | 24.2 | 25.8 | 28.1 | 30.6 | 33.1 | 37.3 | 43.4 | 48.0 | 53.6 | 60.5 |
| W, caps falling (GPU 63 – 86 °C) | 22.3 | 26.1 | 27.6 | 30.6 | 33.9 | 37.7 | 42.9 | 49.7 | 53.5 | 57.4 | 62.4 |
| frames per second (rising / falling) | 2.0 / 2.0 | 4.6 / 4.6 | 5.7 / 5.7 | 7.6 / 7.6 | 9.3 / 9.3 | 11.1 / 11.1 | 13.3 / 13.3 | 15.2 / 14.9 | 16.6 / 16.3 | 17.6 / 17.1 | 18.2 / 17.7 |

- **Lowest graphics clock:** the card lists 300 – 2100 MHz at memory clocks of 810, 5001 and 6001 MHz, and 300 – 645 MHz at 405 MHz
  (`nvidia-smi -q -d SUPPORTED_CLOCKS`). No cap below 300 MHz is on the list.
- Without a cap: 62.8 W at 1484 MHz; NVML throttle bit `0x4` (software power cap) there and in part of the samples at 1470 MHz.
- **Slope** between neighbouring steps: 15 – 57 MHz per watt. It is small (power rises fast with the clock) above 1000 MHz (15 – 32) and large between
  360 and 900 MHz (47 – 57); 300 – 360 MHz is an exception (16). A climb in a game on the same day gave about 60 (400 – 900 MHz) and 30 (900 – 1290 MHz)
  (daemon time series). The figure of about 10 MHz/W behind the stand-in's gain (`specs/outputs.md` 6) was not seen in either.
- **Temperature:** at the same cap the hotter pass drew 1.7 – 6.3 W more at the same throughput (below 1470 MHz). That leakage is the cause is [H].
- **300 MHz is a poor operating point** for this load: 2.0 frames/s against 4.6 at 360 MHz, for 3.6 – 3.8 W less. From 360 to 900 MHz the throughput is
  close to proportional to the clock; at 300 MHz it is about half of that line. Cause not shown [H]; whether a game behaves the same is not measured.

## Memory clock [M]
- Memory clocks the card lists: 405, 810, 5001, 6001 MHz (`nvidia-smi -q -d SUPPORTED_CLOCKS`).
- `nvmlDeviceSetMemoryLockedClocks` for 5001 and for 810 MHz returns 3 (`NVML_ERROR_NOT_SUPPORTED`). Other ways to set the memory clock were not tried.
- Under this load the memory ran at 6000 MHz (as NVML reports it) in P-state 0 in all 4940 samples, also at a graphics cap of 300 MHz: the driver did
  not lower it on its own.

## After a failed hibernation [M, 01.12.2026, one occurrence]
- A hibernation failed while saving the image (`PM: Image saving failed: -28`); the NVIDIA driver logged warnings in `nv_restore_user_channels` and
  `nv_set_system_power_state` while restoring. After the resume `nvmlDeviceGetHandleByPciBusId_v2` returned 999: the daemon's stand-in gave up about
  8 s after the resume and again 10 s after a daemon restart (journal). No reboot had followed at 15:27, and the stand-in was still off.
- Whether the driver recovers without a reboot was not tested [H: it does not].
- After the reboot at 16:22 the stand-in was acting again (status with a power reading at 16:27, no NVIDIA warning since the boot).

## The stand-in's law of 01.12.2026 in a game, under the installed unit [M, 01.12.2026 17:19 – 17:24, daemon time series]
- Plugging in the Surface PSU, cap at the 300 MHz floor, target to 50 W: 48 W reached 16 – 18 s after the target (the former law: about 2 min 45 s
  the same day). Plugging in USB-C (65 W): within 2 W of the 55.1 W target 24 s after plugging, 10 s after the target's last step; at most 56.2 W.
- Back to the Surface PSU, target 55.1/59.3 → 50 W: 55.8 → 49.7 W within about 10 s, then 49.7 – 50.4 W. Unplugging, target 15 W: at the floor within 6 s.
  No oscillation; the stand-in stayed ready. At the end of the game the cap rose in one step from 1275 to 1530 MHz (light load).
- At the floor the game drew about 22 – 23 W.

## What the blob asks for, by power source [C for the blob lines, M for the inputs]
- Output 201 is the smallest of six branches (limited to 15 – 70 W). With the power source three change: the adapter table (50.016 W on the Surface
  PSU, `28B7BD85/7` = 120000; 70 W with 65000), the slider table (70 W in slider 5, 55 W in 6) and the power budget
  `28B7BD85/103 + /7 − /8` (limited to 10 – 70 W; `/103` base `0x53` @5 "sustained power", `/7` adapter rating, `/8` display-part available input power).
- **USB-C 65 W:** the budget binds: `/103` + 65000 − 73494, recorded 44.9 – 59.3 W as `/103` went from 53.4 to 67.8 W. The recorded targets equal the
  replay of the blob to the milliwatt. So the blob does allow more than 50 W without the Surface PSU.
- **Adapter table:** 50.016 W only for ratings `/7` of 95 000 – 150 000 mW; below and above it gives 70 W, that is no cap (replay of the blob with every
  rating from 1 to 200 W in 1 W steps and the two edges). Without that cap the highest value is then 65.003 W, the upper value of the base skin loop
  (`2E8B14C2/609`), with a cold base. On the Surface PSU the rating reads 120 000. While the GPU held 55.2 W on USB-C the base battery discharged with
  29.0 – 35.3 W (33 W on average) [M, 01.12.2026].
- **Battery:** `/7` is 0, so the budget is `/103 − /8` with `/8` about 44 W. Under the game's load `/103` went 65000 → 57010 → 52690 → 49140 and then
  **0** while the base battery's discharge rose to 55 – 66 W; the target was then the clamp of 15 W. 265 of 585 battery rows of 01.12. read 0; the
  battery rows of the series of 24.11. and 26.11. (other loads) never did. What the 0 means, and whether Windows sees it, is not known [H].
- Windows on this device: its NVIDIA limit read 31.7 – 50.3 W on battery **with the GPU unloaded** (utilisation 0 %, CPU load only; the draw there is not
  measured), and 65 W with only USB-C under GPU load (`../research/01-sb3-root-cause.md`, raw run summary of 08.11.2026). Where `01` says the GPU was
  "held" at 31.7 – 50.3 W, that is the limit, not a measured draw (note of 01.12.2026).
- **How the value reaches the daemon** [C, kernel#195]: `power_supply/BAT2/dptf/*` holds the last 21-byte record, either from the driver's own `0x53`
  request (when it updates the battery state after a notification) or from an unsolicited EC event `0x53`, which is copied whole and unchecked. Which of
  the two delivered the 0 is not known [H: the event].

## Battery operation: the low target is not only the 0 [M, 01.12.2026 17:58 – 18:00; the replay is [H]]
Read-only run (raw `akkuwert-2026-12/`): kernel attributes of `BAT2` every second, own `0x53` requests to both battery parts every 2 s, game on battery.
- `/103` did **not** read 0 this time: the EC answered 61.3 – 67.9 W to the own requests throughout; the kernel attribute never held 0.
- The kernel attribute changes only now and then (it equalled the live answer in 6 of 74 samples, at its updates); the live value moves all the time
  (differences up to a few watts).
- **Even so the daemon's target on battery was only 15.6 – 23.4 W:** `/103` minus `/8` (display part's available input, 44.2 – 46.1 W). The 0 of the
  earlier run only pushed it to the 15 W clamp. For Windows' 31.7 – 50.3 W this formula would need `/103` of about 76 – 96 W at the same `/8`; the EC
  did not answer that on battery here.
- **Replay of the Windows battery runs of 08.11.2026** (S2-kurz and S2: logged base discharge fed as `/110`, slider 6, charge level estimated from the
  remaining capacity): with the budget as the daemon computes it (`/103` = 64 W assumed) the target stays at 19 W, 22 W below Windows on average.
  Without the budget branch the base-discharge loop (`/110`) starts at 44.00 W, where Windows first read 43.88 W (as on the Surface PSU, where
  50.016 W reads as 49.64 W), but then runs apart: Windows also read 31.7, 36.2, 36.8 and 40.0 W where the replay has 43 – 55 W. **Neither explains
  Windows.** What Windows' core receives on `/103`, `/8` and `/7` on battery is not known; the ETW traces of 08.11. hold no such values.
- **Windows' battery driver** [C, `../research/16-sb3-battery-client.md`]: same channels as ours, the two batteries are not combined; it asks for `0x53`
  only at its start, then takes the values from EC events and sends them on at battery or power-source events. Linux asks again after notifications.
  That Windows computes the battery budget with a base value left from the charger is [H].
- **Event capture** [M, 01.12.2026, `../research/16-sb3-battery-client.md`]: on battery the base sent `0x53` events (among them the 0, which own requests
  confirmed as the EC's current value for 2.5 min) but no `0x16`. Under the Windows driver's rules none of them would reach the blob: the base value
  stays as it was at the unplug. Emulated Windows budget 28 – 32 W in that run against 15 – 27 W with Linux's fresh values.
- **The blob's base-discharge loop does not replace the budget** [C, engine replay with a constant discharge, 01.12.2026]: without the budget branch, at
  95 % charge the loop (`/110`) goes from 65 W to 44 W when the discharge is high and stays there, also at 75 – 85 W for 15 min (41 W at 50 % charge,
  35 W at 20 %).
- **With fresh values the budget keeps the base near what the EC calls sustained** [M for the figures, H for the meaning of `/103`]: with the GPU held at
  its floor (about 22 W) the base discharged with 55 – 65 W, against 57 – 68 W reported as sustained power (and 0 at times). More GPU power on battery
  would come on top. The Windows battery run with a 31.7 – 50.3 W limit had no GPU load (utilisation 0 %), so it does not show what Windows draws there.
