# Surface Book 3 15": sleep, hibernation and power commands from a service

01.12.2026, from the device test of the thermal actions (plan B23; `scripts/thermal-action-test.py`, `specs/outputs.md` 7). Reference
device with its installation of that day (Ubuntu-based, systemd 255, GNOME, root file system on LUKS, an 8 GB swap file). Nothing
here is transferred to other devices or installations without their own evidence.

## A suspend can start 30 s after it was asked for
- logind lets programs delay a sleep for up to `InhibitDelayMaxSec`, here 30 s [M]. In 5 of 8 suspends of that day the full 30 s
  passed (the journal names GNOME's delay lock): the kernel entered the suspend 31 – 33 s after "The system will suspend now!" and
  the daemon heard of the sleep, through its sleep hook, after 30.1 – 30.2 s. In the others it took 2 – 5 s [M].
- `systemctl suspend` returns long before that. Until the sleep starts, the system and every service go on running.

## Hibernation is not set up, but the daemon would be allowed to ask for it
- No `resume=` on the kernel command line, no `RESUME` setting for the initramfs, `/sys/power/resume` 0:0 after boot [M]. The resume
  hook of initramfs-tools detects only swap partitions below `/dev`, not a swap file [C, `/usr/share/initramfs-tools/hooks/resume`].
- Ubuntu's polkit rule denies hibernate to users [C, `/usr/share/polkit-1/rules.d/com.ubuntu.desktop.rules`]. logind's
  `CanHibernate` answered a user "no" or "na"; asked as root from the daemon's sandbox it answered "yes" [M]. Neither answer says
  that the machine can come back.
- `systemctl hibernate` writes the resume device into `/sys/power/resume` itself before the attempt (0:0 before, 252:0 with an
  offset after; the kernel logs "PM: Image not found (code -16)" right before "hibernation entry") [M]. The file therefore says what
  the boot set up only until the first attempt.

## A hibernation that fails looks like a sleep to a program
- With the 8 GB swap file the kernel stopped while writing an image of about 11.5 GB: "PM: Image saving failed: -28", about 30 s
  after the request. The machine stayed on, `systemd-hibernate.service` failed [M].
- `CLOCK_BOOTTIME` ran ahead of `CLOCK_MONOTONIC` all the same: the daemon's test for "the machine has slept" answered yes [M, seen
  as the daemon's sleep handling; the size of the jump was not measured].
- A daemon restarted afterwards got NVML error 999 for the dGPU; after a reboot the dGPU worked again [M].

## Power commands as a logged-in user, and in tests
- A user with an active desktop session may suspend without a password. Unit tests that reached the real `systemctl` put the machine
  to sleep, several times, with all tests passing [M]. The daemon now starts commands only on the real root (`outputs.md` 7, TA-18).
- To check that a test run reaches no power command: block `systemctl` in `PATH` and point `DBUS_SYSTEM_BUS_ADDRESS` to a path that
  does not exist, and intercept the process starts inside the tests.
- After the forced power-off of the device test the TPM disk unlock asked for the passphrase at the next start [M, maintainer].
