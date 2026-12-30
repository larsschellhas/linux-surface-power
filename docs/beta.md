# Beta: the daemon controls your power limits all the time

The step after the [control test](control-test.md): the daemon starts with every boot and writes your power limits, without you watching.
It is **not a release**: your device is not validated, and we want to hear what it does over days.

## Who
Join only after your device issue announces that the beta is open. See the [current tester requests](plan.md#help-wanted). Before we open a device:
1. it is in the module's device table and the [control test](control-test.md) passed on it;
2. **every input its configuration reads has a value on Linux**: from the kernel's drivers, or through the SSAM debug device
   (`surface_aggregator_cdev`, part of the kernel; the installer loads it). Which inputs come through the debug device is noted in the
   device issue. A device whose skin temperature sensors have no kernel node is not opened: the daemon reads them only from the kernel;
3. one control run was evaluated without a safety problem, with at least **10 minutes under load, 10 minutes on battery and one suspend
   of at least a minute**, sent as the journal and the time series (`/var/lib/surface-power/series-*.csv`); the load comes from
   `scripts/control-load.py` (CPU, and the dGPU where the configuration limits it), whose `control-load-*.json` goes with them.
   Its `counts_for_beta` field covers the load portion. The time series and journal are still needed for the battery and suspend checks;
4. the [heat requests](control-test.md#heat-requests-only-when-we-ask-before-the-beta) stages 0 and 1 were carried out on the device, and
   stage 3 once on the same family of distribution (passed so far: Ubuntu/Debian);
5. its profile passes our safety simulation ([results](research/17-safety-simulation-results.md)).

## Please read first
- **Experimental software that runs unattended.** The daemon can set limits **higher** than your firmware does. If the device gets too
  hot, it may hibernate it, suspend it or power it off, in the last step by force.
- Your device's configuration may also ask for hibernation when the battery is almost empty (on the Pro 10: at 1 % without a charger);
  the daemon then does that, or suspends where hibernation is not set up.
- A reboot does **not** end the beta: the daemon starts again. See "If something goes wrong".
- thermald is disabled while the beta is installed.
- **After a kernel update the daemon does not run** until you install again (below), unless the new kernel contains the module itself.
  Your firmware's limits apply meanwhile.
- The module the installer builds is not part of the kernel and taints it. If your kernel already contains the module and has loaded it, the
  installer uses that one.

## Requirements
The checkout of this repository; the headers of your running kernel, `make` and a compiler (not needed if your kernel contains the module); Python with `venv` and `setuptools` (Debian,
Ubuntu: `linux-headers-surface build-essential python3-venv python3-setuptools`). If `cat /sys/module/module/parameters/sig_enforce`
shows `Y`, a module signing key your system trusts. Use the key from the control test or follow the [signing setup](specs/tester-kit.md#8-signing).

## Install
```bash
git pull
```
Only if you use tuned:
```bash
sudo systemctl mask --now tuned tuned-ppd
```
Stop your own scripts or services that write power limits, for good. Then:
```bash
sudo sh scripts/install-beta.sh
```
The installer builds the module for the running kernel (or uses the kernel's own), signs it where required, and starts the daemon with the
writable module.
It enables the daemon at boot and disables thermald. It can take over an installed control test. Other daemon installations and
separate module setups must be removed first. Build and signing checks run before installation. If loading fails after installation
has begun, use the removal command below.

Check that it controls, **and check again after a reboot**:
```bash
journalctl -b -u surface-powerd -o short-iso --no-hostname
```
The latest start must show `mode control` and `PL path mmio`. If they say `dry-run` or `PL path msr`, remove it (below) and post the log.

## After an update
- **New kernel:** boot it and look at `journalctl -b -u surface-powerd`. If it says `Skipped due to 'exec-condition'`, make sure the
  headers of the new kernel are installed, then `git pull` and run `sudo sh scripts/install-beta.sh` again. If it shows `mode control` and
  `PL path mmio`, your kernel contains the module and nothing is to be done.
- **New version of this project:** `git pull`, then run the installer again.

## If something goes wrong
Stop it and keep it from starting:
```bash
sudo systemctl disable --now surface-powerd
```
Check the journal for this stop using the [restore verification](control-test.md#verify-restoration). Keep the daemon
disabled if restoration fails or cannot be verified. Save the journal and reboot. If the machine misbehaves before you
can disable the service, add `systemd.mask=surface-powerd.service` to the kernel command line in the boot menu for one
boot, then remove the beta.

## Report
In your device issue, after about a week and whenever something looks wrong (the time series is kept for 7 days):
```bash
journalctl -u surface-powerd -u surface-power-sleep --since "7 days ago" -o short-iso --no-hostname > beta.log
```
```bash
cp /run/surface-power/status.json beta-status.json
```
```bash
cp /var/lib/surface-power/series-*.csv .
```
Say how you used the machine (load, battery, docked, suspends) and what you noticed: heat, fan noise, speed, battery life. Please look
through the files first; issues are public.

## Remove

First disable and stop the daemon as above, and check the restore results. Then remove the installation:

```bash
sudo sh scripts/install-beta.sh --remove
```
The installer removes its files and re-enables thermald if it was enabled before. The time series in `/var/lib/surface-power` stays. If you masked tuned: `sudo systemctl unmask tuned tuned-ppd`.
