# Control test: the daemon controls your power limits

A first supervised run of about 30 minutes, with the daemon writing PL1 and PL2 through our kernel module, the way Windows does.
Running it all the time is the next step, the [beta](beta.md).

**Who:** follow the [current invitation in the plan](plan.md#help-wanted). Your device must be in the module's table,
its module stages and first write must have passed, and its profile must pass the
[safety simulation](research/17-safety-simulation-results.md).

**Please read first.** This is experimental software. Our safety simulation checks every device profile with the blobs of its devices, and we ask for this test only on devices whose profile passes it ([results](research/17-safety-simulation-results.md)). It runs on a model, not on your device. If your device gets too hot, the daemon may hibernate it, suspend it or power it off, in the last step by force. It tries to hibernate only where resume is set up. Suspend, power-off and forced power-off have been tested on one device, a Surface Book 3 15", with a lowered test temperature. Hibernation has not been tested properly yet: it was not set up on that machine. The daemon can set limits
**higher** than your firmware does. Save your work, stay at the machine and use the charger. A reboot brings back the firmware values.

All commands run in the checkout. The daemon is installed for the test as a complete installation, which needs Python with `venv` and
`setuptools` (Debian, Ubuntu: `python3-venv python3-setuptools`).

## 1. Prepare
```bash
git pull
```
Record which services are running, then stop the ones that write power limits, including your own. For thermald:
```bash
sudo systemctl stop thermald
```
Only if you use tuned (it comes back by itself unless masked):
```bash
sudo systemctl mask --runtime --now tuned tuned-ppd
```
```bash
sudo modprobe -a msr surface_aggregator_cdev
```

## 2. Load the module with write permission
If your kernel already contains the module, skip this step. That is the case if this prints `kernel module in use`:
```bash
[ -d /sys/module/surface_rapl_mmio ] && [ ! -e /sys/module/surface_rapl_mmio/parameters/allow_write ] && echo "kernel module in use"
```
Otherwise build and load ours:
```bash
build_dir=$(mktemp -d)
cp kernel/surface-rapl-mmio/Kbuild kernel/surface-rapl-mmio/Makefile \
   kernel/surface-rapl-mmio/surface_rapl_mmio.c "$build_dir/"
make -C "$build_dir"
```
If `cat /sys/module/module/parameters/sig_enforce` shows `Y`, sign the module with your enrolled key.
Use the paths reported by the check. See the [signing guide](specs/tester-kit.md#8-signing) for setup.
This example uses the standard Debian-based key paths:
```bash
sudo /lib/modules/"$(uname -r)"/build/scripts/sign-file sha512 /var/lib/shim-signed/mok/MOK.priv /var/lib/shim-signed/mok/MOK.der "$build_dir/surface_rapl_mmio.ko"
```
```bash
sudo insmod "$build_dir/surface_rapl_mmio.ko" allow_write=1
```

## 3. Install and start the daemon
```bash
sudo sh scripts/install-control-test.sh
```
This installs a copy of the checkout in `/opt/surface-power`, the service `surface-powerd` as we ship it (sandbox, watchdog, restart after a
failure), the sleep hook, which puts the firmware values back before every sleep and resumes control afterwards, and, where your
device's configuration has a limit for an NVIDIA GPU, the helper that applies it as a clock cap. The service is not
enabled: after a reboot the daemon does not run. The script refuses to overwrite another installation of the daemon. After a `git pull`, run
it again.
```bash
journalctl -fu surface-powerd
```
The first lines must say `mode control` and `PL path mmio`. If they say `dry-run` or `PL path msr`, stop (step 5) and post the log.

## 4. Use the machine for about 30 minutes
Include idle time, load and a suspend of at least one minute. For a run to count towards the beta, follow the
[load and battery requirements](beta.md#who). Run the load tool without sudo and let it finish before suspending:
```bash
python3 scripts/control-load.py
```
It loads the CPU for 10 minutes, and the NVIDIA GPU as well where your device's configuration limits it (Surface Book, Laptop Studio).
For the GPU part it needs `ffmpeg` with NVIDIA support; if that is missing, it starts nothing and tells you what to install. It stops by
itself if the daemon leaves control or the CPU gets too hot, and saves `control-load-<time>.json`. After the resume, with the daemon still running:
```bash
sudo python3 -B scripts/mmio-pl-read.py | tee after-resume.txt
```
Stop early if fans or temperatures behave oddly, or the log shows `emergency` or `yielded`.

## 5. Stop and remove
```bash
sudo systemctl stop surface-powerd
```
Save the log, the last status and the daemon’s time series:
```bash
journalctl -b -u surface-powerd -u surface-power-sleep -o short-iso --no-hostname > control-test.log
```
```bash
cp /run/surface-power/status.json control-status.json
```
```bash
cp /var/lib/surface-power/series-*.csv .
```
Confirm that the daemon stopped and [check the journal for restore errors](#verify-restoration) before unloading the module
(the kernel's own module too; it is back after the next boot).

```bash
sudo rmmod surface_rapl_mmio
```
```bash
sudo python3 -B scripts/mmio-pl-read.py | tee after-stop.txt
```
Compare the MMIO values with the pre-test values where available, then remove the installation:

```bash
sudo sh scripts/install-control-test.sh --remove
```
Once restoration is verified, remove the temporary build directory and restore the services you stopped in step 1. If you masked tuned for the test,
undo the temporary mask with `sudo systemctl unmask --runtime tuned tuned-ppd`. Start only the services that were running before.

### Verify restoration

Inspect the journal for this stop, including the `surface-power-reset` output from systemd’s `ExecStopPost` step.
The daemon can print `stopped; firmware values restored` after a failed restore. Look for `restore failed`,
an unreadable snapshot, a GPU cap removal failure or a warning that a setting requires a reboot.
If the reset helper subsequently confirms restoration, keep both messages in the report. A warning that a setting
requires a reboot still applies.

If restoration fails or cannot be verified, keep the daemon stopped, save the journal, and reboot before resuming
testing. Report the failure even if the reboot resolves it.

## 6. Post
Review the files before posting in your public device issue. Include `control-test.log`, `control-status.json`,
the `series-*.csv` files from this run, `after-resume.txt`, `after-stop.txt` and, if you ran the load tool,
`control-load-*.json`. Say how long the machine was under load, on battery and suspended, and what you noticed.

## Heat requests (only when we ask, before the beta)
The daemon may have to put a hot machine to sleep or power it off. This test shows that it really can on your device. For one stage, the
temperature of the daemon's own hibernate request is lowered from 60 °C to 42 °C, which load reaches; everything else stays as installed.
The [beta criteria](beta.md#who) say which stages are required. Stages 0, 1 and 3 passed on a Surface Book 3 15"
with Zorin OS 18 (Ubuntu 24.04 base). Stage 1 verified suspend on that machine. Successful hibernation remains unverified.

**Save your work and stay at the machine.** Do steps 1 to 3 first (module loaded, daemon in control). Then one stage at a time; each asks
you to type `yes` and puts load on the CPU by itself:

Dry run, the request is only logged and nothing sleeps:
```bash
sudo python3 scripts/thermal-action-test.py 0
```
The machine hibernates (where that is set up) or suspends; wake it with the power button:
```bash
sudo python3 scripts/thermal-action-test.py 1
```
**The machine powers off:**
```bash
sudo python3 scripts/thermal-action-test.py 3
```
If a stage says it is too warm to start, let the machine cool. If the temperature is not reached within the time limit, add `--temp 40`.
Stop if anything else happens than described.

Switch the machine on again (a module you loaded by hand is gone and the daemon does not start by itself), then save the log, remove the installation and
post `heat-test.log` in your device issue:
```bash
journalctl -u surface-powerd -u surface-power-sleep --since today -o short-iso --no-hostname > heat-test.log
```
```bash
sudo sh scripts/install-control-test.sh --remove
```

Restore the services you stopped during preparation as in step 5.
