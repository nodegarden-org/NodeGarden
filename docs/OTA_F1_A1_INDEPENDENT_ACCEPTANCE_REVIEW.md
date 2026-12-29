# NodeGarden OTA — F1-A1 Independent Acceptance Review

Date: 2026-10-31  
Worktree: `~/src/nodegarden-ota`  
Branch: `feature/alpha-ota`  
Committed base: `e566e251f1dc8545ea6e3ba8fd592b3db743647b`  
Scope: all modified and untracked files in the pre-commit F1-A1 implementation.

**BLOCK. F1-A1 is not ready for acceptance or local implementation/documentation commits.** Reproducibility and production isolation are substantially verified, but the gate, release metadata, and hardware procedure have confirmed defects.

The review covered all modified and untracked files. Repository contents remained unchanged during the review; no hardware, protected main-worktree files, or Claude evidence were modified. This report was subsequently saved at the user's explicit request; saving it is the only repository change made for this review.

## Confirmed defects

### D1 — High: partition-table parsing fails open

[`ota_slot_gate.py:68`](../firmware/scripts/ota_slot_gate.py) treats any unexpected entry magic as successful termination and ignores MD5 integrity. With the tracked application, all three cases passed:

- Truncate `partition-table.bin` to its first 128 bytes.
- Corrupt the following entry's magic.
- Flip byte 208 in the table's MD5.

Require valid termination, checksum verification, and layout validation before accepting slot sizes.

### D2 — High: image validation accepts structurally invalid applications

[`ota_slot_gate.py:90`](../firmware/scripts/ota_slot_gate.py) accepted the tracked **17,536-byte bootloader as an application**. It also accepted the seed after changing its first segment address from `0x3f400020` to `0x3f400024` and recomputing the appended digest. That breaks the flash-mapping alignment required by [ESP-IDF's image validator](https://raw.githubusercontent.com/espressif/esp-idf/v4.4.7/components/bootloader_support/src/esp_image_format.c).

Check application identity/descriptor and the relevant segment constraints. Existing checksum, digest, chip-ID, truncation, trailing-byte and size checks are useful but insufficient.

### D3 — High: alternative build targets bypass the gate

[`ota_slot_gate.py:219`](../firmware/scripts/ota_slot_gate.py) attaches validation to `buildprog`; the export alias also depends on it.

In reviewer scratch storage, three bytes were appended to the release image, then this command was run:

```text
pio run -e esp32-node-release -t .pio/build/esp32-node-release/firmware.bin
```

It returned **success**, retained the malformed image, and never executed the gate. Explicit `export-factory-bundle` correctly failed on that same image. The pinned upload target also depends on the image rather than `buildprog`; that path was inspected, never executed.

Cover supported candidate-build and upload targets, including existing artifacts. Preserve the working export dependency.

### D4 — High: misleading release metadata remains possible; inherited defect

[`build_meta.py:104`](../firmware/scripts/build_meta.py) permits a later `FW_BUILD_HASH` definition, while [`export_release.py:372`](../firmware/scripts/export_release.py) trusts `NG_FW_BUILD_HASH`.

A real clean-HEAD build using an external `PLATFORMIO_BUILD_FLAGS` override exported successfully with:

- Firmware label: `manual`
- Manifest label: `e566e25`

The current F1 build environment retains those conflicting definitions, and its exporter accepted the mismatched artifact in a controlled script check. Compiler redefinition warnings do not prevent export.

Reserve the identity macros and reject conflicting overrides before compilation/export. Dirty-tree rejection alone cannot solve this.

### D5 — High: T1–T5 reset sequencing is not executable as documented

The [provenance document, line 472](OTA_F1_A1_BUILD_PROVENANCE.md) omits reset controls when writing NEW otadata and during subsequent readbacks. Pinned esptool defaults to a hard reset afterward. Consequently, writing NEW can already boot B into PENDING_VERIFY, and a subsequent readback's reset can abort it before the documented "first" boot.

Keep the device in ROM download mode throughout staging and readback using explicit reset controls, then perform exactly the intended normal boot. Apply this consistently to T1–T5 and serial-monitor handling. Step 5's existing `--after no_reset` is appropriate but insufficient by itself.

### D6 — Medium: otadata selection interpretation is incomplete

[`otadata.py:85`](../firmware/scripts/otadata.py) chooses sector 1 on equal sequence numbers; [ESP-IDF chooses sector 0](https://raw.githubusercontent.com/espressif/esp-idf/v4.4.7/components/bootloader_support/src/bootloader_common_loader.c). Different states on equal sequences therefore produce misleading output.

Also distinguish the currently recorded selection from the **next normal boot**: rollback-enabled startup changes PENDING_VERIFY to ABORTED before selecting. The decoder currently reports the pending entry as selected without explaining that transition.

## Independently verified evidence

Fresh isolated builds reproduced:

| Build | Bytes | SHA-256 |
|---|---:|---|
| Historical `859c94d` release | 1,055,952 | `a937489aaf4a0e39cf85ed00e159f8a6534aa3eeeb977bb36bcec6945c5ad08b` |
| Clean HEAD release | 1,084,656 | `a119168cc5456bb84efaec372a26ef120e5b41f0ba08dd2e45d4dbf2e225799d` |
| Current development, two separate build directories | 1,084,672 | `5f0d027cb1c654d185b6cf9d74ba11e5756c72480a9974472b965050a4940678` |

Bootloader and partition binaries matched their tracked hashes exactly. The otadata encoder reproduced all 8,192 seed bytes exactly, including its CRCs and sequence records.

| Boot artifact | Bytes | SHA-256 |
|---|---:|---|
| `bootloader.bin` | 17,536 | `3d234a7471f67b013686dabd4dee7c1fa915c9928463616a94bc9297acf1abf8` |
| `partition-table.bin` | 3,072 | `148b959cbff1c38aa8e1d5c0ba9d612c54997b945e56a63f41223eef650653a1` |
| `boot_app0.bin` | 8,192 | `f94c5d786a7a8fab06ac5d10e33bf37711a6697636dc037559ea19cc410a17f0` |

Actual resolved versions matched the configured pins: PlatformIO 6.1.19; espressif32 7.0.1; framework `3.20017.241212+sha.dcc1105b`; Xtensa toolchain `8.4.0+2021r2-patch5`; esptool package 2.41100.0; SCons 4.40801.0. All ten external library resolutions matched, including AsyncTCP 3.5.0 and BusIO 1.17.4.

This establishes **same-host reproducibility**. Cross-platform reproducibility remains unproven; Python, its dependencies and SCons resolution are not completely locked.

Test results:

- Targeted suites: **163 passed, 6 skipped, 3 failed**.
- The failures were the same missing-`mosquitto_passwd` failures Claude reported.
- **37 of 42 new tests passed**; five were excluded because they create Git repositories/commits, contrary to this review's restrictions.
- Three additional H3-B production-gate tests passed.
- A real development build left a copied release bundle byte-identical.
- The exact reported 70-test opt-in invocation was not reproduced.

Full hashes and results are recorded in the ephemeral reviewer artifact `/tmp/nodegarden-f1a1-review-dkoaavc1/review-evidence.json`; build and negative-test logs are alongside it. This temporary directory is not a durable evidence archive.

## Actual image sizes

Both OTA slots are **1,310,720 bytes**.

| Current environment | Image bytes | Remaining space | Result |
|---|---:|---:|---|
| Normal development | 1,084,672 | 226,048 | Pass |
| Release | 1,084,672 | 226,048 | Gate passed; dirty export refused |
| Debug | **1,319,200** | **−8,480** | Rejected |
| Bench withhold | 1,086,272 | 224,448 | Pass |
| Bench confirm | 1,086,320 | 224,400 | Pass |

The debug `.bin` was generated separately from its rejected ELF **only to measure it**. The reported 1,312,605-byte figure measures ELF sections, not the complete image.

Debug size does **not** block F1-A2's two fitting bench environments. The smallest correction recommended for testing is an explicit `debug_build_flags = -Os -g2 -ggdb2`, retaining symbols while optimizing for size. Re-measure through the unchanged gate; do not enlarge the layout or relax acceptance.

## Production and bench isolation

The software/link evidence is sound:

- Both bench ELFs resolve the strong, unmangled C `verifyRollbackLater` symbol returning true. The bodies, `initArduino` call literals, and linker-map resolution were checked.
- Production retains the weak implementation returning false. Its new boot-validation object has zero text/data/bss.
- The override skips early Arduino confirmation; withhold does not validate the candidate.
- The pinned framework enables the five-second panic watchdog. `enableLoopWDT()` subscribes the loop task, and Arduino services it before each `loop()` call.
- Under the documented fresh DevKit/placeholder setup, source inspection found no unconditional network wait preventing the bench policy from running. Actual startup timing and watchdog operation still require hardware observation.
- No production download, installation handler, or OTA capability advertisement was activated. H3-B gates remain closed.
- `+dev` is compatible with Hub label validation. Staged/unstaged detection and relevant untracked-file handling are correctly represented in the implementation; labels still do not identify bytes.

This is **software evidence, not physical rollback proof**.

## F1-A2 readiness and documentation corrections

F1-A2 must wait for the corrected reset procedure and validated candidate/tooling. The pre-commit acceptance blockers above also need resolution. Debug optimization, another OS/Python build, broader board coverage, runtime heap measurements and later watchdog fault injection can remain explicitly tracked follow-ups.

The planned flash offsets and sizes match the actual layout. Application and otadata writes fit their designated regions; factory erase intentionally erases the whole chip. Preserve app0 until the forward tests finish, and verify app1 is confirmed and recoverable before overwriting app0 for T5. No conclusion about deployed devices' contents follows from reproducing the repository bundle.

Required documentation changes:

- Correct gate-strength and invocation-coverage claims.
- Publish actual debug **image** size separately from ELF accounting.
- Make placeholder credential preparation explicit: bench environments inherit development-header selection and do not inherently guarantee placeholders.
- Describe deadlines as elapsed time since `BootValidation::begin()`, not accumulated loop time.
- Correct otadata interpretation and reset sequencing.
- Update stale H3-B "uncommitted" and framework "unpinned" status wording without rewriting the historical F1-0 audit.
- Preserve Claude's ephemeral evidence: exact source snapshot including untracked files, external historical pin configuration, package manifests/hashes and Python freeze, build/test logs, binaries, ELFs, both bench maps, disassembly, and checksums.

**Commit readiness: no.** Resolve the confirmed blockers and review their targeted negative-test evidence before accepting F1-A1.
