# NodeGarden OTA — F1-0 feasibility and bootloader audit

Date: 2026-10-31  
Worktree: `~/src/nodegarden-ota`  
Branch: `feature/alpha-ota`  
Audited HEAD: `e566e251f1dc8545ea6e3ba8fd592b3db743647b`

**Verdict: the partition scheme is suitable for two-slot OTA, but the firmware is not ready to implement the H3-B contract safely.** The main blockers are unqualified bootloader behavior, Arduino’s early image confirmation, generation freshness, durable command/event recovery, and running-image identity.

The audit was read-only and the worktree remained clean throughout it. No builds or test suites were run, devices accessed, or commits created. Existing binary artifacts were decoded and hashed using read-only inspection. Production OTA remains disabled. This report was subsequently saved at the user’s explicit request; saving it is the only repository change made for this task. Protected main and D4.5.2 qualification were not modified.

Below, **fact** means inspected source or artifact; **inference** means a conclusion requiring additional verification; **bench** identifies physical testing still required. Proposed implementation and test work is not authorization to execute it.

## 1. Firmware architecture and build evidence

[platformio.ini](../firmware/platformio.ini) defines one Arduino application for classic ESP32, compiled as `esp32dev`. Runtime board profiles cover DevKit 30-pin, DevKit 38-pin, FireBeetle 2 ESP32-E and ESP32-CAM. This is not an ESP32-S2/S3/C3 universal image.

The release target specifies 4 MiB flash, DIO and 40 MHz. Both shipped executable image headers agree. PSRAM probing is enabled globally; the camera requires PSRAM, while non-camera boards must work without it.

The application runs Wi-Fi recovery, MQTT, sensor scheduling and camera servicing from its main loop. MQTT explicitly disables the library’s internal task. This matters: an OTA download performed synchronously inside the MQTT callback would prevent normal MQTT servicing.

The build uses an **unpinned** `espressif32` platform and version ranges for libraries. No repository `sdkconfig`, bootloader build configuration, local PlatformIO installation, `.pio` build directory, ELF or map file was available. Comments reference Arduino package `3.20017.241212+sha.dcc1105b`, but comments do not pin the build.

The shipped app descriptor contains:

| Field | Actual embedded value |
|---|---|
| Project | `arduino-lib-builder` |
| Version | `esp-idf: v4.4.7 38eeba213a` |
| IDF version | `v4.4.7-dirty` |
| Descriptor build date | March 5, 2024 |
| NodeGarden release manifest | Version `0.1.0`, build `859c94d` |

The descriptor date identifies framework build metadata, not the NodeGarden release date.

## 2. C1 — Partition safety

The shipped partition binary was decoded, its MD5 verified, and its entries compared with [partitions.csv](../firmware/partitions.csv) and [target.json](../hub/firmware_targets/esp32/target.json). They agree.

Addresses below use an exclusive end:

| Region | Start | End | Size | Purpose |
|---|---:|---:|---:|---|
| Bootloader allocation | `0x001000` | `0x008000` | 28 KiB | Shipped binary occupies 17,536 B |
| Partition-table allocation | `0x008000` | `0x009000` | 4 KiB | Shipped table is 3,072 B |
| `nvs` | `0x009000` | `0x00E000` | 20,480 B / 20 KiB | Persistent application/configuration data |
| `otadata` | `0x00E000` | `0x010000` | 8,192 B / 8 KiB | OTA selection and image state |
| `app0`, `ota_0` | `0x010000` | `0x150000` | 1,310,720 B / 1,280 KiB | App slot A |
| `app1`, `ota_1` | `0x150000` | `0x290000` | 1,310,720 B / 1,280 KiB | App slot B |
| `spiffs` | `0x290000` | `0x3F0000` | 1,441,792 B / 1,408 KiB | Reserved filesystem |
| `coredump` | `0x3F0000` | `0x400000` | 65,536 B / 64 KiB | Crash-dump allocation |

There is no factory rescue-app partition. `boot_app0.bin` is initial OTA metadata, not another executable bootloader. Reserving SPIFFS or coredump space does not establish that either feature is operational.

The checked-in [firmware.bin](../hub/firmware_targets/esp32/release/firmware.bin) measures:

| Measurement | Result |
|---|---:|
| Actual application file size | **1,055,952 B** |
| App-slot utilization | **80.56%** |
| Remaining space per slot | **254,768 B**, approximately **248.8 KiB** |
| Complete-file SHA-256 | `a937489aaf4a0e39cf85ed00e159f8a6534aa3eeeb977bb36bcec6945c5ad08b` |

Its size/hash match the release manifest; its appended ESP image digest also verifies.

**Answer:** the shipped application fits either slot, and the layout permits updating one slot while retaining the other and preserving NVS. **Candidate fit is unknown.** There is no F1 candidate artifact, and the current source differs from build `859c94d`, notably through hub-address recovery changes. The 248.8 KiB margin is measured against the shipped seed, not a build of HEAD.

Keep the existing layout unless measured candidate size or NVS capacity requires otherwise. Repartitioning would require a separately planned USB migration; it cannot be slipped into application OTA.

## 3. C2 — Rollback support

The framework family supports the required APIs: inactive-partition selection, OTA begin/write/end/abort, boot selection, image-state inspection, mark-valid and invalidation/reboot. ESP-IDF documents `NEW → PENDING_VERIFY → VALID`, with an unconfirmed reset causing rollback when configured. [ESP-IDF 4.4.7 OTA documentation](https://docs.espressif.com/projects/esp-idf/en/v4.4.7/esp32/api-reference/system/ota.html)

However, **rollback enabled in the actual shipped bootloader remains unproven**:

- The inspected bootloader SHA-256 is `3d234a7471f67b013686dabd4dee7c1fa915c9928463616a94bc9297acf1abf8`.
- Its binary is present, but its exact build configuration/provenance is not.
- Upstream Arduino 2.0.17’s ESP32 SDK configuration enables `CONFIG_BOOTLOADER_APP_ROLLBACK_ENABLE` and its compatibility alias. That is supporting evidence, not a verified match to this bootloader. [Upstream SDK configuration](https://raw.githubusercontent.com/espressif/arduino-esp32/2.0.17/tools/sdk/esp32/sdkconfig)
- The shipped application contains Arduino rollback-related strings. Their presence proves linked framework machinery, not bootloader behavior.

There is a second, independent problem: NodeGarden defines neither `verifyRollbackLater()` nor `verifyOta()`. In upstream Arduino 2.0.17, the defaults permit `initArduino()` to mark a pending image valid before NodeGarden’s `setup()`. Thus, even a rollback-capable bootloader would not provide the intended application-health window without changing startup behavior. [Arduino startup implementation](https://raw.githubusercontent.com/espressif/arduino-esp32/2.0.17/cores/esp32/esp32-hal-misc.c)

Required prerequisites are:

1. Pin the framework/toolchain and establish exact bootloader provenance.
2. Verify that both bootloader and app-side OTA library use compatible rollback configuration.
3. Defer Arduino’s automatic confirmation.
4. Implement bounded application validation and explicitly mark valid only after it succeeds.
5. Ensure a hang causes a reset; pending verification alone is not a timer.
6. Demonstrate rollback on dedicated hardware.

A project compiler define cannot retrofit a prebuilt bootloader. If replacement is required, it needs USB provisioning. An application fallback cannot recover from a candidate that never reaches the application and is not equivalent to bootloader rollback.

## 4. C3 — Persistent command identity and generation

Current storage uses Arduino Preferences/NVS:

| Namespace | Existing contents and behavior |
|---|---|
| `ng_prov` | Wi-Fi/MQTT credentials, hub endpoint, board profile; seeded if absent |
| `ng_cfg` | Two configuration blobs, CRC/schema/version, active-slot pointer; generation lives inside the stored JSON |
| `ng_cal` | Calibration coefficients |
| `ng_camcmd` | One camera command journal record: generation, command ID, execution/result state |

[ConfigStore](../firmware/src/config/config_store.cpp) provides a useful dual-record pattern, but its active-pointer write result is unchecked. [NvsStore](../firmware/src/storage/nvs_store.cpp) also does not check individual provisioning writes. These implementations should not be treated as an established OTA transaction guarantee.

The [camera command journal](../firmware/src/camera/manual_capture_journal.cpp) demonstrates durable intent-before-action and readback verification. It remembers only the most recent command. Copying it unchanged would permit an older command to become unfamiliar after a newer record replaces it.

NVS initialization is framework-owned. The inspected upstream Arduino startup erases the default NVS partition on certain initialization errors, including no-free-pages/new-format errors. This is another reason missing OTA state must disable execution rather than imply “never executed.” That framework behavior still needs confirmation against the pinned package.

USB reinstall behavior is concrete:

- The [factory flash plan](../hub/nodegarden/flash/plan.py) defaults to full-chip erase.
- It writes bootloader, partition table, initial OTA metadata, application and a fresh 20 KiB provisioning image.
- The provisioning image contains `ng_prov` fields, **not generation or OTA history**.
- Even a plan without full-chip erase replaces the NVS partition when its provisioning step runs.
- The factory MAC-derived node ID survives.
- The hub recognizes a configured node announcing as unprovisioned, creates a recovery generation, and restores configuration/calibration through its recovery workflow. [Recovery implementation](../hub/nodegarden/flash/recovery.py)

A manual application-only serial upload is different: it need not erase NVS or create a new generation. The audit cannot generalize “USB reinstall” to every external flashing command.

The generation gap is substantial. [ConfigHandler](../firmware/src/config/config_handler.cpp) reads `node_generation`, but config validation checks configuration version and contents—not generation freshness. Camera commands compare against the configured generation; config commands can establish or replace that generation. After erasure, an old queued config can be newer than local version zero. With preserved NVS, the node can still hold G1 while the hub has advanced to G2.

**Recommended design:**

- Add a dedicated OTA journal containing generation, command ID, immutable request identity, phase, source/destination slots, original boot ID and recoverable outcome events.
- Persist and verify acceptance before acknowledging acceptance or erasing an app slot.
- Reject the same command ID with different parameters.
- Reconcile interrupted transactions before accepting another command.
- Keep terminal replay information; define a safe retirement rule. A single “last command” is insufficient.
- Add fresh hub authorization for generation establishment/re-establishment and OTA admission, bound to a node-generated nonce and the particular operation. Never learn the current generation from the OTA command itself.
- If journal retention is bounded, use fresh operation authorization or an agreed monotonic command sequence to prevent evicted commands executing again.

That handshake is a **hub/firmware protocol addition**, not existing H3-B functionality. Its freshness/revocation boundary needs agreement: an offline node cannot know an instantaneous hub-side generation change.

The current broker uses password authentication without TLS, and the checked-in configuration has no topic ACL. Therefore this proposal initially relies on the contract’s trusted-LAN assumption; a nonce addresses stale replay, not malicious impersonation by an authorized broker client.

## 5. C4 — Running-image identity

`FW_VERSION` is manually defined in [config.h](../firmware/include/config.h). [build_meta.py](../firmware/scripts/build_meta.py) injects the Git short hash, with fallback/dirty labels. [export_release.py](../firmware/scripts/export_release.py) computes complete-file SHA-256 and size from the linked binary and exports the manifest.

These are different identities:

| Identity | What it establishes |
|---|---|
| Version/build labels | Application-reported build metadata |
| Application descriptor ELF hash | Framework/toolchain metadata; not the downloaded `.bin` hash |
| ESP appended image digest | Digest of the image preceding that digest |
| H3-B artifact SHA-256 | Digest of the complete served `.bin` |

This difference is observable in the shipped artifact:

- H3-B artifact hash begins `a937489a…`.
- The verified appended ESP image digest begins `a0d4afbc…`.

`esp_partition_get_sha256()` must not be assumed to return H3-B’s hash. For an app with an appended digest, IDF returns that verified image digest. [IDF digest implementation](https://raw.githubusercontent.com/espressif/esp-idf/v4.4.7/components/bootloader_support/src/bootloader_common.c)

Recommend hashing every downloaded artifact byte, verifying the written partition over the same exact length, and recording `{slot, artifact_size, artifact_sha256}` durably. On reboot, obtain the **running** partition and rehash that byte range before reporting the installed artifact. Define canonical image length/trailer handling and a factory-provisioned baseline identity.

Keep `fw_version` and `fw_build_hash` sourced from the running firmware—not copied from command metadata.

H3-B currently allows `app_sha256` in installed/confirmed events but does **not** compare it in its success identity predicate. Strengthening hub success to require artifact identity therefore needs an explicit contract/test change.

## 6. C6 — Memory and network feasibility

Streaming is feasible at the framework level without buffering the whole application. An appropriate implementation can use a fixed-size buffer, incremental SHA-256 and OTA writes. ESP-IDF exposes HTTP streaming operations; its convenience `perform()` call blocks the calling task. [HTTP client documentation](https://docs.espressif.com/projects/esp-idf/en/v4.4.7/esp32/api-reference/protocols/esp_http_client.html)

Current NodeGarden has HTTP **servers** for the captive portal and camera, but no OTA HTTP client or TLS verification setup.

Relevant constraints:

- Non-PSRAM DevKits must remain supported.
- The offline measurement buffer holds up to 150 payloads, documented as roughly 40–60 KiB.
- Camera operation uses a PSRAM framebuffer and cached JPEG; cache allocation can fall back to internal heap.
- MQTT needs frequent servicing; its keepalive is 30 seconds.
- Runtime diagnostics expose free/minimum heap, but no measured OTA heap margin or largest-free-block evidence exists.
- Upstream Arduino 2.0.17 uses internal-memory TLS allocation and a 16 KiB TLS content-buffer setting; HTTPS overhead is much larger than the application’s download buffer. Its HTTPS-OTA configuration does not enable plain HTTP. Prefer a deliberately controlled HTTP-client plus OTA-API path for the current HTTP contract. [Upstream SDK configuration](https://raw.githubusercontent.com/espressif/arduino-esp32/2.0.17/tools/sdk/esp32/sdkconfig)

Use bounded work outside the MQTT callback. Either preserve cooperative loop progress or use a dedicated worker with events marshalled back to the MQTT owner. Camera coexistence needs policy: H3-B currently allows camera capture during OTA.

HTTPS would additionally require trusted certificates, hostname validation, clock/bootstrap policy and measured handshake headroom. None is implemented. Numeric RAM suitability remains a bench question.

## 7. H3-B gap matrix

The current [OTA contract](OTA_IMPLEMENTATION_CONTRACT.md) and [operations implementation](../hub/nodegarden/ota/operations.py) were treated as authoritative over older descriptive sections.

| Requirement | Current firmware readiness | Required work |
|---|---|---|
| `command_id` | Parsed; empty IDs ignored | Strict OTA envelope validation and durable deduplication |
| Persistent deduplication | Camera-only, single-record precedent | OTA journal, replay retention and corruption policy |
| `node_generation` | Persisted in config; no freshness handshake | Authoritative refresh and stale-command rejection |
| Target/compatibility | Runtime board profiles; no OTA validation | Check target, image chip/revision, slot bounds and supported image format |
| Immutable SHA URL | Hub generates it | Validate command URL/path and download that artifact only |
| Streaming SHA-256 | No NodeGarden implementation | Incremental hash over exact artifact length |
| Inactive-slot writes | Suitable partition layout | OTA API adapter and write guards |
| Partial/interrupted transfer | None | Bounded retries/abort and durable restart reconciliation |
| Boot selection/reboot | Generic restart exists | Verified selection transaction and recoverable event ordering |
| `boot_id` | Camera has its own 32-bit capture scope | Node-wide boot identity suitable for OTA correlation |
| `uptime_s` | Relative time helper exists, field absent | Monotonic boot uptime; avoid `millis()` rollover |
| `img_state` | Absent | Actual OTA-state query and mapping |
| `reset_reason` | Logged locally | Structured reporting |
| Installed image identity | Version/build labels only | Exact running-artifact verification |
| Mark-valid | No application-controlled validation | Defer Arduino confirmation, run health policy, check API result |
| Automatic rollback | Unqualified bootloader | Prove configuration and physical recovery |
| `ota_protocol: 1` | Absent; hub capability gate always false | Advertise/store current-generation capability only when prerequisites hold |
| Progress/failure/rollback events | None | OTA event serializer, durable outbox and replay |
| Post-confirmation health | No required boot fields | Scheduled evidence reaching an accepted hub ingestion path |

Actual OTA events use:

```text
{cmd:"ota", command_id, node_generation, status, ...detail}
```

Supported statuses are `accepted`/`started`, `progress`, `rejected`, `already_current`, `failed`, `installed`, `confirmed`, and `rolled_back`.

Important integration constraints:

- `installed` carries the **pre-install boot ID**.
- `confirmed` requires a different boot ID, matching running labels and `img_state:"valid"`.
- Success additionally needs two increasing-uptime health observations, each meeting the 60-second thresholds within the 10-minute window.
- Progress currently carries `bytes`/`total`; the hub does not persist progress or expose a percentage.
- Broker PUBACK is not confirmation that the hub committed an event. The firmware currently only logs PUBACK.
- `/runtime_status` is edge-triggered and its dedicated handler does not feed OTA health verification. Adding fields there alone is insufficient. A periodic `/status` health message using the existing health path, or an explicitly extended runtime-status handler, is needed—particularly for camera-only nodes.
- H3-B requires installed evidence before accepting confirmation/rollback. Losing that event across reboot needs durable replay.
- The 24-hour dispatch TTL is not carried in the command. Firmware cannot independently enforce that deadline from the existing payload.

## 8. C5 — Failure recovery

No application OTA exists today, so these are required behaviors for F1, not qualified guarantees.

| Interruption point | Required local recovery | Reporting consequence |
|---|---|---|
| Before durable acceptance | No flash operation | Redelivery can be evaluated normally |
| During download/inactive-slot write | Continue booting the previous app; discard or explicitly reconcile incomplete work | Report pre-switch failure only when established |
| After verification, before boot selection | Previous selection remains | Do not claim installation from downloaded bytes alone |
| During OTA metadata update | Recover through valid metadata records | Inspect boot/partition state; do not infer success from the journal alone |
| After selection, before reboot/event delivery | Candidate may boot on the next reset | Recover and replay original installed evidence |
| First candidate boot, before mark-valid | Reset should cause rollback with qualified rollback configuration | Previous image must recover the journal and report rollback |
| Candidate hangs | A watchdog/deadline must force reset | Without reset, pending verification can remain indefinitely |
| During mark-valid | Inspect actual persisted image state on recovery | Never manufacture `valid` from intended action |
| After mark-valid | Later faults are outside automatic trial rollback | Hub may report unknown; manual recovery may be necessary |
| During rollback | Recover a valid prior image/selection | Reconcile candidate state and journal before claiming rollback |
| NVS lost/corrupted | Disable new OTA until identity is re-established | Lost history is not evidence that a command never ran |

IDF’s OTA metadata uses two sectors, and its bootloader changes an unconfirmed pending image to an aborted state on a subsequent boot. These mechanisms support the design, but do not replace power-cut testing of this exact bundle. [OTA metadata documentation](https://docs.espressif.com/projects/esp-idf/en/v4.4.7/esp32/api-reference/system/ota.html), [bootloader implementation](https://raw.githubusercontent.com/espressif/esp-idf/v4.4.7/components/bootloader_support/src/bootloader_utility.c)

Two architectural requirements follow:

- **Both images need compatible recovery logic.** The previous image reports rollback; the new image cannot report it after being rejected.
- **Application rollback does not roll back NVS.** Trial firmware must preserve data/schema compatibility with the previous application. Irreversible migrations cannot occur casually during pending verification.

## 9. Recommended implementation sequence

Keep production gates closed throughout development. Introduce the first OTA-capable baseline by USB on separate bench hardware; current fleet firmware cannot receive its initial OTA implementation over OTA.

| Phase | Files/modules likely to change | Dependencies | Software tests | Hardware/failure tests | Acceptance |
|---|---|---|---|---|---|
| **F1-A: reproducible build and boot prerequisites** | `firmware/platformio.ini`; build/export scripts; new startup validation module; boot bundle only if necessary | Exact framework pin, bootloader provenance, partition/NVS budget | Parse/compare manifests and partitions; image-size bounds; compile/link OTA APIs and startup override | Confirm both slots; demonstrate pending state, withheld confirmation and rollback; cold reset/power cuts | Exact build identified; candidate fits; no early automatic validation; rollback demonstrated |
| **F1-B: generation, command journal and capability** | `config_handler.cpp`; new `core/node_lifecycle.*`, `storage/ota_journal.*`, OTA protocol modules; MQTT wrapper; hub lifecycle/discovery/capability integration | Agreed freshness handshake, journal format/retention and bootstrap policy | Duplicate/conflicting IDs; stale G1 after G2; corrupt/full NVS; interruption at every journal boundary; capability fail-closed tests | USB reinstall with queued old config/OTA; preserved-NVS reconnect; power loss during acceptance | No erase before durable authorization; no stale/replayed installation; capability bound to current prerequisites |
| **F1-C: bounded download and inactive-slot writer** | New OTA downloader/writer/hash modules; main-loop integration; camera resource coordination | F1-A/B; URL policy; explicit retry/resume decision | Short/long bodies, wrong hash, malformed/wrong-chip images, redirects, timeouts, 404/500, slot overflow, write errors; real H1/H3-A endpoint integration | Non-PSRAM board and ESP32-CAM; MQTT responsiveness; low-memory and Wi-Fi interruption; power loss during erase/write | Exact bytes verified; running slot/NVS unchanged on failure; bounded RAM and time |
| **F1-D: activation, validation and durable outcomes** | Startup validation; OTA journal/outbox; diagnostics, payload and status modules; hub event/health tests and agreed SHA checks | Shared journal understood by old/new images; defined health and event-receipt policy | Every reboot boundary; lost/duplicate/reordered installed/confirmed events; identity mismatch; already-current; failure versus unknown semantics | Non-confirming image, early crash, hang/watchdog, lost MQTT, mark-valid interruption, rollback reporting | New boot proves running identity; valid only after health checks; fallback reports correlated outcome |
| **F1-E: physical qualification** | Dedicated OTA bench harness and evidence outside protected qualification paths | Frozen candidate/bundle, separate hub and boards, approved bench execution | Run firmware and hub integration suites together with real broker restart/queue scenarios | Both slot directions; repeated power cuts at all phases; each supported board profile; camera load; USB recovery | Repeatable success and recovery with captured hashes, states, generations and heap measurements; no false success |

For F1-C, initially omitting cross-reboot Range resume is reasonable. Restarting a transfer or terminating a pre-switch attempt is simpler to qualify than persisting offsets and hash state. The decision must preserve command deduplication and remain explicit.

For F1-D, agree whether `app_sha256` becomes mandatory evidence. Leaving it optional preserves H3-B’s current label-based success semantics; requiring it better satisfies the stated artifact-identity objective.

## 10. Hard blockers and questions remaining

1. **Exact bootloader configuration:** does the checked-in `3d234a…` binary implement pending verification and automatic rollback? Upstream defaults are insufficient proof.
2. **Actual installed fleet state:** do deployed boards contain this partition table and bootloader, or older bundles?
3. **Candidate size and RAM:** what does a pinned build of HEAD plus F1 measure, including HTTPS if selected?
4. **NVS budget:** how much space remains with maximum supported config/calibration data and the proposed journal?
5. **Generation authority:** what fresh exchange establishes the current generation after erase, reconnect or hub lifecycle change?
6. **Replay retirement:** how are old command IDs prevented from executing after journal eviction?
7. **Event recovery:** how does the node learn that the hub committed installed/terminal evidence, or safely replay it until reconciliation?
8. **Validation policy:** which local checks are mandatory, how long may MQTT be unavailable, and what watchdog guarantees reset?
9. **Image identity contract:** will hub verification enforce the complete-artifact SHA and canonical size?
10. **Compatibility:** what persistent schema changes remain readable by the rollback image?
11. **Physical behavior:** power-cut recovery, flash geometry, chip revisions/eFuses, camera contention and real broker queue ordering remain untested.
12. **Transport policy:** retain explicitly trusted-LAN HTTP/MQTT for Alpha, or implement and qualify TLS provisioning.

The contract still contains “uncommitted” descriptions of H3-B and historical sections that predate its current event model. Those are documentation drift at the audited commit; no corrections were made. Existing H3-B storage-race follow-ups and qualification limits remain open.

The audit stops here for architecture review. No F1 implementation has begun.
