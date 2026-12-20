#!/bin/sh
# Permanent installation for the beta (docs/beta.md, plan L9): the daemon controls from every boot.
#   - everything of the control test (scripts/install-control-test.sh);
#   - the module surface_rapl_mmio, built for the running kernel, signed where signatures are enforced, with allow_write=1;
#     not where the running kernel ships the module and has loaded it for this device: then that one is used;
#   - a drop-in for surface-powerd.service: it loads the module by name and starts the daemon only if the module is writable;
#   - surface-powerd.service enabled, thermald disabled until --remove.
# No DKMS: after an update to a kernel that does not ship the module, it is missing and the daemon does not start (firmware
# values) until this script is run again with the new kernel booted.
# Usage (as root):  sh scripts/install-beta.sh            install or update, for the running kernel
#                   sh scripts/install-beta.sh --remove   stop and remove everything this script installed
set -eu
ROOT=${SURFACE_POWER_INSTALL_ROOT:-}        # tests only
KVER=$(uname -r)
KDIR=$ROOT/lib/modules/$KVER/build
MODDIR=$ROOT/lib/modules/$KVER/updates
KO=surface_rapl_mmio.ko
OPTIONS=$ROOT/etc/modprobe.d/surface-power-beta.conf
DROPIN=$ROOT/etc/systemd/system/surface-powerd.service.d/50-beta.conf
STATE=$ROOT/var/lib/surface-power
MARK=$STATE/beta.installed
THERMALD=$STATE/beta.thermald-was-enabled
LOADED=$ROOT/sys/module/surface_rapl_mmio
REPO=$(cd "$(dirname "$0")/.." && pwd)
CONTROL=$REPO/scripts/install-control-test.sh

die() { echo "$*" >&2; exit 1; }
unload() { [ ! -d "$LOADED" ] || rmmod surface_rapl_mmio; }
# The kernel's own module has no parameter allow_write; it is always writable on the devices in its table.
in_tree() { [ -d "$LOADED" ] && [ ! -e "$LOADED/parameters/allow_write" ]; }
shipped() { [ -n "$(find "$ROOT/lib/modules/$KVER/kernel" -name "$KO*" 2>/dev/null)" ]; }

[ -n "$ROOT" ] || [ "$(id -u)" = 0 ] || die "run as root"

if [ "${1:-}" = "--remove" ]; then
    [ -e "$MARK" ] || { echo "nothing to remove: no beta installation"; exit 0; }
    systemctl disable --now surface-powerd.service 2>/dev/null || true      # the daemon restores the firmware values
    rm -f "$DROPIN"
    rmdir "$(dirname "$DROPIN")" 2>/dev/null || true
    SURFACE_POWER_BETA=1 sh "$CONTROL" --remove > /dev/null      # this script reports the removal
    in_tree || unload || echo "the module could not be unloaded; a reboot does it" >&2      # the kernel's own stays
    for f in "$ROOT"/lib/modules/*/updates/$KO; do
        [ -e "$f" ] || continue
        rm -f "$f"
        v=${f%/updates/$KO}
        depmod "${v##*/}" || true
    done
    rm -f "$OPTIONS"
    if [ -e "$THERMALD" ]; then
        systemctl enable --now thermald.service || echo "thermald could not be started again" >&2
        rm -f "$THERMALD"
    fi
    rm -f "$MARK"
    echo "removed (the time series in /var/lib/surface-power is kept)"
    exit 0
fi
[ -z "${1:-}" ] || die "unknown option: $1"

# Everything that can refuse comes before the first change.
if systemctl is-active --quiet tuned.service || systemctl is-enabled --quiet tuned.service; then
    die "tuned changes power settings and comes back by itself: sudo systemctl mask --now tuned tuned-ppd (docs/beta.md)"
fi
if [ ! -e "$MARK" ]; then
    other=$(grep -ls surface_rapl_mmio "$ROOT"/etc/modprobe.d/* "$ROOT"/etc/modules-load.d/* || true)
    [ -z "$other" ] || die "found another setup of the module ($other); remove it first"
fi
SURFACE_POWER_BETA=1 sh "$CONTROL" --check
# Loaded, not only shipped: the kernel's module refuses a device that is not in its table, and then ours is needed. Shipped, not
# only loaded: a module loaded by hand is gone after a reboot.
kernels=
! { in_tree && shipped; } || kernels=1

if [ -z "$kernels" ]; then
    [ -d "$KDIR" ] || die "no kernel headers for $KVER (docs/beta.md, requirements)"
    command -v make >/dev/null || die "make is not installed (docs/beta.md, requirements)"

    build=$(mktemp -d)
    trap 'rm -rf "$build"' EXIT
    cp "$REPO/kernel/surface-rapl-mmio/surface_rapl_mmio.c" "$REPO/kernel/surface-rapl-mmio/Kbuild" \
       "$REPO/kernel/surface-rapl-mmio/Makefile" "$build/"
    llvm=
    ! grep -q clang "$ROOT/proc/version" 2>/dev/null || llvm=LLVM=1
    if ! make -C "$KDIR" "M=$build" modules $llvm > "$build/make.log" 2>&1 || [ ! -e "$build/$KO" ]; then
        tail -n 20 "$build/make.log" >&2
        die "the module did not build; nothing was changed"
    fi
    PYTHONPATH="$REPO/src" python3 -B -m surface_power.tools.kit.signing "$KDIR" "$build/$KO" ||
        die "the module cannot be signed; nothing was changed"
fi

mkdir -p "$STATE" "$(dirname "$DROPIN")"
if [ ! -e "$MARK" ] && systemctl is-enabled --quiet thermald.service; then
    : > "$THERMALD"
fi
: > "$MARK"
systemctl stop surface-powerd.service 2>/dev/null || true
if [ -z "$kernels" ]; then
    mkdir -p "$MODDIR" "$(dirname "$OPTIONS")"
    unload || die "the loaded module could not be unloaded; reboot and run this again"
    install -m 0644 "$build/$KO" "$MODDIR/$KO"
    depmod "$KVER"
    echo "options surface_rapl_mmio allow_write=1" > "$OPTIONS"
    modprobe surface_rapl_mmio ||
        die "the module did not load (sudo journalctl -k -b | grep -iE 'rapl|rejected'); undo with --remove"
    in_tree || grep -qsx Y "$LOADED/parameters/allow_write" || die "the module is not writable; undo with --remove"
elif [ -e "$MODDIR/$KO" ]; then
    rm -f "$MODDIR/$KO"                # a copy of ours would take precedence over the kernel's module from the next boot on
    depmod "$KVER"
fi

cat > "$DROPIN" <<'UNIT'
# install-beta.sh (docs/beta.md): the daemon starts only with the writable module: ours with allow_write=Y, or the kernel's own,
# which has no such parameter. Without it, e.g. after a kernel update, the unit is skipped and the firmware values stay; the daemon
# would otherwise control through the MSR copy.
[Unit]
Wants=modprobe@surface_rapl_mmio.service modprobe@surface_aggregator_cdev.service
After=modprobe@surface_rapl_mmio.service modprobe@surface_aggregator_cdev.service

[Service]
ExecCondition=/bin/sh -c 'cd /sys/module/surface_rapl_mmio && { [ ! -e parameters/allow_write ] || grep -qx Y parameters/allow_write; }'
UNIT
systemctl disable --now thermald.service 2>/dev/null || true
SURFACE_POWER_BETA=1 sh "$CONTROL"
systemctl enable surface-powerd.service
[ -z "$kernels" ] || echo "kernel $KVER ships the module; it is used, none was built"
echo "beta installed for kernel $KVER: the daemon controls from every boot (docs/beta.md)"
