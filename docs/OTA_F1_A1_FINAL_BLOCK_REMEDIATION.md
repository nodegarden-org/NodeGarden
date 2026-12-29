# OTA F1-A1 — Final independent BLOCK remediation (C1, C2, P1, P2, L1, L2)

**Status:** corrected in the worktree on 2026-11-01. Uncommitted, and **not
independently reviewed**. HEAD is `e566e251f1dc8545ea6e3ba8fd592b3db743647b`
on `feature/alpha-ota`. Production OTA stays disabled.

**Attribution.** This record was written by the author of the F1-A1
implementation, Claude Code. It answers the final independent acceptance
review (Codex, 2026-10-31), which returned **BLOCK**:
`~/review-reports/f1a1-final-20261031/REVIEW.md`, sha256
`ae0b52a45697b54bfb4f855e12c99c55c2c4e3aa769ac364a0ca861a86881d4e`. That
report and its evidence directory are unchanged and still verify against
their `SHA256SUMS`. Nothing here is an independent acceptance.

The review found the original D1–D6 independently **FIXED**. That accepted
implementation is preserved. `ota_slot_gate.py`, `otadata.py`,
`build_meta.py`, `export_release.py`, `build_identity.cpp`, `main.cpp`,
`config.h`, `boot_validation.cpp` and `ci.yml` are byte-identical to the
reviewed versions (their hashes match the sealed
`self-review-followup/environment.txt`). The remediation is narrow: the
cross-check runner and helper (C1, C2), the bench procedure §7.6 and its
test steps (P1, P2), one image rule's label and message (L1), and
documentation (L2).

---

## 1. Resolution matrix

| | Finding | Resolution | Evidence |
|---|---|---|---|
| **C1** | The CI runner selected the cross-checks by `-k` substring and stored JUnit verdicts by `name` only. A skipped real check plus a same-named passing decoy in another class exited 0; so did a real check deselected through `PYTEST_ADDOPTS`. | New `scripts/ci/firmware_crosschecks.py` (`run-firmware-crosschecks.sh` now only `exec`s it). It runs the three checks by **exact node id**, never `-k`. It refuses arguments, `PYTEST_ADDOPTS` and `PYTEST_PLUGINS`, disables plugin auto-loading and overrides ini `addopts`. It then accepts only a report holding exactly the identities `(tests.test_firmware_build_provenance, <name>)`, each once and passed, and nothing else. A nonzero pytest status is the runner's status. | §2 |
| **C2** | `_pinned_package()` fell back to `~/.platformio` even when `PLATFORMIO_CORE_DIR` named a core with a missing or wrong package. | Exactly one core is inspected: `$PLATFORMIO_CORE_DIR` when set, `~/.platformio` only when unset. A set but empty variable is refused. A missing, unreadable, non-object or wrong-version manifest fails in required mode (and skips locally). | §3 |
| **P1** | An INVALID-run restart through S1 erased app1, but T2/T3 restarted through T1 steps that skip the B_w write. A T5 restart destroyed B_c and its T4 evidence. | §7.5: "what S1 establishes and destroys"; an entry check (app0 == A) for every test; T2 and T3 step 1 is now T1 steps **1–4** (B_w written and hash-checked every time); T4 self-contained; T5's entry needs a T4 PASS **in the current sequence**, and its `valid` record is never hand-built. §7.6.2: dependency and restart matrix. §7.6.3: the exact one-restart rule. | §4 |
| **P2** | A fully observed wrong outcome satisfied both "readback differs → INVALID" and "B_w valid / no rollback → FAIL". | §7.6.1: deviations are established only by positive evidence, never inferred from the behaviour under test. Outcome readbacks are never by themselves a deviation. An effects table says what each deviation can do to a correct bootloader. A 5-row ordered decision table gives FAIL precedence. A new INCONCLUSIVE class covers ambiguous evidence: stop for review, never discarded as INVALID. Thirteen paper-tested scenarios, including the review's exact T1 case (P-1 → FAIL). | §4 |
| **L1** | A structurally valid IDF padding segment (unmapped, load address 0) was refused as "bad load address range", a bootloader rule IDF does not apply to it. | Kept as a rejection, now explicitly **POLICY**, with its own message and constant (`NON_LOADED_LIMIT` = `0x10000000`, from `should_load()`). The candidate-image profile is stated (provenance §3.4). The accepted set is unchanged. | §5 |
| **L2** | The sealed `hub-suites.log` records a trailing `tests/` that the follow-ups doc did not mention. | Attributed correction note in `OTA_F1_A1_SELF_REVIEW_FOLLOWUPS.md` §3. The root cause is identified from the session record. A new collect-only measurement and a new, correctly scoped rerun are kept separate from the sealed evidence. | §6 |
| drift | Contract intro and §4 still called H3-B uncommitted or unreviewed; V-1's framework note was in the past tense; boot-validation comments said "loop time". | Contract: H3-B committed locally (`c30b7ef`, `e566e25`), accepted with follow-ups (§2.4.12); framework pinned by F1-A1 (O-12); F1 row updated. `boot_validation.h` and `platformio.ini` comments now say elapsed time after `BootValidation::begin()`, matching `boot_validation.cpp` (`millis() - s_loopStartMs`). These are comment-only edits with line counts unchanged. | §7 |

---

## 2. C1 — the runner

**Reproduction before the change.** `probe_c1c2.py` (addendum `scripts/`)
builds throwaway trees with the runner file(s) under test, the real provenance
test file (with Codex's exact edits), a read-only symlink to the real
firmware and targets, and the pinned core `/tmp/claude-1000/f1a/core`:

| Scenario | Unchanged runner | Corrected runner |
|---|---|---|
| genuine (real file, real packages) | exit 0 | **exit 0**, 3 PASSED |
| Codex C1 #1: real check `@skip`, decoy `TestUnrelated.test_bootloader_regions_match_the_pinned_bootloader_elf` passes | **exit 0** (false green) | **exit 1**: `SKIPPED` |
| Codex C1 #2: real check deselected by `PYTEST_ADDOPTS=--deselect=…`, decoy present | **exit 0** (false green) | **exit 2**: refuses `PYTEST_ADDOPTS` |
| real check deselected by a `conftest.py` hook (a route the runner cannot refuse), decoy present | exit 1 | **exit 1**: `NOT RUN` |

Logs: `logs/probe-before/`, `logs/probe-after/`.

**Permanent regression tests** (`hub/tests/test_firmware_build_provenance.py`,
no packages needed). The runner's JUnit check is tested against synthetic
reports:

* genuine passes;
* a missing case;
* an empty report;
* a **duplicate** case;
* skipped, failure, error and an unknown child (`rerun`);
* a **substituted** identity (the decoy in the real check's place);
* an extra identity next to the genuine three;
* a collection-error case;
* a missing or torn report.

The real wrapper is tested end to end on a throwaway tree whose stand-in
module has trivially passing checks, so each negative fails for its named
reason, not for want of packages:

* genuine → 0;
* skipped + decoy → 1;
* `PYTEST_ADDOPTS` deselect + decoy → 2;
* conftest deselect + decoy → 1;
* `PYTEST_PLUGINS` → 2;
* runner arguments → 2;
* an ordinary skip → 1;
* a failing check → 1 (pytest's status);
* a missing check function → 4 (pytest's status).

A static test pins the CI wiring: the install step runs before
`bash scripts/ci/run-firmware-crosschecks.sh`, and the wrapper `exec`s the
runner. It also checks that the runner's `REQUIRED`, `MODULE`, `CLASSNAME` and
node ids name module-level test functions of this very file.

**On the real worktree** (pinned core):

| Control | Result |
|---|---|
| genuine | exit 0, 3 PASSED |
| `PLATFORMIO_CORE_DIR` → empty directory | exit 1: 3 FAILURE, `pytest exited 1` |
| `PYTEST_ADDOPTS=-x` | exit 2, refused |
| variable unset, empty `HOME` | exit 1, "must run here" |

## 3. C2 — one core, the configured one

Red before (same probe, synthetic manifests, `NG_REQUIRE_PIO_CROSSCHECKS=1`,
a valid default core under a fake `HOME`):

* configured core with framework `0.0.0`: **ACCEPTED** the default core's package;
* configured core without the package: **ACCEPTED** the default core's package.

Green after: both **REJECTED** (`pytest.fail`), naming the configured path
and never the default.

New tests:

1. an explicit valid core is used;
2. an explicit invalid core is never rescued by a valid default, for:
   * wrong version (`0.0.0`, the review's case);
   * missing package;
   * unreadable JSON;
   * non-object JSON (`[...]`, `null`);
   * no version;
3. an explicit core without any packages;
4. a set but empty variable;
5. the default core is used only when the variable is unset;
6. no valid core in required mode fails;
7. an explicit invalid core still only **skips** without required mode.

## 4. P1, P2 — bench procedure

Changes in `OTA_F1_A1_BUILD_PROVENANCE.md` §7.5–§7.6, summarised in §1 above.
The written dependency matrix is §7.6.2.

**Consistency check of the final matrix** (paper, no hardware):

* **S1** leaves A in app0 and the seed otadata, and erases app1. Each of T1–T4
  writes and hash-checks its own candidate and stages and tripwires its own
  selection at step 1, so `S1 → S2 → Tk step 1` rebuilds Tk's entry state.
* **T2 and T3** no longer pass through T1 steps that omit B_w (step 1 is T1
  steps 1–4).
* **T5's** restart is `S1 → S2 → T4 (PASS) → T5 entry conditions → T5`.
  T4 rebuilds B_c, its observed `valid` record and the two observed `valid`
  boots, and T5 still never writes app1.
* **The retry limit** (§7.6.3) counts INVALID runs per test. It includes
  prerequisite reruns (T4 within a T5 restart), and S2 failures, FAIL,
  INCONCLUSIVE and entry-check failures always stop.
* **The paper test** (§7.6.1) applies every scenario to the ordered rows,
  and each lands on exactly one row:
  * P-1 (the review's T1 case), P-3, P-5, P-7 and P-12 → **FAIL**;
  * P-2, P-4, P-6, P-9 and P-10 → **INVALID**;
  * P-8 → **PASS** (a read error cleared by stable re-reads);
  * P-11 → **INCONCLUSIVE**;
  * P-13 → stop for review.

  The requirements are met: B_w `valid` after a correct T1 is a FAIL (P-1,
  even with a deviation, P-3), and no rollback in a valid T2/T3 is a FAIL
  (P-5, P-7). An evidenced unintended reset invalidates (P-4, P-6), and so
  does a demonstrably unreliable readback (P-9). An ambiguous case (P-11) is
  not discarded as INVALID.

The known-good protections are unchanged or stronger: S1 is the factory
recovery, app0 is checked at every entry, the T5 entry conditions remain,
and a hand-built `valid` record is explicitly forbidden.

## 5. L1 — the padding segment

**Source.** IDF 4.4.7 `esp_image_format.c` `should_load()`: an unmapped
segment with `load_addr < 0x10000000` is "reserved for non-loaded addresses"
(`0x0` padding, `0x4` MD5). `process_segment()` applies `verify_load_addresses()`
only when `do_load && should_load()`. The upstream file is archived as
`pre-remediation/toolchain/upstream-idf-sources/idf447-esp_image_format.c`.
The pinned esptool's `bin_image.py` writes `ImageSegment(0, b"\x00" * pad_len)`
in `elf2image` when no RAM segment can fill an MMU alignment gap, and for
secure padding.

**Decision.** This is the narrow, conservative one: keep refusing, label it
POLICY, and state the supported profile. There is no demonstrated
compatibility need: all **20 distinct** accepted archived application images
(seed, clean HEAD, dev, release and bench builds, and the reviewer's
independent production build) have six segments and **none** non-loaded. A
future build that emits one fails closed, by name, and admitting it is a
reviewed profile change. No validation was relaxed, and no accepted image
changed.

**Red/green.**

* **The new tests** (`test_a_non_loaded_segment_is_policy_not_format` for
  `0x0`, `0x4`, `0x0FFFFFFC` → policy message, and `0x10000000` → the
  bootloader's "bad load address range"; plus
  `test_no_supported_candidate_has_a_non_loaded_segment`):
  * against the previous `fwimage.py`: **4 failed, 1 passed**. The three
    padding images were refused, but as "bad load address range", and
    `NON_LOADED_LIMIT` did not exist;
  * after the change: all pass.
* **Codex's own control:** the test's padded seed is **byte-identical** to
  Codex's `idf-padding-control.bin` (sha256 `6adf2d18…`, 1,055,968 B).
  * pinned esptool 4.11 `image_info` shows it as
    `Segment 7 … load 0x00000000 [PADDING]`, checksum valid, validation hash
    valid;
  * the gate's message is now
    `segment 6 at 0x00000000 is a non-loaded (padding/reserved) segment:
    valid for ESP-IDF, refused by NodeGarden policy …`.

## 6. L2 — the archived hub-suites command

**What is recorded** (sealed, unchanged: `self-review-followup/logs/hub-suites.log`,
sha256 `5fb1be96…`, line 3): the 28 module paths **followed by `tests/`**.
That is the exact recorded command, and it stands as recorded.

**Why.** The session record shows that the header and the pytest call used
the same expansion, `$(sed 's/[^ ]*/tests\/&/g' suites.txt)`. `suites.txt`
ends with a space and no newline, and `[^ ]*` also matches the empty field
after it, which became a bare `tests/`. So pytest did receive the directory
argument, and the earlier "28 files" description was incomplete. A directory
argument selects all of `tests/` (107 modules). The sealed log alone does
**not** establish that only the 28 modules ran, and the 1,168-pass summary
is not claimed to establish it.

**New measurement, not part of the sealed evidence** (2026-11-01, today's
tree, pytest 8.3.5, `--collect-only -q`):

* **The recorded argument list** (28 files + `tests/`): 1,224 node ids from
  28 modules.
* **The 28 files alone:** the **identical** 1,224 node ids.
* **`tests/` alone:** 4,366 node ids from 103 modules, plus one collection
  error.
* **Arithmetic:** since the sealed run, only the provenance test file changed
  (147 → 185 tests), and 1,224 − 38 = 1,186 = 3 + 1,168 + 11 + 4, the
  recorded totals.

This is corroboration from a new run, not a property of the sealed log. Why
this pytest version ignores a directory argument that follows files inside
it was not investigated.

**New, correctly scoped rerun** (exactly the 28 files, no trailing argument;
command in the log header):

* 1,206 passed, 11 skipped, 3 failed, 4 errors;
* the same 7 non-pass node ids and the same 11 skip reasons as the sealed
  log. All 7 are `MosquittoPasswdMissingError` (no `mosquitto_passwd` on this
  host);
* `logs/hub-suites-rerun.log` (sha256 `a5302dd1…`).

During this run the sandbox blocked outbound attempts to `nginx-health:80`
(a Compose service name). They came from code outside the F1-A1 change and
did not alter any result.

## 7. Documentation drift

* `OTA_IMPLEMENTATION_CONTRACT.md`:
  * the introduction and §4 state that H3-B is committed locally
    (`c30b7ef`, `e566e25`) and accepted with follow-ups (§2.4.12);
  * V-1's note says the framework version **is** pinned by F1-A1 (O-12);
  * the F1 status row names the final review and this record.
* `firmware/src/ota/boot_validation.h` and `firmware/platformio.ini`: "loop
  time" corrected to elapsed `millis()` after `BootValidation::begin()`.
  These are comments only, with the same number of lines, so no code,
  `__LINE__` or build flag changes.
* `OTA_F1_A1_BUILD_PROVENANCE.md` §8/§9 note this round, and §3.4 states the
  candidate-image profile.

Historical records stay as they were: the independent reviews, the F1-0
audit and supplement, `OTA_F1_A1_BLOCK_REMEDIATION.md`, and the earlier
paragraphs of the follow-ups doc (whose correction is an added, attributed
note).

## 8. Qualification

All runs are from the worktree, with Python 3.13.5 and pytest 8.3.5
(`/tmp/claude-1000/ota-h1-venv`), and the pinned core
`/tmp/claude-1000/f1a/core` where stated. The environment has
`PYTHONDONTWRITEBYTECODE=1` and `PYTEST_ADDOPTS` unset. The exact commands
are in the addendum `commands.txt`.

| Run | Result |
|---|---|
| C1/C2 focused (`-k "core or crosscheck or prerequisite or pinned_package"`) | 40 passed |
| Provenance file, `NG_REQUIRE_PIO_CROSSCHECKS=1`, pinned core | **185 passed, 0 skipped** |
| Provenance file, local mode, no packages | 182 passed, 3 skipped (the three cross-checks, with reason) |
| Crosscheck runner: genuine / no packages / `PYTEST_ADDOPTS` / unset + empty home | 0 / 1 / 2 / 1 |
| C1/C2 probe, unchanged vs corrected | §2, §3 |
| L1 red (previous `fwimage.py`) / green | 4 failed, 1 passed / passed (within the 185) |
| D1/D2/D6 counterexamples (`counterexamples.py`, archived) | **7/7 FIXED** |
| Release security, release scanners, the four production OTA gate tests | 73 passed, 2 skipped (no local `dev_secrets.h`; opt-in build off) |
| 28 Hub OTA/firmware/flash/release suites | 1,206 passed, 11 skipped, 3 failed + 4 errors (the same 7 `mosquitto_passwd` non-passes) |
| `git diff --check`; trailing whitespace in untracked changed files; `bash -n`; Python `ast` parse | clean |
| `ci.yml` | unchanged; byte-identical to the version the reviewer parsed with PyYAML 6.0.2 |

The provenance file includes five tests that run `git add` and `git commit`
inside throwaway temporary repositories (part of the suite since F1-A1). No
project repository was staged or committed.

The production OTA gate stays closed: the four gate tests pass, and no Hub
code changed in this round.

**Not re-run, deliberately:**

* **Image rebuilds, historical reproductions, the opt-in real build and the
  PlatformIO D3 target matrix.** No compiled source, flag or link input
  changed: the firmware edits are comment-only, with line counts kept. The
  gate wiring (`ota_slot_gate.py`) is byte-identical to the reviewed version.
  The one validator change adds a POLICY refusal, ahead of the address check,
  for a class of images that was already refused, and all 20 archived
  accepted images are still accepted.
* **Host C++ tests:** no host compiler.
* **Remote CI:** nothing is pushed.

## 9. F1-A2 procedural readiness — limitations

* **The corrected procedure is still paper only.** No hardware run, no strap,
  EN or DTR/RTS observation. This record grants no flash authorization.
* **Default T3 has an unobserved step 5.** Its FAIL is therefore a stop for
  review, which may require T3-F to discriminate; T3-F remains a separately
  approved bench arrangement.
* **Classification needs reviewer judgement in row 5 (INCONCLUSIVE).** That
  is deliberate: ambiguous evidence goes to review, not to an automatic
  restart.
* **Prerequisites before F1-A2** (unchanged):
  * the narrow independent re-review;
  * human DCO commits;
  * rebuild and hash/identity verification of A, B_w and B_c from the
    committed tree;
  * explicit authorization for a dedicated ESP32 DevKit (4 MB flash,
    eFuse summary);
  * a verified recovery bundle;
  * separate evidence storage.

## 10. Remaining follow-ups

* **F1-FU-1:** image validation at the Hub USB flasher boundary.
* **Debug env oversize:** 1,319,232 B, 8,512 B over the slot.
* **Reproducibility:** cross-host and cross-Python reproducibility, and a
  durable pinned-packages host.
* **Runtime faults:** heap, watchdog and fault testing; the hanging-candidate
  and `setup()`-crash paths (F1-D/F1-E).
* **Executable bit:** `scripts/ci/run-firmware-crosschecks.sh` is mode 644
  in the worktree, and CI calls it via `bash`. Optionally, at commit time:
  `git update-index --chmod=+x scripts/ci/run-firmware-crosschecks.sh`.
* **Padding-segment profile:** if a future framework build ever emits a
  padding segment, the L1 profile needs a reviewed decision (§5).

## 11. Files changed in this round

| File | Change |
|---|---|
| `scripts/ci/firmware_crosschecks.py` | **new**: the runner and its JUnit check (C1) |
| `scripts/ci/run-firmware-crosschecks.sh` | now a wrapper that `exec`s the runner (C1) |
| `hub/tests/test_firmware_build_provenance.py` | `_pinned_package()` (C2); C1/C2 tests; L1 tests |
| `firmware/scripts/fwimage.py` | `NON_LOADED_LIMIT`, POLICY rule and message, docstring (L1) |
| `firmware/src/ota/boot_validation.h` | comment: elapsed time after `begin()` |
| `firmware/platformio.ini` | comment: elapsed time after `BootValidation::begin()` |
| `docs/OTA_F1_A1_BUILD_PROVENANCE.md` | §3.4 profile (L1); §7 preconditions, §7.5 S1/entry/T2/T3/T4/T5, §7.6 rewritten (P1, P2); §8, §9 |
| `docs/OTA_IMPLEMENTATION_CONTRACT.md` | status wording (H3-B, framework pin, F1 row) |
| `docs/OTA_F1_A1_SELF_REVIEW_FOLLOWUPS.md` | attributed L2 correction note in §3 |
| `docs/OTA_F1_A1_FINAL_BLOCK_REMEDIATION.md` | **new**: this record |

**Evidence addendum:**
`~/nodegarden-ota-f1a1-evidence/final-block-remediation/`, a new
mode-0700 directory with its own `SHA256SUMS`. It holds the environment and
the sha256 of every changed/untracked file, all logs above, the probes, the
pre-change copies of the edited files, and the `suites.txt` input. The
earlier archives (`pre-remediation/`, `remediation/`,
`self-review-followup/`) are unchanged and verify.
