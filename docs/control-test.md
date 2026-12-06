# Control test: the daemon controls your power limits

A first supervised run of about 30 minutes, with the daemon writing PL1 and PL2 through our kernel module, the way Windows does.
Running it all the time is the next step, the [beta](beta.md).

**Who:** devices whose three module steps and first write passed in `surface-power-check` **and** that are in the module's device table (today
the Pro 10 for Business `…_2079` and the Pro 8 `…_1983`). The Pro 8 cannot run it yet: its kernel has no temperature sensor node, so the daemon
stays in dry-run. A Pro 9 can join once its module steps have passed and we have added it to the table.

**Please read first.** This is experimental software. Our safety simulation checks every device profile with the blobs of its devices, and we ask for this test only on devices whose profile passes it ([results](research/17-safety-simulation-results.md)). It runs on a model, not on your device. If your device gets too hot, the daemon may hibernate it, suspend it or power it off, in the last step by force. It tries to hibernate only where resume is set up. Suspend, power-off and forced power-off have been tested on one device, a Surface Book 3 15", with a lowered test temperature. Hibernation has not been tested properly yet: it was not set up on that machine. The daemon can set limits
**higher** than your firmware does. Save your work, stay at the machine and use the charger. A reboot brings back the firmware values.

All commands run in the checkout. The daemon is installed for the test as a complete installation, which needs Python with `venv` and
`setuptools` (Debian, Ubuntu: `python3-venv python3-setuptools`).

## 1. Prepare
```bash
git pull
```
Stop everything else that writes power limits, your own services included:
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
```bash
rm -rf /tmp/srm && cp -r kernel/surface-rapl-mmio /tmp/srm && make -C /tmp/srm
```
Only if `cat /sys/module/module/parameters/sig_enforce` shows `Y`: sign it with your enrolled key (the check names its folder; this is the
usual one on Debian-based systems):
```bash
sudo /lib/modules/$(uname -r)/build/scripts/sign-file sha512 /var/lib/shim-signed/mok/MOK.priv /var/lib/shim-signed/mok/MOK.der /tmp/srm/surface_rapl_mmio.ko
```
```bash
sudo insmod /tmp/srm/surface_rapl_mmio.ko allow_write=1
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
Some minutes idle, some under load, and **one suspend** of at least a minute. A run that counts towards the beta needs at least 10 minutes
under load and 10 minutes on battery ([beta](beta.md)). For the load, without sudo:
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
The log must end with `stopped; firmware values restored`. Save the log, the last status and the daemon's time series:
```bash
journalctl -b -u surface-powerd -u surface-power-sleep -o short-iso --no-hostname > control-test.log
```
```bash
cp /run/surface-power/status.json control-status.json
```
```bash
cp /var/lib/surface-power/series-*.csv .
```
```bash
sudo rmmod surface_rapl_mmio
```
```bash
sudo python3 -B scripts/mmio-pl-read.py | tee after-stop.txt
```
```bash
sudo sh scripts/install-control-test.sh --remove
```
Then start thermald again (`sudo systemctl start thermald`; with tuned: `sudo systemctl unmask --runtime tuned tuned-ppd` and
`sudo systemctl start tuned tuned-ppd`) and your own services.

**If something went wrong** and the log has no `firmware values restored`: reboot.

## 6. Post
In your device issue: `control-test.log`, `control-status.json`, the `series-*.csv` files, `after-resume.txt`, `after-stop.txt`, whether you
had the machine under load and on battery, and anything you noticed. Please look through the files first; issues are public.

## Heat requests (only when we ask, before the beta)
The daemon may have to put a hot machine to sleep or power it off. This test shows that it really can on your device. For one stage, the
temperature of the daemon's own hibernate request is lowered from 60 °C to 42 °C, which load reaches; everything else stays as installed.
Stages 0 and 1 are asked of every device before the beta; stage 3 (power off) once per family of distribution, because what it shows
depends on the distribution (logind, polkit, the service's sandbox) more than on the device. Passed so far: stages 0, 1 and 3 on a
Surface Book 3 15" with Zorin OS 18 (based on Ubuntu 24.04), so the Ubuntu/Debian family needs no further stage 3. Hibernation has not worked in a test on any
device yet, so stage 1 may behave differently where it is set up.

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

Switch the machine on again (the module is gone and the daemon does not start by itself), then save the log, remove the installation and
post `heat-test.log` in your device issue:
```bash
journalctl -u surface-powerd -u surface-power-sleep --since today -o short-iso --no-hostname > heat-test.log
```
```bash
sudo sh scripts/install-control-test.sh --remove
```
