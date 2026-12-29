# Package 5 hardware qualification — exploratory T1–T5 and P4-HW-01 closeout

On ESP32 node `90723c`, the owner observed rollback after reset, application rejection and power loss, persistence of a confirmed image, and rollback to a previously confirmed OTA slot. T1, T2, T4 and T5 passed on this bench. T3 passed with a gap in the power-on serial capture. The running candidates in T1–T5 used the simplified bench policy. P4-HW-01 then ran the actual Package 4 OTA Core and ESP-IDF post-boot adapter: a deferred-validation candidate in `PENDING_VERIFY` with no authoritative OTA transaction rejected itself without Hub authority, and the device returned to the confirmed fallback. P4-HW-01 passed, including its final integrity checks.

These tests support the owner's decision of 2026-11-24 to include frozen Package 4 in the Closed Alpha, with its four deferred defects tracked in pre-alpha issue 34. [Package 4 §17](OTA_POST_BOOT_RECOVERY.md) They are exploratory. They are not formal qualification, independent acceptance or evidence of production readiness.

This is an **owner-reported** record of terminal observations on the test laptop. Independent review of the original files is pending. Formal F1-A1 qualification and production readiness remain open. The repository's F1-A1 build-provenance document calls the formal physical procedure **F1-A2** in §7. [Build provenance and formal procedure](OTA_F1_A1_BUILD_PROVENANCE.md)

## Hardware and tools

| Item | Session inventory |
|---|---|
| Board | ESP32 DevKit V1, 30-pin, ESP32-D0WD-V3 revision 3.1, 4 MiB flash, 40 MHz crystal |
| Serial and download mode | CH340 USB-UART at 115200 baud. GPIO0 is absent from the headers. The operator used the physical BOOT button as the download-mode strap. |
| Hosts | Native PlatformIO builds on the development host. Physical testing and evidence capture on the test laptop. |
| Test tools | Python virtual environment, esptool 4.7.0, bitstring 4.3.1, pyserial miniterm, `script` with timing logs, and `otadata.py` |
| Security inspection | Flash encryption and secure boot disabled. No eFuse modifications. |

## Build provenance

The owner reported successful native PlatformIO builds of `esp32-node-release`, `esp32-node-ota-qual`, `esp32-node-ota-qual-dv`, `esp32-node-ota-bench-withhold` and `esp32-node-ota-bench-confirm`. The worktree was dirty on `feature/alpha-ota` at `d223602`. Release export refused the dirty tree as intended. The operator used no override. Both bench images reported `d223602-dirty+dev`. The owner reported successful SHA-256 checks for all transferred candidates.

| Candidate | Bytes | Reported SHA-256 | Policy and use |
|---|---:|---|---|
| `bench-withhold.bin` | 1179872 | `95a10dbd730eebc8eacfbae3ddc9d3da8ef117f6b1787e1ac8ab9c07a87c92c1` | Confirmation disabled, invalidation deadline 60000 ms. Trial image in T1–T3 and T5. |
| `bench-confirm.bin` | 1179920 | `38627a3e99d4d22e5c164e0a2a8f504c86e6cd85df1400458fdd40e8afbcd0bd` | Confirmation deadline 20000 ms, automatic invalidation disabled. Confirmed in T4 and recovered in T5. |
| `ota-qual-dv.bin` | 1187424 | `4a41eae838d0c057d5d2d60451d979f2426e15a4b9241e0263f0aa0045af0c5a` Deferred validation `dv=1`, version 0.1.0, build `d223602-dirty+dev`. During T1–T5 it was written to the inactive slot, verified and replaced with bench images without activation. Trial image in P4-HW-01. |

## Original flash and recovery material

Original app0 booted before testing. It reported firmware 0.1.0, build `e029509`, with a valid image checksum and internal hash. The full partition was saved as `inspection/app0.bin`. Original app1 was erased. The installed bootloader matched the pinned qualification bootloader binaries and the installed partition table matched the expected table.

| Region | Flash offset | Size (hex bytes, where reported) |
|---|---:|---:|
| Bootloader | `0x1000` | — |
| Partition table | `0x8000` | — |
| NVS | `0x9000` | `0x5000` |
| otadata | `0xe000` | `0x2000` |
| app0 | `0x10000` | `0x140000` |
| app1 | `0x150000` | `0x140000` |
| SPIFFS | `0x290000` | `0x160000` |
| Coredump | `0x3f0000` | `0x10000` |

| Private full-flash backup (4 MiB each) | Reported SHA-256 |
|---|---|
| `esp32-original-4mb-retry.bin` | `8f75183872de3689983f43954273664c146e62383c4997b8eeef28cb77cf04f3` |
| `esp32-original-4mb-verify.bin` | `7d43c0c49263ce5f57cfdc8bdc77ff7bbb35b91d3860aa49796912a604f1740a` |

The owner found 28 differing bytes, all in the NVS sector starting at `0x9000`. All other bytes matched. The backups passed plausibility checks. A full restore remains untested. Keep the raw backups private on test laptop because they contain provisioning data.

## Test matrix

| Test | Trial and intervention | Observed boot and raw otadata outcome | Result |
|---|---|---|---|
| T1 — Bootloader rollback | Sector 0 seq 1 `UNDEFINED` (app0), sector 1 seq 2 `NEW` (app1). Withhold ran in app1, reported `PENDING_VERIFY`, and deferred Arduino confirmation. At about 13 s the operator reset into UART download mode, before the 60 s invalidation deadline. Raw otadata independently showed the pending state. | The next normal boot returned to original app0, build `e029509`. app0 `UNDEFINED` selectable, app1 `ABORTED` ineligible. Both CRCs valid. | Exploratory PASS |
| T2 — Application rollback | Withhold ran in app1 in `PENDING_VERIFY` and requested invalidation at uptime **62888 ms**. | Software reset (`SW_CPU_RESET`, ESP `reset_reason=3`, `watchdog_resets=0`). Original app0 resumed. app0 `UNDEFINED` selected, app1 `INVALID`. Both CRCs valid. | Exploratory PASS |
| T3 — Trial power loss | Withhold ran in app1 in `PENDING_VERIFY`. The operator disconnected USB power after the last application line at about **8.35 s**. The host monitor reported a disconnect exception. | After power restoration the operator observed original app0 running with `POWERON_RESET`. app0 `UNDEFINED` selected, app1 `ABORTED`. Both CRCs valid. Loss of USB also removed UART. Reopening the monitor could reset the board, leaving the first restored boot without uninterrupted serial evidence. | Exploratory PASS with evidence limitation |
| T4 — Confirmation and persistence | Confirm was installed and verified in app1. The first command chain omitted staging `NEW`: the existing `ABORTED` entry persisted and app0 booted. This was a setup deviation. On the corrected attempt app1 booted `PENDING_VERIFY`, marked itself valid at uptime **21423 ms**, and operated for at least 109 s. | Raw otadata showed app1 `VALID` and selected. Two controlled normal resets booted app1 directly as `VALID` with no repeated trial. The complete 8192-byte otadata readback was byte-identical across the restarts. | Exploratory PASS on corrected attempt |
| T5 — Rollback to a confirmed OTA image | With T4's confirmed app1 preserved, withhold replaced original app0. Sector 0 seq 3 `NEW`, sector 1 seq 2 `VALID`. app0 booted `PENDING_VERIFY` and requested invalidation at uptime **62943 ms**. | Software reset returned to valid app1 and identified app0 as last invalid. Raw sector 0 seq 3 `INVALID` ineligible, sector 1 seq 2 `VALID` selectable. Both CRCs valid. Next boot selects app1. | Exploratory PASS |

Both slot images passed post-test flash verification in **each** of T1–T5. The owner reported these application lines at the decision and recovery points:

```text
T2 and T5  ota-bench: confirmation deadline passed -> mark_app_invalid_rollback_and_reboot
T4         ota-bench: mark_app_valid -> ESP_OK, img_state now valid
T5         ota-bench: running=app1@0x150000 boot=app1 img_state=valid last_invalid=app0 reset_reason=3
```

The confirmation and invalidation calls were observed at uptimes above the configured deadlines. These measurements describe the individual runs. Strict timing guarantees remain unqualified.

## Final integrity verification and hardware at T1–T5 closeout

| Slot | Installed image verified against | Sequence | Final state |
|---|---|---:|---|
| app0 at `0x10000` | `bench-withhold.bin` | 3 | `INVALID`, ineligible |
| app1 at `0x150000` | `bench-confirm.bin` | 2 | `VALID`, selected for next normal boot |

The original firmware remains available in the private backups. Node ID `90723c`, WLAN configuration, hub target, board profile and sensor scheduler configuration survived the tested transitions. WLAN and NTP operated. The owner also observed recurring MQTT connection failures (reason 7), hub discovery failures, a PSRAM ID read warning, missing BME280, missing calibration NVS namespace and unscaled analog sensor configuration. These observations did not prevent the isolated tests. Their resolution and complete application health remain unverified.

## P4-HW-01 — Local rejection of an unauthorized trial boot

**Purpose.** Verify that the actual Package 4 post-boot implementation rejects a `PENDING_VERIFY` image without an authoritative OTA transaction, independently of Hub connectivity. Unlike T1–T5, this test runs the NodeGarden OTA Core and the ESP-IDF post-boot adapter, not the simplified bench timer policy.

| Item | Record |
|---|---|
| Candidate | Environment `esp32-node-ota-qual-dv`, `ota-qual-dv.bin`, 1187424 bytes, SHA-256 `4a41eae838d0c057d5d2d60451d979f2426e15a4b9241e0263f0aa0045af0c5a`, build `d223602-dirty+dev`, version 0.1.0, deferred validation `dv=1` |
| Starting state | Board `90723c` unchanged from T5. app0 `bench-withhold.bin`, seq 3 `INVALID`. app1 `bench-confirm.bin`, seq 2 `VALID`. Both otadata CRCs valid, selected slot `ota_1`. Both images verified before the intervention. Private 8192-byte otadata and 20480-byte NVS snapshots taken. |
| Intervention | Verified the candidate SHA-256 locally. Wrote it to inactive app0 at `0x10000`. Verified app0 against `ota-qual-dv.bin` and app1 against `bench-confirm.bin`. Staged the existing T5 staging file `od-new-t5.bin` at `0xe000`: sector 0 seq 3 `NEW` selectable, sector 1 seq 2 `VALID` selectable, both CRCs valid, selected slot `ota_0`, predicted state at boot `PENDING_VERIFY`. Read back the complete 8192-byte otadata and confirmed byte equality with the staging file using `cmp`. Started a timed serial capture while holding BOOT, released BOOT and initiated one normal boot. |
| Observed outcome | The candidate started and reported `journal absent (rule S10); running image pending_verify` at 1003 ms. Provisioning loaded and the sensor scheduler was built. The last candidate application line was at 1128 ms. An automatic `SW_CPU_RESET` followed, with no manual reset between trial and fallback boot, before any successful WLAN or MQTT connection and without a session grant or Hub authority. The fallback ran app1 `VALID`, reported app0 as last invalid and `reset_reason=3`, `watchdog_resets=0`, and its journal selector reported S10 absent. |
| Final persistent state | Read back in ROM download mode after the fallback capture: sector 0 seq 3 `INVALID`, CRC valid, not selectable. Sector 1 seq 2 `VALID`, CRC valid, selectable. Selected slot `ota_1`, next normal boot `ota_1` `VALID`. The candidate was explicitly invalidated, not marked `ABORTED` by the bootloader after an interrupted trial. |
| Final integrity verification | Post-test `esptool verify_flash`: app0 at `0x10000` against `ota-qual-dv.bin` (1187424 bytes) and app1 at `0x150000` against `bench-confirm.bin` (1179920 bytes), both verify OK with matching digest. Pre-test and post-test otadata SHA-256 are identical. A complete post-test NVS snapshot was taken. |
| Result | **Exploratory PASS**, including the final image integrity checks |

UART lines reported by the owner:

```text
candidate  [    1003][I] ota: journal absent (rule S10); running image pending_verify
ROM        rst:0xc (SW_CPU_RESET),boot:0x13 (SPI_FAST_FLASH_BOOT)
fallback   [     466][I] ota-bench: running=app1@0x150000 boot=app1 img_state=valid last_invalid=app0 reset_reason=3
fallback   [     467][I] ota-bench: policy confirm_after_ms=20000 invalidate_after_ms=0
fallback   [     478][I] diag: reset_reason=3 watchdog_resets=0
fallback   [    1262][I] ota: journal absent (rule S10)
```

After the fallback boot, provisioning remained available, WLAN connected and NTP synchronized. MQTT remained disconnected with reason 7.

**Interpretation and limits.** The observed behavior is consistent with the expected `local_safety` / `not_this_boots_trial` decision and with prior source review. The UART capture does not print that decision label. The application timestamps do not establish an exact rollback completion time: the last candidate line was at 1128 ms, and the subsequent ROM banner confirms the software reset.

| Snapshot | SHA-256 |
|---|---|
| `../private/p4-hw-01/otadata-before.bin` | `e968dde74c9872bafc1e496022719f4c2454636a86faa878746ce477eb2013b1` |
| `otadata-staged-p4-hw-01.bin` | `46fa5fd90a253319db7c3344994ef6764504b834439c64d5c8da9709ad5ae330` |
| `otadata-result-p4-hw-01.bin` | `e968dde74c9872bafc1e496022719f4c2454636a86faa878746ce477eb2013b1` |
| `../private/p4-hw-01/nvs-before.bin` | `e3a4425cadc73c78b9bfa1d4030fbaf577457a897f9ab3cabf9e3764ad27d1df` |
| `../private/p4-hw-01/nvs-after.bin` | `d99ed35f96a12296bc0f75790feca8beb74f767fc37e62d7295f6582d31d5071` |

The NVS hashes differ. The changed NVS entries have not been independently decoded. The difference is not evidence of a journal mutation or of corruption; the fallback's journal selector reported S10 absent.

P4-HW-01 demonstrates the Package 4 local rejection and rollback path on physical silicon without Hub authority. It does not establish successful journal-based trial confirmation, T08–T11 correctness, full network OTA execution, Hub reconciliation or health verification, formal hardware qualification, or resolution of the four deferred defects. The candidate image was installed and the otadata staged manually over UART. The candidate was built from the frozen dirty worktree. The existing bootloader, partition table and provisioning were retained.

## Hardware at P4-HW-01 closeout

| Slot | Installed image verified against | Sequence | Final state |
|---|---|---:|---|
| app0 at `0x10000` | `ota-qual-dv.bin` | 3 | `INVALID`, ineligible |
| app1 at `0x150000` | `bench-confirm.bin` | 2 | `VALID`, selected for next normal boot |

The board was last observed in ROM download mode.

## Evidence index and independent review

The owner's originals are under `~/nodegarden-hardware/` on **test laptop**. Paths in the table are relative to `candidates/`. Each serial basename denotes both its `.log` and its `.timing` file. Staged snapshots describe test inputs. The trial/recovery logs and post-trial readbacks document outcomes.

| Test | Serial and timing basenames | Otadata files |
|---|---|---|
| T1 | `t1-trial`, `t1-rollback` | `otadata-before-t1.bin`, `otadata-staged-t1.bin`, `otadata-pending-t1.bin`, `otadata-aborted-t1.bin` |
| T2 | `t2-trial` | `otadata-staged-t2.bin`, `otadata-invalid-t2.bin` |
| T3 | `t3-trial`, `t3-recovery` | `otadata-staged-t3.bin`, `otadata-aborted-t3.bin` |
| T4 | `t4-retry`, `t4-persistence` | `otadata-staged-t4.bin`, `otadata-valid-t4-retry.bin`, `otadata-persistence-t4.bin` |
| T5 | `t5-trial` | `otadata-staged-t5.bin`, `otadata-invalid-t5.bin` |
| P4-HW-01 | `p4-hw-01` | `otadata-staged-p4-hw-01.bin`, `otadata-result-p4-hw-01.bin`; private `../private/p4-hw-01/otadata-before.bin` |

P4-HW-01 also used `ota-qual-dv.bin` and `bench-confirm.bin` in `candidates/` and the private NVS snapshots `../private/p4-hw-01/nvs-before.bin` and `nvs-after.bin`. Files under `../private/` stay on test laptop and are not transferred. This document records owner-reported terminal observations; the test laptop files have not been inspected from the development host. The initial T4 command chain has no separately identified log in this index. The original T3 serial gap cannot be recovered from the later boot. Development-host copies of the listed files, capture-file hashes, and separate transcripts for builds, security inspection and flash verification have yet to be inventoried for this review.

Retain a private copy of the session evidence. Verify the file hashes after copying.

For independent review, retain the source manifest and record the archive path, collection date, hosts and reviewer. From the verified archive directory on the development host, decode every snapshot with the repository helper and compare the T4 confirmation and persistence readbacks:

```bash
(
  set -e
  for snapshot in otadata-*.bin; do
    python3 ~/src/nodegarden-ota/firmware/scripts/otadata.py decode "$snapshot"
  done
  cmp otadata-valid-t4-retry.bin otadata-persistence-t4.bin
)
```

Check each decoded sector's sequence, state and CRC, stored selection and predicted next boot against the matrix. Match the timed UART lines to running slot, image, uptime and reset cause. Record which statements each file corroborates, including the scope of the T4 byte comparison. On test laptop, compare the image sizes and hashes to the provenance table and check the two private dump hashes and difference offsets locally. Inventory any existing operator transcripts for staging, verification and build provenance. Record unavailable items as gaps. Keep raw backups, provisioning data and unredacted serial captures out of the repository.

## Qualification limits and remaining work

The session retained the installed bootloader, partition table and NVS, with original app0 as the initial fallback. It omitted a full factory erase and staging sequence. It used dirty builds, esptool 4.7.0 (formal pin 4.11.0), a 115200-baud UART setup and a hand-operated BOOT button. The formal procedure specifies 460800 for esptool and 115200 for the monitor. T3 lost serial continuity and T4 required corrected staging. A formal run still requires its own baseline, procedure and evidence.

T1–T5 demonstrate physical ESP-IDF rollback and confirmation under the bench policy. P4-HW-01 demonstrates the Package 4 local rejection of a pending image without an authoritative transaction (journal absent, S10). Journal-based trial confirmation, T08–T11, hub reconciliation, complete network OTA execution, recovery from interrupted inactive-slot writes and production OTA safety remain unqualified. By owner decision of 2026-11-24, Package 4 is included in the Closed Alpha frozen and unremediated. The independent CHANGES REQUIRED verdict stands. The four deferred recovery defects remain tracked in pre-alpha issue 34. [Package 4 §17.2](OTA_POST_BOOT_RECOVERY.md) B-1 network execution, M7, the Hub production gate and the Factory safety gates remain unchanged.

**Recommended next hardware test — observe one journal transition (R-P2/T08).** Use the verified `ota-qual-dv.bin` already in app0 after P4-HW-01, re-staged as `NEW`, and retain the confirmed app1 as fallback. Before activation, prepare a coherent bench journal fixture in `SELECTED` using the existing record format, actual source and candidate identities, slot addresses and matching pre-switch otadata evidence. Verify the fixture, staged `NEW` entry and fallback by readback. Provide a bench MQTT connection that can deliver the first CONNACK before the 300000 ms trial deadline while withholding a healthy OTA grant. Package 4 uses that connection to establish this boot's identity. The MQTT failures observed here make that a test prerequisite. [Package 4 post-boot behavior, §§4 and 16.4](OTA_POST_BOOT_RECOVERY.md)

Capture one controlled normal boot, then enter UART download mode before the deadline for a private journal and otadata readback. Pass this single case only if app0 ran the expected candidate, both the running image and raw entry indicate `PENDING_VERIFY`, and the selected durable journal record advanced from `SELECTED` to `TRIAL` for the same transaction, destination and observed boot identity. Check that the installed event is present and that no confirmation was recorded. A missing fixture, CONNACK or durable readback leaves the transition unverified. This proposed local test exercises the journal writer while preserving the B-1 and M7 gates. Confirmation, journal-driven rejection and source-side reconciliation require subsequent cases.
