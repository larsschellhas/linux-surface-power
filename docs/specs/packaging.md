# Spec: packages, releases and the path into the linux-surface repository

Version 0.3, 18.12.2026, **draft** (all decisions of section 10 taken by the maintainer on 18.12.2026; P1 starts after plan L1). Implements G-5 and NFR-6 of
`../requirements/requirements.md`, keeps FR-D3 and FR-M4. Plan: L5, L7, L11 (`../plan.md`). Markers as in `README.md`; here [C] also
means read in the named source file or repository, with the date.

## 1. Purpose and target state

Today a tester installs from a checkout with `scripts/install-*.sh` (section 2). This spec describes how the daemon becomes a package that
a tester or user installs and updates with the distribution's package manager, in three stages, and what the end state looks like.

**End state** (after D13 and E4, and after the production port L2):
- Every kernel module the daemon needs is part of the kernel (linux-surface first, then mainline). The kernel builds, signs and loads it
  by itself when it finds the device; nothing of it comes from this repository. `kernel/` stays as the archive of the prototypes.
- This repository ships **one package, `surface-power`**: the daemon, its tools, the systemd units, the sleep hook and the profiles
  (section 4). The blob is not shipped: the daemon reads it from the device (`blob-format.md` 2).
- The package is in the linux-surface package repository next to `surface-control`, `surface-dtx-daemon` and `iptsd` (section 7.3), so a
  linux-surface user installs it with `apt install surface-power`, `dnf install surface-power` or `pacman -S surface-power`, without any
  further setup, Secure Boot on (principle "Secure Boot without extra setup", plan section 1).
- The production port (L2, Rust or C) changes only the build step of the recipes (section 6): package name, commands, units and paths stay,
  so users see no switch.
- The tester kit (`scripts/surface-power-check`) and the test scripts stay in the repository; they are development tools, not part of the
  package.

## 2. Current state (17.12.2026) [C, scripts in this repository]

| Installation | What it does | Where the code runs from |
|---|---|---|
| `scripts/install-dry-run.sh` | `surface-powerd-dryrun.service`, enabled | venv `/opt/surface-power`, `pip install` of the checkout |
| `scripts/install-control-test.sh` | `surface-powerd.service` with `--control` added (not enabled), sleep hook and `surface-power-sleep.service`, dGPU clock helper where the blob has `0B7B5350/201` | same venv; `ExecStart` rewritten by `sed` |
| `scripts/install-beta.sh` | the control test, plus the module built and signed for the running kernel, a drop-in that loads it by name with `allow_write=1` (a kernel that ships the module and has loaded it: that one, nothing built), unit enabled, thermald disabled | same venv, module under `/lib/modules/$KVER/updates` |

The units in `packaging/systemd/` already name `/usr/bin/...` paths; the scripts rewrite them to the venv. `pyproject.toml` has version
`0.1.0`; the repository has no tag (17.12.2026). After a kernel update the beta's module is missing until the installer runs again
(`../beta.md`).

## 3. Versions and releases (plan L7)

- **One version source:** `pyproject.toml`. Releases are git tags `vX.Y.Z`; pre-releases `vX.Y.ZbN` (beta) and `vX.Y.ZrcN`. Before 1.0 a
  minor version may change behaviour; 1.0 is the first release that meets the global release gates (plan 1.1).
- **Notation per format** of a pre-release, so that it sorts before the release:

  | Format | `0.3.0b1` becomes | Why |
  |---|---|---|
  | Python (PEP 440) | `0.3.0b1` | PEP 440 pre-release |
  | Debian | `0.3.0~b1-1` | `~` sorts before everything [H, to be checked by a test with `dpkg --compare-versions`] |
  | RPM | `0.3.0~b1-1` | same rule in rpm [H, test with `rpmdev-vercmp`] |
  | Arch | `0.3.0b1-1` | `vercmp` sorts `1.0b` before `1.0` [H, test with `vercmp`] |

  A unit test fixes the mapping; the CI refuses a tag whose mapping does not sort as expected.
- **`CHANGELOG.md`** in the repository, one entry per release, written for users: what changed in behaviour, which devices are tested
  (`tested = true`, FR-D3), which known problems remain. The Debian and RPM changelogs are generated from it.
- **Supported-device list (FR-D3):** each release names its tested profiles; the README device table stays the detailed view.

## 4. Package contents and file layout

| Content | Installed to | Source in this repository |
|---|---|---|
| Python package `surface_power` with the profiles | the distribution's Python site directory (`/usr/lib/python3*/site-packages` or `dist-packages`; O-6, decided 18.12.2026) | `src/surface_power/`, `package-data` |
| `surface-powerd`, `surface-power-reset`, `-report`, `-replay`, `-blob`, `-notify`, `surface-gpu-clockd` | `/usr/bin/` (generated from `[project.scripts]`) | `pyproject.toml` |
| `surface-powerd.service`, `surface-powerd-dryrun.service`, `surface-power-sleep.service`, `surface-gpu-clockd.socket`, `.service` | `/usr/lib/systemd/system/` | `packaging/systemd/` |
| `surface-power-notify.service` (graphical session) | `/usr/lib/systemd/user/` | `packaging/systemd/` (`WantedBy=graphical-session.target`, a user target; no installer of section 2 installs it today [C, scripts, 17.12.2026]) |
| sleep hook | `/usr/lib/systemd/system-sleep/surface-power` | `packaging/system-sleep/` |
| licences | `/usr/share/licenses/surface-power/` (Fedora, Arch), `/usr/share/doc/surface-power/copyright` (Debian) | `LICENSE`, `LICENSE-APACHE` |
| runtime and state | `/run/surface-power`, `/var/lib/surface-power` | made by systemd (`RuntimeDirectory=`, `StateDirectory=`), not shipped |

Rules:
- Nothing under `/etc` and nothing under `/opt` or `/usr/local`: `/etc` belongs to the administrator (drop-ins such as
  `/etc/systemd/system/surface-powerd.service.d/`), `/opt` and `/usr/local` to local installations.
- The package is architecture-independent (`all`, `noarch`, `any`) as long as the daemon is Python without compiled parts; one package
  serves x64 and arm64. Runtime dependency: `python3 >= 3.11` (`requires-python`), `systemd`. Nothing else (`dependencies = []`).
  The production port (L2) makes the package architecture-specific.
- The installers of section 2 and the tester kit must recognise a package installation (they refuse or pause other installations today)
  and use it instead of a venv; `install-beta.sh` then adds only the module and its drop-in (section 8).

## 5. Activation and safety

A package makes installing one command, also for devices that are not opened. The package must therefore never be the step that starts
control on a device; that stays with the profile (`tested = true`, FR-D3) or with the person who opens a device (beta, L9).

- **Nothing enabled by the package in P1** [D, proposed]: the maintainer scripts run `systemctl daemon-reload` and enable no unit.
  The user enables the dry-run unit or, where the device's issue says so, the control unit. The defaults of the families differ (Debian's
  helper enables and starts a unit unless told not to; Fedora follows the presets) [H, check in the first build], so each recipe states
  it explicitly.
- **Finding and decision on thermald (O-3)** [C, `packaging/systemd/surface-powerd.service`,
  `src/surface_power/daemon.py` mode choice]: `surface-powerd.service` has `Conflicts=thermald.service`; on a profile without
  `tested = true` and without `--control` the daemon falls back to dry-run. Enabling that unit on an untested device therefore stops thermald
  and writes nothing. **Direction (maintainer, 18.12.2026): thermald is stopped only where the daemon really controls.** `Conflicts=` is
  fixed per unit and cannot follow the mode the daemon picks at start; an `ExecCondition=` does not help either, because the stop of thermald
  is queued with the start job, before the condition runs [H, systemd job semantics, to confirm with `systemd-analyze` in the first build].
  Proposed mechanism: no `Conflicts=thermald.service` in the unit; when the daemon enters control, it stops thermald through systemd, and at its
  stop it starts thermald again if it stopped it (the same restore rule as for the firmware values); in dry-run thermald is left alone.
  Alternative: a systemd generator that reads the DMI values and the profile at boot and pulls in either the control or the dry-run unit.
  **Decided 18.12.2026 (O-3): the first**, the daemon handles thermald itself; the generator is not taken. Untried [H]: built with L11 (daemon
  code, both units), tested on the SB3 before the first release.
- **Upgrade:** the package manager restarts the running unit. The stop restores the firmware values (`supervisor.md`, `ExecStopPost=`
  `surface-power-reset`), the start takes a new snapshot; the firmware values apply for the few seconds in between [D].
- **Removal** stops the unit first (restore as above), then deletes the files. `/var/lib/surface-power` (time series) stays unless the
  user purges the package.
- **thermald, tuned, power-profiles-daemon:** the package does not disable or mask other services; thermald is handled as above (today
  the unit's `Conflicts=`, after the change of O-3 the daemon in control only), tuned stays a documented step (L4).
- **`surface-rapl.service`** of `surface-control` (L8): in the linux-surface repository both packages are installed together; they need an
  agreed rule (for example, `surface-control` leaves its unit off where `surface-power` controls). Until then the daemon's handling of L8
  applies.

## 6. Building

The same three steps for every format, run by the format's tool in a clean container of the target distribution:
1. **build:** `python -m build --wheel --no-isolation` (Python); `cargo build --release --locked` (Rust) or `meson`/`ninja` (C) after L2.
2. **install** into an empty staging directory (`DESTDIR`, `%{buildroot}`, `$pkgdir`): the wheel with the distribution's Python helper
   (Debian `pybuild`, Fedora `%pyproject_wheel` and `%pyproject_install`, Arch `python -m installer`), then the units, the hook and the
   licences with `install -D`.
3. **package:** the format's tool packs the staging directory with the metadata (name, version, dependencies, maintainer scripts).

Recipes, as `surface-control` keeps them under `pkg/` [C, local clone, 17.12.2026]:
- `packaging/debian/` (`control`, `rules`, `changelog`, `copyright`); a script copies it to `debian/` of a source copy before
  `dpkg-buildpackage`, so the repository root stays free of it.
- `packaging/fedora/surface-power.spec`.
- `packaging/arch/PKGBUILD`.
- `.github/workflows/release.yml`: on a tag, build each format, run the package checks (`lintian`, `rpmlint`, `namcap`) and the install
  test of section 9, and attach the packages and their SHA-256 sums to a GitHub release.

## 7. Stages

### 7.1 P1: release packages (L7, L11)
After the Python reference is complete (plan L1; O-7, decided 18.12.2026).
Versioned packages from CI on every tag, attached to a GitHub release. A tester installs a downloaded file:
`sudo apt install ./surface-power_0.2.0-1_all.deb`, `sudo dnf install ./surface-power-0.2.0-1.noarch.rpm`,
`sudo pacman -U surface-power-0.2.0-1-any.pkg.tar.zst`; on an image-based Fedora (Bazzite) `rpm-ostree install` of the file and a reboot
[H, not tried on such an image]. No update channel: a new version is a new download. Replaces the venv of section 2; the module and the
beta drop-in stay with `install-beta.sh` (section 8).

### 7.2 P2: own update channels: dropped
**Not done (maintainer, 18.12.2026, O-2).** Own repositories with a beta and a stable channel (considered: COPR for Fedora and Bazzite,
the AUR for Arch, an own signed apt repository for Debian and Ubuntu) are skipped. The permanent installation and its updates should come
from one permanent place, the linux-surface repository (P3); an own channel would have to be kept up and given up again later, and every
tester would have to change their package sources twice. Until P3 there are only the GitHub releases of P1; a beta version (`vX.Y.ZbN`) is
published there as a pre-release. Device entry stays with the profile and L9 either way. To be reopened only if P3 is not possible.

### 7.3 P3: the linux-surface repository (L5, L6)
How it works today [C, `linux-surface/surface-control` `.github/workflows/ci.yml` and `pkg/`, `linux-surface/repo`
`.github/workflows/update.yml` and its folders, read 17.12.2026]: the tool's CI builds the Debian package and one RPM per Fedora version
on a tag, signs them with the linux-surface key (secret `LINUX_SURFACE_GPG_KEY`, key id `56C464BAAC421453`) and publishes a release; the
repository `linux-surface/repo` keeps `debian/`, `fedora/f36` … `f45` and `arch/` folders (`surface-control_0.5.1-1_amd64.deb`,
`surface-dtx-daemon`, `iptsd` among them) and moves a staging branch into the served repository by a daily workflow. `surface-control` is
in the Arch folder only through the AUR (its README).

So P3 needs the linux-surface maintainers: either the project builds with their key (in their organisation or with their CI secret), or
they build from the tags of this repository. Conditions before asking: D13 merged and released (no module from this repository any
more), L8 agreed, the thermald change of O-3 built, at least one release through P1. Where P3 is built is open (O-5, maintainer 18.12.2026: settled later, likely in the linux-surface
organisation, possibly in this repository). The recipes and the release workflow are written in this repository from P1 on, so that they can
move or stay.

## 8. The kernel module until D13

The package contains no module. Until `surface_rapl_mmio` is in the linux-surface kernel:
- **As today** [D, decided by the maintainer 18.12.2026, O-1]: `install-beta.sh` builds, signs and installs the module and adds the drop-in, on top of the package.
  After an update to a kernel without the module the daemon is skipped until the script runs again (`../beta.md`). With a kernel that ships the module, the
  script and the drop-in use that one (plan D16).
- **Alternative, not taken (O-1):** a separate package `surface-rapl-mmio-dkms`. It would rebuild the module after every kernel
  update. Against it: it is the DKMS module the plan's principle rules out; under enforced signatures DKMS signs with its own key, and current
  DKMS makes that key without the restriction to kernel modules, so enrolling it would let it sign boot programs [C,
  `../knowledge/module-signing.md`, `tester-kit.md` 8]. It would need the kit's signing rule (a limited key) in the package's scripts, and
  `CLAUDE.md` allows loading by name only for the beta (exception of 04.12.2026).

## 9. Tests and acceptance

| Stage | Check |
|---|---|
| P1, CI | each format builds; `lintian`, `rpmlint`, `namcap` without errors; the package installs in a container of Debian stable, Ubuntu LTS, Fedora current and Arch; `surface-powerd --help` runs; `systemd-analyze verify` passes for the units; removal leaves nothing but `/var/lib/surface-power`; the version mapping test of section 3 |
| P1, SB3 15" | install the package in place of the venv; dry-run; then `install-beta.sh` on top: control on the `mmio` path, one suspend, reboot, upgrade to a second version (restore and restart seen in the journal), removal (firmware values back) |
| P1, testers | one tester per family installs the package (🙋 when P1 exists): Fedora or Bazzite, Arch |
| P3 | as agreed with the linux-surface maintainers |

## 10. Decisions (maintainer)

| # | Question | State |
|---|---|---|
| O-1 | Module during the beta: script as today, or a DKMS package (section 8) | **decided 18.12.2026: script as today** |
| O-2 | Own update channels (P2) before P3 | **decided 18.12.2026: none; GitHub releases (P1) until P3** (section 7.2) |
| O-3 | How thermald and the mode are handled once a unit is enabled by default (section 5) | **decided 18.12.2026:** thermald is stopped only where the daemon controls; the daemon stops it when it enters control and starts it again at its stop if it stopped it; no `Conflicts=thermald.service` in the unit. Built with L11 |
| O-4 | Package name: `surface-power` or `linux-surface-power` | **decided 18.12.2026: `surface-power`**, like `surface-control` |
| O-5 | Where the package is built in P3: this repository with the linux-surface key, or their organisation | **decided 18.12.2026: later**, with the linux-surface maintainers; the workflow is written here from P1 on and may stay here |
| O-6 | Python modules in the system site directory or in a private directory (`/usr/lib/surface-power`) | **decided 18.12.2026: system site directory** with the distributions' helpers; on Fedora and Arch the package is rebuilt when the distribution moves to a new Python minor version. For it: the standard of every family and of their packaging rules, no own start code, what a reviewer at linux-surface expects. Against it: on Fedora and Arch the path carries the Python minor version (`python3.13/site-packages`), so a Python update of the distribution needs a rebuild of the package, otherwise the daemon does not start [C, distribution layout; Debian uses the versionless `dist-packages`]. The private directory avoids that for pure Python, at the price of own start scripts and a layout the packaging rules discourage |
| O-7 | Order in the plan: P1 now, alongside the beta, or after L1 | **decided 18.12.2026: after L1** (plan section 6, item 11); the beta keeps the installers of section 2 until then |

## 11. To check before P1 [H]

- `surface-power-notify.service`: never installed by a script so far; that it works as a user unit from `/usr/lib/systemd/user/` is untried.
- Each family's default for enabling a unit from a package, and the recipe flags that turn it off.
- `rpm-ostree install` of a local RPM on Bazzite, with the sleep hook under `/usr/lib/systemd/system-sleep`.
- Python versions of the target releases against `requires-python >= 3.11` (older LTS releases are out).
- That the dGPU clock helper is harmless where the blob has no `0B7B5350/201` (today it is installed only there).
