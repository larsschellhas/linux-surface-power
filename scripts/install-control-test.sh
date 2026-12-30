#!/bin/sh
# Installs the current checkout for the supervised control test (docs/control-test.md), as a complete installation:
#   - a root-owned copy in a venv under /opt/surface-power (the service never runs code from a user's home);
#   - surface-powerd.service as packaged (sandbox, watchdog, restart), started with --control;
#   - the sleep hook and surface-power-sleep.service;
#   - only where the device's blob has a dGPU limit (0B7B5350/201): the clock helper of the dGPU stand-in
#     (surface-gpu-clockd.socket and .service).
# surface-powerd.service is NOT enabled: the module surface_rapl_mmio is loaded by hand (unless the kernel ships it), and a daemon
# started at boot without it would control through the MSR copy. After a reboot the daemon does not run.
# Usage (as root):  sh scripts/install-control-test.sh            install or update, then (re)start
#                   sh scripts/install-control-test.sh --remove   stop and remove everything this script installed
# scripts/install-beta.sh uses it too (SURFACE_POWER_BETA=1; --check: only the checks that can refuse an installation).
set -eu
ROOT=${SURFACE_POWER_INSTALL_ROOT:-}        # tests only
PREFIX=$ROOT/opt/surface-power
UNITS=$ROOT/etc/systemd/system
UNIT=$UNITS/surface-powerd.service
SLEEP_UNIT=$UNITS/surface-power-sleep.service
HOOK=$ROOT/usr/lib/systemd/system-sleep/surface-power
GPU_UNIT=$UNITS/surface-gpu-clockd.service
GPU_SOCKET=$UNITS/surface-gpu-clockd.socket
# Written before anything else, so that a half-finished installation can be repeated or removed.
MARK=$ROOT/var/lib/surface-power/control-test.installed
LOADED=$ROOT/sys/module/surface_rapl_mmio
REPO=$(cd "$(dirname "$0")/.." && pwd)

die() { echo "$*" >&2; exit 1; }

# Another installation (dry-run, packaged, by hand) is never overwritten.
check_other() {
    if [ ! -e "$MARK" ]; then
        for f in "$PREFIX" "$UNIT" "$SLEEP_UNIT" "$HOOK" "$GPU_UNIT" "$GPU_SOCKET" "$UNITS/surface-powerd-dryrun.service" \
                 "$ROOT/usr/lib/systemd/system/surface-powerd.service"; do
            [ ! -e "$f" ] || die "found another installation ($f); remove it first"
        done
        ! systemctl is-active --quiet surface-powerd.service || die "surface-powerd is already running; stop it first"
    fi
    [ -w "$(dirname "$HOOK")" ] || die "cannot write $(dirname "$HOOK") (read-only /usr?); tell us in your issue"
}

[ -n "$ROOT" ] || [ "$(id -u)" = 0 ] || die "run as root"
[ ! -e "$ROOT/var/lib/surface-power/beta.installed" ] || [ "${SURFACE_POWER_BETA:-}" = 1 ] ||
    die "the beta is installed: update or remove it with sh scripts/install-beta.sh [--remove]"

if [ "${1:-}" = "--remove" ]; then
    [ -e "$MARK" ] || { echo "nothing to remove: this script has installed nothing"; exit 0; }
    systemctl stop surface-powerd.service 2>/dev/null || true
    systemctl disable --now surface-power-sleep.service 2>/dev/null || true
    # after the daemon: its reset needs the helper to take a clock cap back
    systemctl disable --now surface-gpu-clockd.socket 2>/dev/null || true
    systemctl stop surface-gpu-clockd.service 2>/dev/null || true
    rm -f "$UNIT" "$SLEEP_UNIT" "$HOOK" "$GPU_UNIT" "$GPU_SOCKET"
    systemctl daemon-reload
    rm -rf "$PREFIX"
    rm -f "$MARK"
    echo "removed (the time series in /var/lib/surface-power is kept)"
    exit 0
fi
if [ "${1:-}" = "--check" ]; then
    check_other
    exit 0
fi
[ -z "${1:-}" ] || die "unknown option: $1"

# Writable: our module with allow_write=Y, or the kernel's own, which has no such parameter and is always writable.
[ -d "$LOADED" ] && { [ ! -e "$LOADED/parameters/allow_write" ] || grep -qx Y "$LOADED/parameters/allow_write"; } ||
    die "load the module with allow_write=1 first (docs/control-test.md, step 2)"
check_other

mkdir -p "$(dirname "$MARK")" "$UNITS"
: > "$MARK"
systemctl stop surface-powerd.service 2>/dev/null || true      # an update: firmware values back before the code is replaced
systemctl stop surface-gpu-clockd.socket surface-gpu-clockd.service 2>/dev/null || true      # started again with the new code

# Fresh venv on every install, so that no stale files remain. System site packages give setuptools for an offline build.
rm -rf "$PREFIX"
python3 -m venv --system-site-packages "$PREFIX"
"$PREFIX/bin/pip" install --quiet --no-build-isolation --no-deps --no-cache-dir "$REPO"
# pip leaves a build directory in the checkout; remove it so the checkout stays clean.
rm -rf "$REPO/build" "$REPO"/src/*.egg-info

sed -e "s|^ExecStart=/usr/bin/surface-powerd\$|ExecStart=$PREFIX/bin/surface-powerd --control|" \
    -e "s|^ExecStopPost=/usr/bin/surface-power-reset\$|ExecStopPost=$PREFIX/bin/surface-power-reset|" \
    "$REPO/packaging/systemd/surface-powerd.service" > "$UNIT"
install -m 0644 "$REPO/packaging/systemd/surface-power-sleep.service" "$SLEEP_UNIT"
install -m 0755 "$REPO/packaging/system-sleep/surface-power" "$HOOK"
# The blob decides whether there is a dGPU limit (exit 1: none); where it cannot be read, the helper is installed.
gpu=0
"$PREFIX/bin/python3" -I -m surface_power.tools.dgpu_output || gpu=$?
if [ "$gpu" != 1 ]; then
    sed -e "s|^ExecStart=/usr/bin/surface-gpu-clockd\$|ExecStart=$PREFIX/bin/surface-gpu-clockd|" \
        "$REPO/packaging/systemd/surface-gpu-clockd.service" > "$GPU_UNIT"
    install -m 0644 "$REPO/packaging/systemd/surface-gpu-clockd.socket" "$GPU_SOCKET"
elif [ -e "$GPU_SOCKET" ]; then
    systemctl disable surface-gpu-clockd.socket 2>/dev/null || true
    rm -f "$GPU_UNIT" "$GPU_SOCKET"
fi
modprobe surface_aggregator_cdev                               # EC power data, fan and charging outputs
systemctl daemon-reload
systemctl enable surface-power-sleep.service                   # does nothing while the daemon does not run
[ "$gpu" = 1 ] || systemctl enable --now surface-gpu-clockd.socket
# The unit allows 3 starts in 10 minutes: earlier ones (installing again, a boot) must not leave the daemon stopped.
systemctl reset-failed surface-powerd.service 2>/dev/null || true
systemctl restart surface-powerd.service || true               # the status below shows why a start failed
sleep 5
systemctl --no-pager --lines=15 status surface-powerd.service || true
echo "installed from $(git -C "$REPO" describe --always --dirty 2>/dev/null || echo "$REPO")"
