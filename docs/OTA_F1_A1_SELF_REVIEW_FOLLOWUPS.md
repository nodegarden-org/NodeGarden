# OTA F1-A1 — Self-review follow-ups N1–N6

**Status:** closed in the worktree on 2026-10-31. Uncommitted, and **not
independently reviewed**. HEAD is `e566e251f1dc8545ea6e3ba8fd592b3db743647b`
on `feature/alpha-ota`.

**Attribution.** After remediating the independent BLOCK findings D1–D6
(`OTA_F1_A1_BLOCK_REMEDIATION.md`), the author of that remediation, Claude
Code, ran an adversarial **self-review** of it. That self-review is **not** an
independent acceptance, and nothing here replaces the independent re-review.
It found D1–D6 fixed and six further low-severity issues, N1–N6. This
document records them and their closure.

The independent review `OTA_F1_A1_INDEPENDENT_ACCEPTANCE_REVIEW.md` and the
F1-0 audit are unchanged. The sealed evidence directories `pre-remediation/`
and `remediation/` are unchanged. New evidence is a separate, checksummed
addendum (§4).

---

## 1. Findings and resolution

| | Self-review finding | Resolution | Evidence |
|---|---|---|---|
| **N1** | `fwimage.parse_partition_table` scanned 95 entry slots, but the pinned bootloader scans 96 (`ESP_PARTITION_TABLE_MAX_ENTRIES` = 0xC00/32, "including terminating entry"). It refused a 94-partition table that the pinned `gen_esp32part.py` emits and the bootloader accepts. Also, the MD5 padding check and "segment 0 is DROM" were presented as IDF rules. | `PARTITION_MAX_ENTRIES` = 96, derived from the region and justified in the code. Every table and image rule is now labelled BOOTLOADER, GEN_ESP32PART, IDF-API or POLICY. MD5 padding is POLICY: neither the bootloader nor gen_esp32part reads bytes 2–15. The descriptor magic is IDF-API: the bootloader reads it only under anti-rollback, which is off. DROM-first is POLICY. | §2.1 |
| **N2** | The contract did not say that direct esptool, or the Hub's USB flasher, bypasses the PlatformIO gate. | `OTA_IMPLEMENTATION_CONTRACT.md` §8, "Image-validation trust boundary", states what is guarded and what is not (direct esptool; the Hub's `hub/nodegarden/flash/` path, which checks only manifest, SHA-256 and size). It says this is a tooling trust boundary, not proof that every flashed image was validated and not authenticity. New follow-up **F1-FU-1** covers validation at the USB flash boundary. The flasher itself is not changed. | contract §8 |
| **N3** | T3's power-cycle boot was required to show a banner that the documented power arrangement cannot capture. | §7 now states that a power-on boot cannot be captured when the board is USB-powered through its own USB-UART. T3's evidence is limited to the otadata readbacks before and after, and T3 makes **no** boot-count claim. An optional variant, T3-F, adds a separately powered serial logger and a switched board supply for full capture, as a separately approved bench change. A hazard found while editing is also fixed: T3 no longer closes or opens the monitor while the strap is removed, since a DTR/RTS pulse would be an EN reset. | provenance §7 preconditions, §7.5 T3 |
| **N4** | S2 did not prove that the images run stably, and an app-side reset during an N was not addressed. | **S2** requires one continuous, host-timestamped 90 s observation of A with no extra banner and no panic, watchdog or brownout text, before any state-changing test. §7.1 explains unplanned normal boots (loop/interrupt watchdog, panic, brownout): an unplanned reset of a pending image looks exactly like a successful rollback. Every N therefore records `reset_reason` (table taken from the pinned `esp_system.h`) and the ROM `rst:` value. It also defines software uptime versus host elapsed time; an unobserved interval is no stability evidence. **§7.6** defines INVALID versus FAIL, and how the evidence sequence restarts: S1 + S2, one restart per test, a second invalid run stops for review. **T2** now says the app writes INVALID, the bootloader leaves it unchanged, and reading ABORTED means the test is invalid. The monitor uses `-f time` for host timestamps. | provenance §7.1, §7.3, §7.5, §7.6 |
| **N5** | The bootloader-ELF and `soc.h` cross-checks skipped silently without `PLATFORMIO_CORE_DIR`, including, likely, in CI. | With `NG_REQUIRE_PIO_CROSSCHECKS=1`, a missing package, or one whose `package.json` version is not the `platformio.ini` pin, is a test **failure**. Locally they still skip, with the reason. The new script `scripts/ci/run-firmware-crosschecks.sh` runs exactly the three cross-checks (the new gen_esp32part boundary check included) and fails unless the JUnit report shows each one PASSED. The firmware CI job sets `PLATFORMIO_CORE_DIR=$HOME/.platformio` and runs the script after `pio pkg install`. A static test pins that wiring. | §2.2 |
| **N6** | The log of the 166-test opt-in run did not record its command or environment. | Recorded in §3, for that run and for every N1–N5 qualification run. | §3, §4 |

---

## 2. Red / green

### 2.1 N1

Boundary tests (`hub/tests/test_firmware_build_provenance.py`):

| Test | Table | Expected |
|---|---|---|
| `test_the_largest_valid_table_is_accepted` | 94 partitions, MD5 in slot 94, end marker in slot 95, exactly 0xC00 bytes | accepted, by both parser and gate |
| `test_one_partition_more_leaves_no_slot_for_the_end_marker` | 95 partitions + MD5 fill all 96 slots; then the same + an end marker past 0xC00 | "no terminating entry"; "more than the 3072" |
| `test_without_md5_the_end_marker_slot_is_policy_not_format` | 95 partitions + end marker, no MD5. The bootloader accepts this table. | refused by POLICY ("no MD5"), not by length |
| `test_a_table_without_any_end_marker_is_refused` | 96 partition entries, no end marker | "no terminating entry" |
| `test_the_boundary_agrees_with_the_pinned_gen_esp32part` | real `gen_esp32part.py` of the pinned framework: 94 → byte-identical to the test's table and accepted; 95 → the tool refuses ("longer than max") | as stated |

The old `test_a_table_without_any_end_marker_is_refused` itself encoded the
off-by-one: it had an end marker in slot 95 and expected a refusal. It is
replaced by the 96-entry case above.

* **Red** (new tests, old `fwimage.py`): 3 failed, 144 passed
  (`logs/red-n1.log`). The largest valid table was refused, the no-MD5 table
  was refused for the wrong reason, and the gen_esp32part check failed.
* **Green:** 147 passed, 0 skipped (`logs/green-n1.log`).
* **No weakening:** the original D1/D2/D6 counterexample harness reports
  "FIXED" for all seven cases (`logs/counterexamples-after-n1.log`). The
  D1/D2 negative tests are unchanged and pass, among them the review's
  three tables, the bootloader as candidate and the misaligned resealed
  image.

### 2.2 N5

* **Positive:** `PLATFORMIO_CORE_DIR=<pinned core> bash
  scripts/ci/run-firmware-crosschecks.sh` → exit 0, all three crosschecks
  PASSED (`logs/n5-positive.log`).
* **Negative, packages absent:** `PLATFORMIO_CORE_DIR` unset, and `HOME` an
  empty directory → exit 1. All three fail with "NG_REQUIRE_PIO_CROSSCHECKS=1
  but pinned package … not installed" (`logs/n5-negative-missing.log`).
* **Negative, skipped or not run, even with pytest exit 0:** the script's
  JUnit checker, run on a report with one skipped test and one absent →
  exit 1, "SKIPPED" and "NOT RUN"; with no report → exit 1
  (`logs/n5-negative-skip.log`, inputs `scripts/junitcheck.py`,
  `scripts/skip.xml`).
* **Unit tests:** missing package skips locally and fails when required;
  only the pinned `package.json` version counts (a different framework build
  fails with "found only …"); the CI job sets the core location and runs the
  script after `pio pkg install`.
* The workflow YAML parses, and the firmware job's step order is: core
  location, Install PlatformIO (+pytest), Fetch dependencies, **Gate
  cross-checks**, Host tests, …. CI itself has not run: nothing is pushed.

---

## 3. Test provenance (N6)

Common environment, unless a row says otherwise:

* Host the development host.
* Python 3.13.5: test venv `/tmp/claude-1000/ota-h1-venv`, pytest 8.3.5.
* PlatformIO Core 6.1.19 in `/tmp/claude-1000/f1a/venv` (Python 3.13.5),
  sourced via `pioenv.sh` (archived as `original-166-pioenv.sh`).
* `PLATFORMIO_CORE_DIR=/tmp/claude-1000/f1a/core`, holding espressif32 7.0.1,
  framework-arduinoespressif32 3.20017.241212+sha.dcc1105b,
  toolchain-xtensa-esp32 8.4.0+2021r2-patch5, tool-esptoolpy 2.41100.0.
* Telemetry off; no network needed.

| Run | Where | Command / selection | Result |
|---|---|---|---|
| **Original opt-in, 166** (remediation, before N1–N5) | build clone `/tmp/claude-1000/f1a/src` at `e566e25`, with the remediated test file and `ci.yml` copied in and a placeholder `dev_secrets.h`; `pioenv.sh` set `PLATFORMIO_CORE_DIR` | `NG_RUN_PIO_TESTS=1 PYTHONDONTWRITEBYTECODE=1 python -m pytest -q -p no:cacheprovider -rs tests/test_release_security.py tests/test_firmware_build_provenance.py`, run from `hub/` (verbatim: `original-166-command.txt`) | 166 passed, 0 skipped. Log `remediation/logs/pytest-optin-realbuild.log`, sha256 `88d5cfca…`, in the sealed `remediation/SHA256SUMS` |
| **Opt-in, repeated after N1–N5** | fresh clone of `e566e25` with all 20 changed/untracked worktree files overlaid (0 mismatches); placeholder `dev_secrets.h` copied from the example; pinned libdeps | same selection, from `hub/`, plus `NG_REQUIRE_PIO_CROSSCHECKS=1` | **175 passed, 0 skipped**: the 166 plus 9 new. This includes the real `pio run -e esp32-node` build, which left the release bundle unchanged. `logs/optin.log` `602d17a0…` |
| Provenance, red | worktree `hub/` | `python -m pytest -q -ra -p no:cacheprovider tests/test_firmware_build_provenance.py`, old `fwimage.py` | 3 failed, 144 passed. `logs/red-n1.log` `a151a485…` |
| Provenance, green | same | same, fixed `fwimage.py` | 147 passed, 0 skipped. `logs/green-n1.log` `25871bdc…` |
| D1/D2/D6 counterexamples | scratch | `python -I counterexamples.py <worktree>/firmware/scripts <worktree>` | 7/7 FIXED. `logs/counterexamples-after-n1.log` `db055c2f…` |
| N5 controls | worktree | §2.2 | `n5-positive.log` `9d307740…`; `n5-negative-missing.log` `b08f48e7…`; `n5-negative-skip.log` `143e12be…` |
| D3 targets after N1 | qualification clone, scratch env `rr-fakeupload` (extends release; `upload_command` copies to a scratch file, no device) | `scripts/d3.sh`: 2 corruptions (in-segment byte flip; `bootloader.bin` as the app) × 8 paths (default, buildprog, direct `.bin`, upload, `nobuild upload`, `size upload`, `export-factory-bundle`, checkprogsize), plus 7 valid controls | 16/16 refused at the gate, nothing uploaded or exported; 7/7 valid controls pass, uploads byte-identical. `logs/d3-after-n1/summary.txt` `07a2a481…` |
| Hub OTA / firmware / flash / release suites (28 files) | worktree `hub/` | `PLATFORMIO_CORE_DIR=… NG_REQUIRE_PIO_CROSSCHECKS=1 python -m pytest -q -p no:cacheprovider -ra` + the 28 `test_{factory,firmware,flash,ota,release}_*.py` files (exact list in the log header) | 1168 passed, 11 skipped, 3 failed, 4 errors. All 7 non-passes are `MosquittoPasswdMissingError` (no `mosquitto_passwd` on this host; same 7 before N1–N5). The 11 skips are environmental (no `mosquitto_passwd`, esptool not in the dev venv, no local `dev_secrets.h`, the opt-in build, run separately above). `logs/hub-suites.log` `5fb1be96…` |

**Correction to the last row (2026-11-01, after the final independent
review's L2; by the same author, Claude Code).** The command recorded in
`logs/hub-suites.log` line 3 is exact, and it ends with a **trailing
`tests/`** after the 28 files. It came from the list file's trailing space
(`sed 's/[^ ]*/tests\/&/g'` also matches the empty field), and the same
expansion was passed to pytest. So "the 28 files" above understated the
argument list: a directory argument selects more than 28 modules. The sealed
log alone does not establish that only those 28 modules ran. A new
collect-only measurement, not part of the sealed evidence, compares the two
selections. See `OTA_F1_A1_FINAL_BLOCK_REMEDIATION.md` §6 and its evidence
addendum. The sealed log and its manifest are unchanged.

**Not re-run, deliberately:** no image rebuilds and no historical
reproducibility. N1–N6 change no firmware source, no compile or link flag
and no PlatformIO configuration. `fwimage.py` and the gate run after linking
and only read the image. The self-review's rebuilds (§4, `self-review-run/`)
already matched every reported hash.

**Not run here:** CI (nothing pushed); host g++ firmware tests (no C++
compiler on this host; no host test touches `config.h` or the identity
macros).

---

## 4. Evidence addendum

`~/nodegarden-ota-f1a1-evidence/self-review-followup/`, mode 0700,
with its own `SHA256SUMS`. It is a separate directory; `pre-remediation/` and
`remediation/` are not modified.

* `environment.txt`: versions, environment, `git status`, and the SHA-256 of
  every changed or untracked worktree file at archive time;
* `logs/`: every run in §3;
* `scripts/`, `inputs/`:
  * the pre-N1 `fwimage.py`, the D3 and JUnit-check scripts;
  * the generated 94/95-partition CSVs, the 94-partition binary, and the
    gen_esp32part logs;
* `self-review-run/`: the self-review's own runs:
  * provenance and Hub suites;
  * D3 matrix;
  * resealed-image probes;
  * the four rebuilt images' hashes (release `cda2c796…`, dev `50a35360…`,
    bench-withhold `ec232cd9…`, bench-confirm `7fd34aad…`), with build logs.
    The images themselves are not copied; identical bytes are already in
    `remediation/`.
* `original-166-command.txt`, `original-166-pioenv.sh`.

No credentials: no `dev_secrets.h` (the placeholder copies stayed in
scratch), no `.env`, no key material (checked by name and content).

---

## 5. F1-A2 procedural limitations, updated

* Nothing in §7 has been executed. The strap, EN and DTR/RTS sequencing is
  reasoned from the pinned sources and esptool 4.11, not observed.
* T3 in the documented arrangement proves survival and abort of
  PENDING_VERIFY across power loss, not a boot count. A boot count needs
  T3-F (separate logger, switched supply), a separately approved bench
  change.
* An unplanned reset is detected by banner count and `reset_reason`, where a
  boot is capturable. The 90 s S2 observation lowers its likelihood but
  cannot exclude it.
* A hanging candidate (task-watchdog path), a crash in `setup()`, real
  `esp_ota_*` writes, MQTT health, camera boards and FireBeetle remain out of
  F1-A2 (§7.7).
* F1-A2 still needs: the independent re-review, a human DCO commit, bench
  images rebuilt from the committed tree, explicit flash authorization and a
  dedicated bench board.

## 6. Remaining follow-ups (not blocking)

* **F1-FU-1:** validation at the Hub's USB flash boundary (contract §8).
* Debug env oversized (provenance §3.3); cross-host reproducibility; heap
  headroom; a durable host for the pinned packages (provenance §9).
* `scripts/ci/run-firmware-crosschecks.sh` is created without the executable
  bit (the worktree is not chmod-able from the agent). CI invokes it via
  `bash`. `git update-index --chmod=+x` at commit time is optional.
