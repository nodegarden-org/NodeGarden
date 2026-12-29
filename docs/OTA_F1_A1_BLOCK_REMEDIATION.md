# OTA F1-A1 — Remediation of the independent BLOCK (D1–D6)

Date: 2026-10-31.
Worktree: `~/src/nodegarden-ota`, branch `feature/alpha-ota`.
Base: committed HEAD `e566e251f1dc8545ea6e3ba8fd592b3db743647b`. Every change
is **uncommitted**.

The verdict being remediated is
`docs/OTA_F1_A1_INDEPENDENT_ACCEPTANCE_REVIEW.md`, **BLOCK**, with six
confirmed defects D1–D6. That document is preserved unchanged
(sha256 `46d0e79ec6b34d6275e09032f3f906f8320d5ca636e81c3b2401b464a96e6790`).
Nothing here revises its verdict. This file adds the remediation evidence
for a targeted re-review.

The corrected state is described in `docs/OTA_F1_A1_BUILD_PROVENANCE.md`:

* §3.4: table, image and target coverage;
* §4.3: identity;
* §5.2: bench credentials and deadlines;
* §7: bench procedure.

Restrictions kept: no commit, push, fetch, merge or rebase. No flashing, USB
upload, production MQTT, Docker deployment or F1-B/F1-C work. The protected
main worktree and the D4.5.2 qualification were not touched. Production OTA
stays disabled.

Evidence labels: **[F]** observed here; **[I]** inferred; **[P]** needs hardware.

---

## 1. Method

1. **Phase A.** The original scripts were snapshotted (archived under
   `remediation/originals/`, with hashes). Each counterexample was then
   reproduced against them **before** any change:
   * D1/D2/D6 with a harness on the exact review inputs;
   * D3/D4 with real PlatformIO builds in scratch clones.
2. **Correction.** Strict rules taken from the pinned ESP-IDF v4.4.7 sources
   (fetched at tag `v4.4.7`, archived with hashes):
   * `flash_partitions.c`, `esp_image_format.c`, `bootloader_common_loader.c`, `bootloader_utility.c`;
   * the pinned package's `gen_esp32part.py`, `soc.h` and `bootloader_dio_40m.elf` symbols;
   * esptool 4.11 `__init__.py`/`loader.py` for D5.
3. **Phase B.** The same inputs and builds were re-run against the
   remediated tree, with positive controls. Historical and clean-HEAD rebuilds
   were repeated. Test suites ran in isolated scratch clones and the existing
   FastAPI venv.

---

## 2. Findings

### D1 — partition-table parsing failed open

| | |
|---|---|
| **Reproduced** | **Yes [F].** With the tracked application, the original gate accepted all three tables: truncated to 128 bytes; entry 4's magic zeroed; MD5 byte 208 flipped (`phaseA-D1D2D6-original.log`). |
| **Root cause** | The parser treated any non-`0x50AA` magic as the end of the table, ignored the MD5 entry and required no terminator. Four valid-looking entries (nvs, otadata, app0, app1) were enough. `export_release.py` had the same fail-open loop for `target.json`. |
| **Correction** | `firmware/scripts/fwimage.py` `parse_partition_table()` + `ota_layout()`, used by the gate **and** the exporter. **IDF rules:** only `0x50AA` entries, a single MD5 entry whose digest matches, or the `0xFFFF/0xFF/0xFF` end marker, within 95 entries and 0xC00 bytes (*corrected after the self-review, N1: 96 entry slots, so up to 94 partitions with MD5; see `OTA_F1_A1_SELF_REVIEW_FOLLOWUPS.md`*); every region inside the 4 MB flash. **gen_esp32part rules:** unique names, no overlap, nothing below 0x9000, app offsets 64 KiB aligned, one otadata of exactly 0x2000. **Bootloader slot indexing:** OTA slots `ota_0..ota_(n-1)` contiguous and unique, n ≥ 2. **POLICY, stated as such:** MD5 entry present, nothing after it, data offsets 4 KiB aligned, slot sizes multiples of 4 KiB, NUL-padded ASCII names, no unknown flags, nvs and otadata present. The exporter now validates the table **before** copying any file. A refusal no longer leaves a half-replaced bundle. |
| **Red / green** | Red: 3/3 accepted. Green: 3/3 refused: "truncated at entry 4 … before its end marker"; "entry 4 has invalid magic 0x0000"; "MD5 mismatch" (`phaseB-D1D2D6-remediated.log`). Regression tests cover the 3 originals plus 30 neighbouring table and layout cases, and the exporter's fail-closed parse. |
| **Remaining limitation** | Validates the table this build produced. It says nothing about the table on a deployed node [P]. |

### D2 — structurally invalid images accepted as applications

| | |
|---|---|
| **Reproduced** | **Yes [F].** Two cases were accepted: the tracked 17,536-byte `bootloader.bin`, and the seed with segment 0 moved from `0x3f400020` to `0x3f400024`, its appended digest recomputed. |
| **Root cause** | The validator checked only container integrity (magic, chip id, bounds, checksum, digest, length). It applied none of the IDF's per-segment rules and did not require an application descriptor. A recomputed digest therefore made any re-addressed image "valid". |
| **Correction** | `fwimage.inspect_app_image()`, after `esp_image_format.c` of v4.4.7: ≤ 16 segments; length a multiple of 4 and < 16 MB; mapped IROM/DROM segments agree with their flash offset modulo the 64 KiB MMU page (app partitions are 64 KiB aligned by the table rule); loaded segments pass `verify_load_addresses()`. That covers DRAM/IRAM/RTC classes, the bootloader's own DRAM `0x3FFF0000–0x3FFF04D0` and loader IRAM `0x40078000–0x4007B3AF` (symbols of the pinned `bootloader_dio_40m.elf`, re-read by a test from the ELF) and the inverted D/IRAM alias recursion. Segment 0 must be DROM and start with `esp_app_desc_t` magic `0xABCD5432` (`esp_ota_get_partition_description()`). Existing checksum, digest, chip, truncation, trailing-byte and size checks are kept. |
| **Red / green** | Red: both accepted. Green: the bootloader is refused with "segment 0 0x3fff0030-0x3fff04d0 invalid: overlaps bootloader data", the bootloader's own reason. The misaligned seed is refused with "segment 0 load address 0x3f400024 does not match its flash offset 0x20 modulo the 64 KiB MMU page". Regression tests reseal (checksum and digest) every structural mutation, so only the rule under test can refuse. Covered: IROM misalignment, DRAM over bootloader data, D/IRAM alias, loader IRAM, below or above IRAM, peripheral space, segment 0 not DROM, missing descriptor, 17 segments. A positive control confirms that resealing an unmodified seed is the identity. Every real image passes: seed, clean HEAD, the `"manual"` build, and all four remediated envs. |
| **Remaining limitation** | Not derivable from bytes: the bootloader's run-time stack-overlap test (it depends on SP) and the chip revision range. Both are re-checked by the bootloader at boot. |

### D3 — alternative targets bypassed the gate

| | |
|---|---|
| **Reproduced** | **Yes, and worse than reported [F].** Every case started from an **existing** `firmware.bin` with 3 bytes appended, in a scratch clone whose extra env uses `upload_protocol = custom`, an uploader that only copies `$SOURCE`. Results: `-t .pio/build/<env>/firmware.bin` exit 0, gate not run; `-t upload` **exit 0, corrupted image uploaded**; `-t nobuild -t upload` **exit 0, corrupted image uploaded**; `-t size`, `-t checkprogsize`, `-t <firmware.elf>` exit 0. Default, `buildprog` and `export-factory-bundle` already failed. |
| **Root cause** | The gate hung off `buildprog` only. PlatformIO's `upload` depends on the image and `checkprogsize`, not on `buildprog`. A file target or `nobuild` never builds `buildprog`. |
| **Correction** | `ota_slot_gate.py`, deny by default. The gate is a dependency of `buildprog` and `upload`. For any explicit target list it is appended to SCons `BUILD_TARGETS` and made a dependency of every requested alias, except `checkprogsize`, which the image itself depends on; a dependency there was a cycle, found in the first remediated run. The exemption list holds targets that cannot place an application image: clean, erase, monitor, menuconfig, compiledb, envdump, idedata, and the FS-image targets. With `-t nobuild`, where `FLASH_EXTRA_IMAGES` is not registered, the table is read from `$BUILD_DIR/partitions.bin`. That too was found and fixed in the first remediated run, where it refused for the wrong reason. The export dependency is unchanged. |
| **Red / green** | Final matrix (`logs/d3-remediated/summary.txt`): all 9 corrupted cases exit 1 with the gate's refusal, nothing uploaded. Valid-image controls: default, direct `.bin`, `nobuild upload`, `checkprogsize` and `size` exit 0 with the gate's pass line. Both uploads delivered a byte-identical copy. `envdump` is not gated. No real upload was made. |
| **Remaining limitation** | `esptool.py` run by hand is outside any build gate. |

### D4 — release identity could be overridden

| | |
|---|---|
| **Reproduced** | **Yes [F].** A clean `e566e25` release build with `PLATFORMIO_BUILD_FLAGS='-DFW_BUILD_HASH=\"manual\"'` exited 0 and exported, with 132 "redefined" warnings. The published image `11194263…` embeds only `manual`, while `firmware.json` says `e566e25`. |
| **Root cause** | `build_meta.py` added `FW_BUILD_HASH` but did not reserve it, and a later command-line definition won. The exporter wrote `build_hash` from the build environment, not from the bytes. |
| **Correction** | Three layers. **(1)** `build_meta.py` refuses, before compiling, any `-D`/`-U` of `FW_BUILD_HASH`/`FW_VERSION` in any compiler flag variable or `PLATFORMIO_*` flag env var, any `build_unflags` entry naming one, and any `#define`/`#undef` of one in `src/`, `include/` or `lib/` other than `config.h`'s. **(2)** `include/config.h` `#error`s on a predefined `FW_VERSION`. **(3)** `src/build_identity.cpp` compiles `"NGFWID1|" FW_VERSION "|" FW_BUILD_HASH "|"` (32 B, kept with `-Wl,--undefined=ng_fw_identity`). The gate requires exactly one record equal to `config.h`'s version and the derived label. `export_release.py` re-checks it on the bytes it publishes, before writing. |
| **Red / green** | Remediated real builds (`logs/d4-remediated/summary.txt`): the review's override → exit 1 at layer 1, 0 objects compiled. `PLATFORMIO_BUILD_SRC_FLAGS=-DFW_VERSION=…` and `PLATFORMIO_BUILD_UNFLAGS=-DFW_BUILD_HASH` → exit 1 at layer 1. A forced `-include` of an outside header that redefines the hash, which layer 1 cannot see, compiled 134 objects and was then refused by the gate: "image embeds … build 'manual' but this build claims … 'e566e25-dirty'". No export ran. A forced-include `FW_VERSION` → `config.h` `#error`. The clean control builds with identity `0.1.0/e566e25-dirty+dev`. |
| **Remaining limitation** | The record proves which label was compiled, not which bytes. Only the artifact SHA-256 identifies bytes (provenance §4.2). Images built before the record have none, so nothing can check theirs: the tracked seed and any earlier node firmware. |

### D5 — bench reset sequencing

| | |
|---|---|
| **Reproduced** | **Yes, by inspection [F].** The pinned esptool 4.11's `--after` default is `hard_reset` (`esptool/__init__.py:150-161`). T1 step 2 (`write_flash 0xe000 od-new.bin`) and step 3 (readbacks) named no reset option. The write would have performed the trial boot (NEW → PENDING_VERIFY), and a readback's reset would then have aborted it, all before the documented "first" boot. Nothing was flashed. |
| **Root cause** | The plan relied on remembering per-command reset options, and did not separate "ROM download mode" from "normal boot". |
| **Correction** | Provenance §7 is rewritten. A physical IO0-to-GND strap holds the chip in ROM download mode (D) for **all** staging and readback, so any reset (EN, DTR/RTS, esptool, watchdog, brownout, power) lands in D. The 2nd-stage bootloader, the only thing that changes otadata at boot, cannot run. Each normal boot (N) is one logged operator action: monitor started with the strap fitted, strap removed, EN pressed. Leaving N back to D is "hold EN, fit strap, release EN", so GPIO0 is never driven against the strap; GPIO0 is XCLK on the camera profile. esptool uses the exact 4.11 spellings (`--before default_reset --after no_reset`, plus `ESPTOOL_AFTER=no_reset`). `hard_reset`, `soft_reset` and `watchdog_reset` are forbidden. Every otadata write is read back immediately as a tripwire: NEW must still read NEW. ROM banners count the boots: `SPI_FAST_FLASH_BOOT` versus `DOWNLOAD_BOOT`. The monitor runs `--rts 0 --dtr 0`. app0 keeps the known-good A until T5. T5 runs only after app1 = B_c is shown `valid` twice and read back. It writes app0 only, never app1, so the validated recovery image cannot be destroyed. |
| **Red / green** | Procedural, no hardware: the old and new §7 are archived. T1 now has a PENDING_VERIFY readback between the trial boot and the rollback boot, which the old ordering could not produce. |
| **Remaining limitation** | Not executed. Board-specific auto-reset behaviour on port open is mitigated by the strap, not proven. Needs re-review and human flash authorization (F1-A2). |

### D6 — otadata interpretation

| | |
|---|---|
| **Reproduced** | **Yes [F].** Equal sequence numbers 2/2 (sector 0 `valid`, sector 1 `new`): the decoder selected sector 1; IDF selects sector 0. A PENDING_VERIFY record was reported as the selection, with no next-boot prediction. |
| **Root cause** | `max((seq, sector))` breaks ties toward sector 1, while IDF's `MAX(seq0, seq1) == seq0` picks sector 0. The decoder modelled only the stored selection, not the rollback-enabled boot path. |
| **Correction** | `otadata.py` mirrors the pinned `bootloader_common_ota_select_valid/_invalid`, `bootloader_common_select_otadata` and `bootloader_utility_get_selected_boot_partition`. `selection` is the stored records' active entry, which is what the running app's `esp_ota_get_boot_partition()` reports. `next_boot` is the next normal boot: every PENDING_VERIFY becomes ABORTED, then selection, then NEW becomes PENDING_VERIFY. Also modelled: the no-selectable-record fallback to ota_0, with `set_actual_ota_seq` when contents are initial; the "no factory, try all partitions" forward scan when no CRC is valid; and the fallback order if the selected slot does not verify. CRC and invalid/aborted handling are kept, and the build output is unchanged (byte-identical `boot_app0.bin`). |
| **Red / green** | Red: both defects present. Green: equal sequence → sector 0; pending → `next_boot` `ota_0` after `pending_verify → aborted` (sector 1). Tests cover: equal sequences with different states in both orders, higher-sequence selection, pending, aborted and invalid records, the T5 reverse case, both pending, blank otadata (initial contents), bad CRC, no valid CRC, and the shipped seed (`ota_0`, no transitions, rebuilt byte for byte). |
| **Remaining limitation** | A reading aid. The bootloader's actual behaviour, including power loss during its own otadata write, is [P]. |

---

## 3. Qualification (Phase B)

| # | Item | Result |
|---|---|---|
| 1 | Red/green for all six counterexamples | D1/D2/D6 harness: **7 defects → 0** (`phaseA…original.log` → `phaseB…remediated.log`). D3 and D4 as in §2 (real builds). D5 procedural |
| 2 | Malformed table/image and alternative-target negatives repeated | Yes: 138-test suite; D3 matrix with 9 corrupted and 6 valid controls; D4 matrix with 6 builds |
| 3 | Historical `859c94d` and clean HEAD rebuilt in isolated clones | Both PASS |
| 4 | Historical artifacts byte-identical | `859c94d` firmware `a937489a…` = tracked seed; bootloader `3d234a74…`, table `148b959c…`, `boot_app0` `f94c5d78…` identical. Clean HEAD `a119168c…` = earlier and reviewer value |
| 5 | Sizes re-measured | dev 1,084,704 (226,016 free); release 1,084,704; bench withhold 1,086,304 (224,416); bench confirm 1,086,336 (224,384); debug **image** 1,319,232 (**−8,512**; ELF accounting 1,312,637). The method is calibrated: it reproduces the release `.bin` exactly. A second full build gave identical hashes for every buildable env |
| 6 | Override resolution | Bench withhold `4018369c T` / confirm `401836c4 T`, body `movi.n a2, 1`, map resolves to `boot_validation.cpp.o`. dev/release `401839fc W`, body `movi.n a2, 0` |
| 7 | Tests | Provenance **138 passed, 0 skipped**; same file against the original scripts **61 failed + 44 errors** (red). Targeted Hub suites **901 passed, 3 failed, 6 skipped**. Opt-in real build **166 passed, 0 skipped**. The Git-based label tests ran, in pytest temp repositories |
| 8 | Environmental failures versus baseline | The same 3 `mosquitto_passwd` failures as clean HEAD and the review. Skips: 4 × `mosquitto_passwd`, 1 × no local `dev_secrets.h`, 1 × `NG_RUN_PIO_TESTS` unset |
| 9 | Production OTA disabled | The firmware has no `esp_ota_begin/write/set_boot_partition`, no `esp_https_ota` and no `ota_protocol` advertisement. The Hub production-gate tests (`test_no_production_code_opens_the_gate`, `test_the_production_gate_creates_nothing`, …) pass. H3-B is committed locally; its gate stays closed |

Remediated image hashes (dirty tree, not distributable):

| Env | SHA-256 |
|---|---|
| `esp32-node` | `50a3536015bb8971e389a9d336d979d24265eb6822149e138541a69d2ebfeede` |
| `esp32-node-release` | `cda2c7968398a47ff9ab82775dd8239c49b9d3d35e3090a9a4136d58b42cc656` |
| `esp32-node-ota-bench-withhold` | `ec232cd915e94c0c9725469396f08aecd327912a3ee7b94f9a92fe1b3595ef33` |
| `esp32-node-ota-bench-confirm` | `7fd34aad1ab0e3a032e71d0fbe597da125ffa3bdb83ed957c36051c31e19de02` |

Each of these images carries all 5 placeholder credential strings. The
check prints no values.

---

## 4. Statements the review asked to be explicit

* Same-host reproducibility is established. Cross-host reproducibility is
  **not**.
* Bootloader rollback is proven at code and link level, **not** on physical
  hardware.
* The debug env is **oversized** (image 8,512 B over the slot). It is not
  changed here.
* Bench credentials:
  * they are now **forced** to the tracked placeholders (`NG_OTA_BENCH` →
    `dev_secrets.example.h`) and checked in the bytes before flashing;
  * the env name is not relied on.
* Boot-validation deadlines are elapsed `millis()` since the end of
  `BootValidation::begin()`, not accumulated loop time.
* `docs/OTA_F1_0_FEASIBILITY_AUDIT.md` (historical F1-0 audit) is unchanged:
  sha256 `6bd9b2b2…` before and after.
* H3-B is committed locally (`c30b7ef`, `e566e25`), and its OTA production
  gate stays closed. Stale "uncommitted" / "unpinned" wording in the contract
  was corrected, without touching the F1-0 audit.

---

## 5. Evidence

Durable, outside Git, mode 0700: `~/nodegarden-ota-f1a1-evidence/`.

* `pre-remediation/` is the state the review saw:
  * the exact worktree snapshot including untracked files (ignored files and `dev_secrets.h` excluded);
  * builds of all five envs (bins, ELFs, both bench maps, the debug ELF);
  * disassembly and build logs;
  * the toolchain inventory: manifests, a per-file package hash list, registry metadata, `pip freeze`, the Python version;
  * the ESP-IDF sources consulted;
  * the reviewer's top-level ephemeral evidence files (copied; its source clones were not, because they contain `dev_secrets.h`).
* `remediation/`:
  * the original scripts;
  * every Phase A and Phase B log;
  * the D3/D4 matrices;
  * the historical and clean-HEAD rebuild artifacts;
  * the remediated builds (bins, ELFs, maps);
  * the debug measurement, link disassembly, injection headers, placeholder check and the scratch scripts.

Each tree has a `SHA256SUMS`. A credential check found no `dev_secrets.h`
or `.env` in either tree. Multi-gigabyte package caches were not copied, only
their manifests and hashes.

---

## 6. Status

* **F1-A2 blockers that remain:**
  * a targeted re-review of this remediation, in particular the corrected
    §7 procedure;
  * explicit human authorization to flash a dedicated bench board;
  * a rebuild of the bench images from the committed tree.
* **Readiness:** ready for a **targeted independent re-review** of D1–D6.
  Not committed. Committing remains a human decision after that review.
