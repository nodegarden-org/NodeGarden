# OTA F1-0 — Supplementary findings from the second audit

Date: 2026-10-31. Audited HEAD: `e566e251f1dc8545ea6e3ba8fd592b3db743647b`.

Two read-only F1-0 audits were made of the same commit:

* **Primary audit:** `docs/OTA_F1_0_FEASIBILITY_AUDIT.md`, the independent
  report. It is authoritative for F1-0 and is not modified by this file.
* **Second audit:** produced in a Claude session. Its report lived only in
  ephemeral scratch space (`/tmp/claude-1000/…/F1-0_ESP32_OTA_AUDIT.md`).

This file preserves the findings of the second audit that the primary audit
does not contain, or states differently. It does not restate shared findings,
and it does not override the primary audit. Where the two disagree, the
difference is listed in §3 as **unresolved**. It is not a fact.

For each finding, "Status" records what F1-A1
(`docs/OTA_F1_A1_BUILD_PROVENANCE.md`) has since established. Labels:

* **[F]** inspected or measured;
* **[I]** inferred;
* **[P]** needs hardware;
* **open** design question.

## 1. Findings unique to the second audit

| ID | Finding | Original label | Status after F1-A1 |
|---|---|---|---|
| S-1 | The development env (`esp32-node`) and the release env (`esp32-node-release`) of one commit report the same `fw_version`/`fw_build_hash` while their bytes differ (the dev build may compile `dev_secrets.h`). The contract §3 match rule (version + build hash) therefore cannot distinguish them, and H3-A's store would treat two such uploads as a conflict. | [F] | **Confirmed and mitigated:** non-release builds now carry `+dev` (provenance §4.1). Release labels are unchanged. Labels remain non-identifying by design |
| S-2 | `build_meta.py` used `git diff --quiet`, which misses staged changes and untracked files, so `-dirty` under-reported. | [F] | **Fixed:** dirty = changes against `HEAD` (staged or not) or untracked non-ignored files under `firmware/` (provenance §4.1) |
| S-3 | The ESP-IDF app descriptor is generic for every NodeGarden build (`arduino-lib-builder`, IDF version, lib-builder date). Only `app_elf_sha256` is build-specific, and it hashes the ELF, not the `.bin`. | [F] / [I] for the elf2image offset | **Confirmed [F]:** `--elf-sha256-offset 0xb0` in the framework's `tools/platformio-build.py:247-254` |
| S-4 | The node can establish verified image identity only by hashing its running partition from offset 0 for the full artifact length, including the appended 32-byte digest. The image length equals the file length for these artifacts. | [F] for the seed layout | **Enforced at build time:** the slot gate refuses any `.bin` with trailing bytes (provenance §3.4). The node-side hashing is F1-B/F1-D work |
| S-5 | The hub should consider requiring `app_sha256 == bound artifact_sha256` for `installed`/`confirmed` → `succeeded`, replacing the version + build-hash match rule. | open | Open (the primary audit raises the same choice as "agree whether `app_sha256` becomes mandatory") |
| S-6 | Arduino's `Update` library is unsuitable for F1: it writes via `esp_partition_*`, offers only MD5, and has its own magic-byte hold-back. Use `esp_ota_*` directly. | [I] | Not re-examined. Additionally: `CONFIG_OTA_ALLOW_HTTP` is not set, so `esp_https_ota` refuses `http://` [F], and plain HTTP needs `esp_http_client` (or a TCP client) together with `esp_ota_*` |
| S-7 | espMqttClient uses a **clean session** by default, and the firmware never calls `setCleanSession(false)`. The broker therefore discards queued QoS 1 messages for the node across a disconnect. The contract §2.4.5 sentence about "the node's persistent session queue" may not describe current behaviour. | [I] | **Confirmed [F]:** `espMqttClient 1.7.3 src/MqttClient.cpp:32` `_cleanSession(true)`. Stale delivery after reconnect is therefore mainly in-flight redelivery, not a broker backlog. Broker-side behaviour is still **[P]** |
| S-8 | The OTA payload URL host comes from `HUB_BASE_URL`, default `http://nodegarden.local:8000` (`hub/nodegarden/config.py:38`) or `:80` in compose (`docker-compose.yml:220`). Resolving `.local` from the node's HTTP client depends on lwIP mDNS support. Alternative: the node uses its own proven hub endpoint and only the path. | [I] / open | **Config fact [F]:** `CONFIG_LWIP_DNS_SUPPORT_MDNS_QUERIES=y` in the pinned sdkconfig. Run-time resolution is **[P]**. The choice of host source stays **open** |
| S-9 | Advertising `ota_protocol: 1` opens the hub's per-node gate. It must therefore appear only in the build that passed physical qualification (F1-E), not in intermediate F1 builds. | open | Unchanged; F1-A1 advertises nothing |
| S-10 | An OTA *downgrade* to any pre-F1 image auto-confirms (no `verifyRollbackLater` override) and cannot report OTA events. Such targets should be refused (O-6). | [I] | **Mechanism confirmed [F]:** pre-F1 images keep the weak default, which returns false (provenance §5.3) |
| S-11 | A developer `pio run -t upload` (no erase) rewrites bootloader / partitions / `boot_app0.bin` / app0 but keeps NVS. An F1 journal therefore has to detect an external reflash (running image matches neither the recorded previous nor the target image), close the stale record, and claim nothing. | [I] | Unchanged (the primary audit notes that an application-only upload need not erase NVS; the concrete reconciliation rule is from the second audit) |
| S-12 | A one-record journal is insufficient. Keep a small ring (for example N≈8) of terminal `(generation, command_id, outcome)`. | open | Overlaps the primary audit's "single last command is insufficient"; the ring size is still open |
| S-13 | `initArduino()` erases the NVS partition on `ESP_ERR_NVS_NEW_VERSION_FOUND`. If a candidate built on a newer framework writes a newer NVS format and is then rolled back, the previous image would wipe NVS. A framework-major change by OTA therefore needs its own qualification. | [I] | **Code confirmed [F]:** `esp32-hal-misc.c:249-253` in the pinned package. The consequence for a framework-major OTA is still [I] |
| S-14 | The Arduino loop task is not on the task watchdog, so a hung `loop()` never resets and a PENDING_VERIFY image would stay pending. | [I] | **Confirmed [F]:** `main.cpp` `loopTaskWDTEnabled = false`; `CONFIG_ESP_TASK_WDT_CHECK_IDLE_TASK_CPU1` not set. The bench module calls `enableLoopWDT()` (provenance §5.5) |
| S-15 | The camera's 32-bit `esp_random()` boot scope is drawn before RF start. A node-wide OTA `boot_id` should be ≥ 64-bit, drawn after RF start, or combine an NVS boot counter with a random value. | [I] | Open |
| S-16 | `NvsStore::save` ignores every `put*` result and always returns true (`storage/nvs_store.cpp`). It is a pattern the OTA journal must not copy. | [F] | Complements the primary audit's note on unchecked `ConfigStore`/`NvsStore` writes |
| S-17 | On a generation mismatch, should the node send no reply, or `rejected{generation_mismatch}` echoing the **command's** generation? The latter is correlatable and never installs. | open | Open |
| S-18 | SPIFFS (1,441,792 B) is not used by any firmware source. Slot growth would be a USB-reflash event for every node, so the layout decision should be made before the Alpha fleet grows, especially if TLS is expected. | [F] / open | Unchanged; the partition table is unchanged in F1-A1 |

## 2. New findings during F1-A1 (not in either F1-0 audit)

| ID | Finding | Label |
|---|---|---|
| A-1 | An unpinned `platform = espressif32` resolves today to **8.0.0** (2026-10-19), which requires framework `~4.30312.0`: Arduino-ESP32 3.x on ESP-IDF 5. A fresh unpinned build would silently change framework major version. | [F] |
| A-2 | The pinned set reproduces the tracked seed bit for bit, plus `bootloader.bin` / `partition-table.bin` / `boot_app0.bin`. | [F] |
| A-3 | `esp32-node-debug` exceeds the OTA slot at HEAD (1,312,589 > 1,310,720 B, PlatformIO's check). Pre-existing. | [F] |
| A-4 | PlatformIO's own size check uses the first `factory`/`ota_0` partition and ELF section sizes. It does not check the `.bin` against the smallest OTA slot, so the new gate does. | [F] |
| A-5 | The framework object `firmware_msc_fat.c.o` embeds `__DATE__`/`__TIME__` but is not linked; final images stay reproducible. | [F] |
| A-6 | espMqttClient 1.7.3 declares `ESP32Async/AsyncTCP >=3.4.0`. It is compiled but not linked, and is now pinned to 3.5.0. | [F] |

## 3. Differences between the audits — unresolved

These are recorded so that review can decide them. Neither audit's position
is established fact.

| ID | Topic | Primary audit | Second audit | Status |
|---|---|---|---|---|
| D-1 | Source of the node's current generation | Add a fresh hub authorization for establishing generation and admitting an OTA, bound to a node-generated nonce. Never learn the generation from the OTA command. | Under the Alpha trusted-LAN assumption (R-T1), the generation of the last config the node accepted (persisted in `ng_cfg`, CRC-checked) is sufficient. Commands never set it. | **Unresolved** design decision (protocol addition vs. existing state) |
| D-2 | Partition layout timing | Keep the layout unless measured size or NVS needs force a change. | Decide explicitly now whether slot growth (TLS, camera) is expected, because any change later is a fleet-wide USB reflash. | **Unresolved**; F1-A1 measured 226,064 B free per slot at HEAD |
| D-3 | Bootloader rollback | Unproven in the shipped bootloader. | "Very likely" from shared sdkconfig, unproven. | **Superseded by F1-A1:** established at code level (reproduced binary plus disassembly). Hardware observation is still required, and neither position is established on hardware |
| D-4 | Numeric estimates (OTA code size, TLS heap/flash, confirm deadline ≤ 120 s) | Not given numerically. | Order-of-magnitude estimates. | The second audit's numbers are **[I]**, not measurements; do not cite them as facts |
