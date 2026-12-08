# Independent review of the documentation cleanup

Repeat the checks below against the actual files before comparing your findings with the first review at the end. Judge whether a maintainer
can find the current behaviour and still recover the original evidence, including negative results and unresolved hypotheses.

## 1. Establish the review scope

The cleanup worktree is detached at `12fbe43` (plan 1.105). The candidate plan is 1.109. The cleanup is uncommitted. Include both tracked edits
and untracked documents in the review. The original checkout holds the ignored evidence and may also receive independent edits.

```bash
export REVIEW_ROOT=/home/lars/.codex/worktrees/documentation-cleanup/linux-surface-power
export ORIGINAL_ROOT=/home/lars/Repositories/linux-surface-power
export REVIEW_BASE=12fbe43
export REVIEW_TMP=$(mktemp -d)
export CORPUS="$ORIGINAL_ROOT/docs/research/raw/tools/fw"
cd "$REVIEW_ROOT"
git status --short --branch
git diff "$REVIEW_BASE" --stat
git ls-files --others --exclude-standard
git -C "$ORIGINAL_ROOT" status --short --branch
git -C "$ORIGINAL_ROOT" diff -- docs/plan.md docs/knowledge/README.md
```

Check any changes that arrived in the original checkout after this snapshot. At review time its D11/E1 additions and new SSAM note were
copied into the cleanup worktree. The two indexes have different layouts, so compare the subject and destination of the added link. Preserve
any further parallel work when integrating. The checks use temporary output, local evidence and simulated systems. Leave live services,
modules, the original checkout and Git publication state alone.

## 2. Compare the active documentation and the archive

Read the diff against the base, including deleted material. Use the table to find the corresponding sources. A historical claim can remain in
an archive with its date. An active claim should agree with the code and the strongest available evidence.

| Original or changed area | Where to check | What to verify |
|---|---|---|
| Root and docs README, plan | [project entry](../../README.md), [documentation map](../README.md), [current plan](../plan.md), [old README status](readme-status-2026-12-07.md), [old plan](plan-through-1.105.md) | Historical device notes remain available, every work-package ID survives, open gates and contributor requests reflect the recorded evidence. |
| Research | [Research index](../research/README.md), [early interface survey](linux-interfaces-2026-11-14.md), [prototype](initial-prototype.md) | All 17 numbered paths can be found. Research 05 and 06 still lead to the historical content. Related projects and upstream discussions stay visible. |
| Knowledge and generated references | [Knowledge index](../knowledge/README.md), [channel guide](../knowledge/smf-channels.md), [device index](../devices/README.md), [blob index](../devices/blobs/README.md), [channel index](../devices/channels.md) | Trace PL1 and one base or dGPU sensor from channel to blob to device to the current adapter and evidence. Check that the generated tables distinguish static mappings from measured hardware. |
| Engine, channels and supervisor | [spec index](../specs/README.md), [daemon](../../src/surface_power/daemon.py), [engine](../../src/surface_power/engine/engine.py), [scheduler](../../src/surface_power/engine/scheduler.py), [input adapters](../../src/surface_power/adapters/inputs.py), [output adapters](../../src/surface_power/adapters/outputs.py) | Verify graph eligibility, scheduling and reset, held/absent/unavailable inputs, startup checks, lowering during emergency, and PL3/PL4 guards. Cross-check [sleep history](supervisor-sleep-history.md), [dGPU evidence](dgpu-standin-validation.md), [MMIO history](msr-fallback-and-mmio-evidence.md) and [deviation records](deviations-through-0.11.md) for removed details. |
| Kit, supervised run and beta | [tester kit](../specs/tester-kit.md), [control guide](../control-test.md), [beta guide](../beta.md), [tools](../specs/tools.md), [kit history](tester-kit-build-and-validation.md) | Compare prerequisites, consent, S5 variants, signing, report contents, removal and update behaviour against the scripts. A successful load-tool result covers only the load portion of beta entry. |

Spot-check these claims against the actual source named in the document:

- Pro 8 and Pro 10 previously passed PL1-only S5. The extended S5 was observed on the SB3 15″; D13 tracks the outstanding tester runs.
- The SB3 sensor 605 recovered after seven seconds. The full 60-second timeout remains fake-sysfs evidence.
- The sole tested profile is the SB3 15″ SKU. The shared SB3 profile is untested. The device table does not grant beta entry.
- D12 is closed, D13 and E1 are active, and beta is open to no device at this snapshot. Compare the D11/E1 changes with the [SSAM note](../knowledge/ssam-ec-requests.md). Its measurements are for the SB3 15″.
- The production language choice remains open. Approved decisions and open hypotheses can be distinguished from observed behaviour.

## 3. Check preservation, navigation and repository boundaries

Run from the cleanup worktree. Local links are checked against the candidate tree, including untracked files. The check covers ordinary inline
Markdown links and headings. Read important paths by hand as well, including archive redirects and links embedded in prose or code.

```bash
git diff --check
python3 -I scripts/check-repo.py
python3 - <<'PY'
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
from urllib.parse import unquote

base = os.environ["REVIEW_BASE"]
def old(path):
    return subprocess.check_output(["git", "show", f"{base}:{path}"], text=True)

def headings(path):
    text = path.read_text()
    anchors = set(re.findall(r'<(?:a|span)\s+(?:id|name)="([^"]+)"', text))
    seen = Counter()
    for title in re.findall(r"^#{1,6}\s+(.+)$", text, re.M):
        root = re.sub(r"[^\w -]", "", title.strip().lower()).replace(" ", "-")
        anchors.add(f"{root}-{seen[root]}" if seen[root] else root)
        seen[root] += 1
    return anchors

all_paths = subprocess.check_output(
    ["git", "ls-files", "-co", "--exclude-standard"], text=True
).splitlines()
errors = []
files = [Path(p) for p in all_paths if p.endswith(".md")]
for path in files:
    for dest in re.findall(r"\]\(([^\s()]+)\)", path.read_text()):
        if re.match(r"^\w+:|^//", dest):
            continue
        rel, _, anchor = unquote(dest).partition("#")
        target = path.parent / rel if rel else path
        if not target.exists() or (anchor and target.suffix == ".md" and anchor not in headings(target)):
            errors.append((path, dest))
assert not errors, errors
assert not any(p.startswith("docs/research/raw/") for p in all_paths)
assert not any(Path(p).name.startswith(("surface-power-check-", "control-load-")) for p in all_paths)
assert subprocess.check_output([
    "git", "diff", "--name-only", base, "--", "tests", "kernel", "packaging", "src/surface_power"
], text=True) == ""
assert sum(p.startswith("tests/test_") and p.endswith(".py") for p in all_paths) == 43

archived = Path("docs/archive/plan-through-1.105.md").read_text()
assert old("docs/plan.md").split("\n", 1)[1] == archived.split("\n", 3)[3]
ids = lambda s: re.findall(r"^\| ([A-Z][0-9]+) \|", s, re.M)
assert ids(old("docs/plan.md")) == ids(Path("docs/plan.md").read_text())
research = Path("docs/research/README.md").read_text()
assert all(len(re.findall(rf"\]\({n:02d}-", research)) == 1 for n in range(1, 18))
deviations = Path("docs/archive/deviations-through-0.11.md").read_text()
for key in ("DV-8", "DV-12", "DS-6"):
    assert re.search(rf"^\| {key} \|.*$", old("docs/specs/deviations.md"), re.M).group() in deviations
for path in ("README.md", "docs/control-test.md", "docs/beta.md"):
    for block in re.findall(r"^\x60{3}bash\n(.*?)^\x60{3}$", Path(path).read_text(), re.M | re.S):
        subprocess.run(["bash", "-n"], input=block, text=True, check=True)
archive_sections = [
    ("README.md", "readme-status-2026-12-07.md", "## Status", "## Try it on your Surface"),
    ("docs/research/05-linux-interfaces.md", "linux-interfaces-2026-11-14.md", "# Linux interfaces", None),
    ("docs/research/06-prototype-and-related-work.md", "initial-prototype.md", "## Existing prototype", "## Related projects"),
    ("docs/specs/dgpu-standin-service.md", "dgpu-standin-validation.md", "## 9. Measurements", None),
    ("docs/specs/supervisor.md", "supervisor-sleep-history.md", "## 7. Suspend and resume", "## 9. Main loop"),
    ("docs/specs/tester-kit.md", "tester-kit-build-and-validation.md", "## 10. Decisions of the maintainer", None),
    ("docs/specs/outputs.md", "msr-fallback-and-mmio-evidence.md", "### 3.3 PL1/PL2:", "### 3.2 PL1 time window"),
]
def normalize_links(text):
    return re.sub(r"\]\((?:\.\./|docs/)+", "](", text).strip()

for source, archive_file, first, last in archive_sections:
    original_text = old(source)
    begin = original_text.index(first)
    end = original_text.index(last, begin) if last else len(original_text)
    snapshot = (Path("docs/archive") / archive_file).read_text()
    assert normalize_links(original_text[begin:end]) in normalize_links(snapshot), archive_file

original = Path(os.environ["ORIGINAL_ROOT"])
raw = original / "docs/research/raw/arbeitsordner"
kit = sorted((raw / "kit-sb3-test").glob("surface-power-check-*.md"))
assert len(kit) == 13 and all(p.stat().st_size for p in kit)
assert len({hashlib.sha256(p.read_bytes()).digest() for p in kit}) == 13
load_file = raw / "langzeit/2026-12-07-material/control-load-20261206-190628.json"
load = json.loads(load_file.read_text())
assert load["counts_for_beta"] is True and load["loaded_s"] >= 600
assert load_file.name in (raw / "langzeit/2026-12-07.md").read_text()
for report in [*kit, load_file]:
    subprocess.run(["git", "-C", str(original), "check-ignore", "-q", str(report)], check=True)
for checkout in (Path.cwd(), original):
    assert not list(checkout.glob("surface-power-check-*.md"))
    assert not list(checkout.glob("control-load-*.json"))
assert (raw / "e1-fan-test").is_dir() and (raw / "ssam-dptf-lesen.log").is_file()
print(f"Verified the archive, work IDs, local evidence, shell syntax and links in {len(files)} Markdown files.")
PY
```

In the original checkout, confirm these local-only artefacts without displaying raw contents:

- `docs/research/raw/arbeitsordner/kit-sb3-test/` has 13 nonempty `surface-power-check-*.md` reports with distinct SHA-256 digests.
- `docs/research/raw/arbeitsordner/langzeit/2026-12-07-material/control-load-20261206-190628.json` is linked from `langzeit/2026-12-07.md`. The report records at least 600 seconds under load and `counts_for_beta` is true.
- `git check-ignore` in the original checkout confirms that both destinations are ignored. Neither checkout has those report types at its root.
- The SSAM note names the local evidence `ssam-dptf-lesen.log` and `e1-fan-test/`. Verify those paths in the original raw folder. Keep the 5 removed root duplicates in the historical record as reported by the move step. A check today can verify the retained copies and their current digests.

## 4. Replay the generator

Run the block in Bash with `set -e`, or check each command before continuing. Use the original corpus as input and a fresh destination for each full run. Test a partial corpus plus a profile edit in a scratch copy.

```bash
mkdir -p "$REVIEW_TMP/full-a" "$REVIEW_TMP/full-b" "$REVIEW_TMP/partial"
for pass in full-a full-b; do
    cp README.md "$REVIEW_TMP/$pass/README.md"
    python3 -I scripts/device-docs.py "$CORPUS" \
        --out "$REVIEW_TMP/$pass/docs/devices" --readme "$REVIEW_TMP/$pass/README.md"
done
diff -qr "$REVIEW_TMP/full-a" "$REVIEW_TMP/full-b"
cmp README.md "$REVIEW_TMP/full-a/README.md"
diff -qr docs/devices "$REVIEW_TMP/full-a/docs/devices"

ln -s "$CORPUS/pro8" "$REVIEW_TMP/partial/pro8"
python3 -I scripts/device-docs.py "$REVIEW_TMP/partial" --out "$REVIEW_TMP/pro8"
test -f "$REVIEW_TMP/pro8/surface-pro-8.md"
test "$(find "$REVIEW_TMP/pro8/blobs" -name '*.md' | wc -l)" -eq 3
if python3 -I scripts/device-docs.py "$REVIEW_TMP/partial" \
    --out "$REVIEW_TMP/refused" --readme "$REVIEW_TMP/full-a/README.md" 2>"$REVIEW_TMP/refused.log"; then
    exit 1
fi
rg -q 'incomplete corpus' "$REVIEW_TMP/refused.log"
test ! -e "$REVIEW_TMP/refused"
cmp README.md "$REVIEW_TMP/full-a/README.md"

mkdir -p "$REVIEW_TMP/profile-proof/scripts"
cp scripts/device-docs.py "$REVIEW_TMP/profile-proof/scripts/"
cp -R src "$REVIEW_TMP/profile-proof/"
sed -i 's/^variant = "classic"/variant = "direct"/' \
    "$REVIEW_TMP/profile-proof/src/surface_power/profiles/surface-pro-8.toml"
python3 -I "$REVIEW_TMP/profile-proof/scripts/device-docs.py" "$REVIEW_TMP/partial" \
    --out "$REVIEW_TMP/pro8-profile"
rg -q '\| `direct` \| present \|' "$REVIEW_TMP/pro8-profile/README.md"
rg -q '\*\*Controller variant:\*\* `direct`' "$REVIEW_TMP/pro8-profile/surface-pro-8.md"
for page in "$REVIEW_TMP"/pro8-profile/blobs/[a-f0-9]*.md; do
    rg -q '\| `direct` \| yes \|' "$page"
done
```

Expect 27 device pages and 41 blob pages plus the indexes. Check that the README table matches the device index, allowing for the
relative link prefix. For each device row, verify a link to each listed blob and the reciprocal device link in that blob.
The README guard checks coverage of the expected device rows. The comparison against the fresh destination is what detects changed per-device
blob counts or obsolete files left in an existing output directory.

## 5. Run the tests

Run the same unit suite as CI. Some dGPU tests need permission to bind a local Unix socket. Use a runner with that permission and no hardware
setup. The nine corpus tests are skipped in the clean worktree and run separately against the original corpus with the candidate code.

```bash
cd "$REVIEW_ROOT"
env PYTHONPATH=src:tests python3 -W ignore::ResourceWarning -m unittest discover -s tests
env PYTHONPATH="$REVIEW_ROOT/src:$ORIGINAL_ROOT/tests" python3 -m unittest -v test_local_sb3
```

Check the totals and all skip reasons. A sandbox socket failure needs a rerun with local socket access. A missing original corpus means the
corpus checks are unverified. Report new hardware claims separately from the results of these tests.

## 6. Deliver an independent verdict

For each check, record pass, failure or unverified, plus an output summary or exact source path. List findings in severity order and explain
what could be lost or become misleading. Distinguish an error introduced by the cleanup from inherited documentation drift. Record any
concurrent changes in the original checkout, especially plan and knowledge changes, before stating whether the candidate is ready to integrate.

### First review result

- The plan, archive, Research and Knowledge structure and public testing flow were checked against the base, current source and local evidence.
- The generator now reads the controller variant and test status from the same parsed profile the daemon uses. Scratch tests confirmed that
  changing the Pro 8 variant changes its table row, device page and both blob pages.
- Full worktree suite: 822 tests collected, 813 passed, nine corpus tests skipped. All nine passed against the original corpus. The repository
  check, Markdown links and shell syntax checks, repeated full generation and the partial-corpus checks also passed.
- The 13 retained kit reports have distinct digests. The 601-second load report and the SSAM evidence paths exist in the original checkout.
- The historical comparison cannot recover the old root copies from Git because they were ignored. The move step documented that five
  duplicate copies matched already archived files byte for byte.
- This is a repository and documentation review. Hardware and upstream project state are based on recorded evidence. No live hardware, active
  power-control installation or external issue was exercised. The worktree remains uncommitted.

### Independent review follow-up, 8 December 2026

The second reviewer reproduced the preservation, generation and test results for plan 1.109. Five previously removed root copies remain
a historical limit of the replay. The reviewer held integration pending four documentation fixes. The follow-up updated:

- The [stop and restore guidance](../control-test.md#verify-restoration) used by the control and beta guides. It accounts for failure
  messages, the reset helper's result and the case where restoration remains unverified.
- The [overview diagrams](../README.md#what-the-daemon-does-every-cycle), which now show the separate emergency paths.
- The [resume spec](../specs/supervisor.md#7-suspend-and-resume-fr-e5-nfr-5), which now describes a repeat reset for a later signal.
- The [module](../specs/kernel-mmio-rapl.md#7-coexistence) and [daemon](../specs/kernel-mmio-daemon.md#3-the-msr-copy-on-the-mmio-path-d)
  MMIO specs, which now point to the relocated evidence.

These are documentation corrections. The daemon's stop log and resume behaviour remain as observed in the review.
