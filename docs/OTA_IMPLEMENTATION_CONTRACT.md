# OTA implementation contract — Closed Alpha

Status: **DRAFT.** It records the intended design. It records delivered
features only where it names their evidence (§2.2 H1, §2.3 H3-A, §2.4 H3-B).
Branch: `feature/alpha-ota`, base `0c669a548da8dd2d2c86c855aa19f76aef80ca89`.
Written: 2026-10-28. Updated: 2026-10-29 (H3-A artifact storage, §2.3);
2026-10-30 (H3-B persistent OTA operations, §2.4 — implemented on the
branch); 2026-10-31 (H3-B corrections for the preliminary independent
review's findings D1–D7, §2.4.13; then the correction of the one finding of
the final independent review, §2.4.14; then the acceptance review's
documentation corrections); 2026-11-01 (status wording, after the F1-A1
final review). H3-B is **committed locally** (`c30b7ef`, `e566e25`; §2.4). The final
independent review (2026-10-31) returned BLOCK; after its finding was
corrected, the independent acceptance review (2026-10-31) returned **ACCEPT
WITH FOLLOW-UPS for a local implementation commit** (§2.4.12). This
authorizes no OTA activation, deployment or flashing.

This contract governs the work that makes manual over-the-air (OTA) firmware
updates real for the Closed Alpha. It separates three kinds of statement:

* what the code does **today**;
* what is **planned**;
* what is still an **open decision** (§14).

Nothing in this document claims a feature works unless it names the evidence.

Related contracts, which this document does not override:
`docs/FIRMWARE_ALPHA_CONTRACT.md` §15,
`docs/RELEASE_SECURITY_CONTRACT.md`,
`docs/api_endpoints.md` ("OTA — /api/ota"),
`docs/frontend/NODE_DETAIL_CONTRACT.md`,
`docs/ARCHITECTURE_HAPPY_PATH.md`.

Where those documents describe OTA behaviour that does not exist yet, this
contract is the authority for what OTA work may claim. Examples are the 20 %
battery gate and the "automatic rollback" in ARCHITECTURE_HAPPY_PATH.

---

## 1. Goal and non-goals

**Goal.** An operator on the local hub selects one node and installs one
specific firmware artifact on it. The node does the following:

1. downloads that exact artifact;
2. writes it to its inactive OTA slot;
3. verifies it;
4. reboots into it;
5. confirms a healthy boot.

If the new firmware cannot boot or confirm, the node falls back to the
previous slot without human intervention. The hub reports every step honestly.

**Non-goals for the Closed Alpha:**

* No automatic rollout, staged rollout, scheduling or auto-update. Every OTA
  starts with an explicit operator action.
* No cloud dependency. Artifacts, commands and status stay on the local hub
  and LAN. No vendor or cloud update server is contacted.
* No hub-initiated fleet rollback, meaning "push the old version to many
  nodes". If a deliberate downgrade is wanted, it is just another manual OTA of
  an older artifact. Whether that is allowed at all is an open decision (O-6).
* No bootloader, partition-table or NVS updates over the air. OTA replaces the
  application image only (`docs/api_endpoints.md`, "Factory flash vs OTA
  artifacts").
* No changes to the WLAN / D4.5.2 / D5.4.2 qualification line (§13).

---

## 2. Current state (verified in this worktree on 2026-10-28)

### 2.1 Committed baseline (`0c669a5`, identical in `main` for these paths)

Local `main` (`1b519d6`) is 49 commits ahead of the base. None of those commits
touch `hub/nodegarden`, `frontend` or `firmware`.

| Area | Current behaviour | Reference |
|---|---|---|
| OTA status | Every node reports `ota_eligible: false` with reason `firmware_not_supported`. | `hub/nodegarden/ota/api.py:90` |
| OTA trigger | `POST /api/ota/update` rejects every node with `firmware_not_supported` or `node_not_found`. It creates no command. | `hub/nodegarden/ota/api.py:246` |
| Command delivery | `ota` is not in `FIRMWARE_SUPPORTED_COMMANDS`. Any pending or sent `ota` row is failed with `firmware_not_supported`. | `hub/nodegarden/commands/service.py:32`, `hub/nodegarden/commands/delivery.py:208` |
| OTA payload | The payload is built from the **current** manifest each time it is delivered. It carries `{cmd, target_version, url=…/api/ota/firmware.bin, checksum}` plus `command_id` and `node_generation`. The code is reachable only if `ota` becomes supported. | `hub/nodegarden/commands/delivery.py:332-367` |
| Ack handling | Accepted statuses are `applied`, `rejected`, `started`, `already_current` and `captured`. Every status except `rejected` maps to `completed` (terminal). A repeated terminal ack is idempotent. | `hub/nodegarden/commands/ack_handler.py:133,162,183` |
| Generation | `node_commands.generation_id` holds the node's **registration** generation. It is not a firmware identity. Acks with a stale or missing generation are dropped for strict registrations. | `hub/nodegarden/lifecycle.py` `accepts_generation`, `hub/nodegarden/commands/delivery.py:175` |
| TTL | `ota` has no entry in `COMMAND_TTL_SECONDS`. The ack timeout is 30 s, with backoff `(5, 15, 30, 60, 300)`. | `hub/nodegarden/commands/service.py:14-30` |
| Priority | `ota` is delivered last (priority 9). | `hub/nodegarden/commands/delivery.py:49` |
| Artifact store (base) | Single mutable `/data/firmware/firmware.bin` plus `manifest.json`. Upload replaces both. There is no history. | `git show 0c669a5:hub/nodegarden/ota/firmware_store.py` |
| Download URL | Plain HTTP (`hub_base_url` defaults to `http://nodegarden.local:8000`). The URL is not addressed by artifact. | `hub/nodegarden/config.py:38` |
| Hub HTTP auth | None on `/api/ota/*`. | `hub/nodegarden/main.py`, `hub/nodegarden/ota/api.py` |
| MQTT | `allow_anonymous false` with a password file. Plain listener on 1883 with no TLS. | `config/mosquitto/mosquitto.conf` |
| Node action | `ota_update` resolves to the `firmware_missing` availability. | `hub/nodegarden/node_detail/actions.py:120` |
| Frontend | There is no OTA page; FirmwarePage says updates are done by USB reinstall. NodeInfoTab `OtaEvidence` shows an update button only if `actions.ota_update` is `immediate` or `queued_until_contact`, which it currently never is. | `frontend/src/features/firmware/FirmwarePage.tsx:17-30`, `frontend/src/features/nodes/NodeInfoTab.tsx:381` |
| Firmware | It has no OTA handler, HTTP client, `Update`/`esp_ota_*`, SHA-256 or rollback code. It handles the commands `config`, `calibrate*` and `camera_capture`. It reports `fw_version` and `fw_build_hash`. | `firmware/src/config/config_handler.cpp`, `firmware/src/runtime/payload.cpp:49-50` |
| Firmware identity | `FW_VERSION "0.1.0"` is set by hand. `FW_BUILD_HASH` is the git short hash, with `-dirty` appended for an unclean tree. | `firmware/include/config.h:8`, `firmware/scripts/build_meta.py` |
| Partitions | `otadata`, `app0` (ota_0, 0x10000) and `app1` (ota_1, 0x150000). Each app slot is 0x140000 (1,310,720 B). | `firmware/partitions.csv` |
| Toolchain | `platform = espressif32` and `framework = arduino`, with **no version pin**. | `firmware/platformio.ini:20-22` |
| Battery | The firmware does not report battery level (`payload.h` says the battery fields are zeroed for now). The hub stores `battery_percent` if one is ever sent. | `firmware/src/runtime/payload.h`, `hub/nodegarden/ingestion/sqlite_writer.py:225` |

### 2.2 H1 work on this branch (written 2026-09-14, qualified 2026-10-28)

* **Changed:**
  * `hub/nodegarden/ota/api.py`
  * `hub/nodegarden/ota/firmware_store.py`
  * `hub/tests/test_ota_firmware_download.py` (new)
* **Store:** artifacts move into immutable generation directories, published
  atomically through `current.json`.
  * Generation ids are **random** (`secrets.token_hex(16)`, `firmware_store.py:600`), not SHA-256.
  * Only the current generation plus one grace generation are kept (`firmware_store.py:650`).
  * The legacy flat layout is read but no longer written.
* **Download:** `/api/ota/firmware.bin` serves the **current** generation through a held file descriptor.
  * The hub parses single Range headers itself, answering 206 or 416.
  * The ETag comes from the generation.
* **Defects fixed during qualification (2026-10-28):**
  * **D1.** The Range parser used `str.isdigit()`.
    * Superscript digits and positions longer than Python's integer-string limit produced HTTP 500.
    * Non-ASCII digits were accepted as positions.
    * Now only ASCII digits count; anything else is an ignorable Range and gets 200.
  * **D2.** `If-Range` was ignored, so a resume across a publication got a 206 tail of the new artifact.
    * The Range is now applied only when `If-Range` strongly matches the ETag; otherwise the response is 200 with the whole artifact.
  * **D3.** `version` / `build_hash` that are not Latin-1 were accepted at upload, after which every download returned 500.
  * **D4.** CR/LF in those fields broke every download.
    * For D3 and D4, `store()` now accepts only 1–128 printable ASCII characters without spaces.
  * D1 and D2 were introduced by H1. D3 and D4 predate H1, in the base download headers.
* **Tests:** `cd hub && python -m pytest -p no:cacheprovider tests/test_ota_firmware_download.py`
  gives **97 passed, 0 skipped, 0 failed**.
  * That is 77 existing tests and 20 new regression tests for D1–D4.
  * Run under Python 3.13.5 in an isolated temporary venv. The versions came from the recorded I3-A freeze: fastapi 0.143.0, starlette 1.7.0, uvicorn 0.54.0, pydantic 2.14.1, pytest 8.3.5.
  * HTTP routes (200/206/416/ETag/If-Range) were executed over a real loopback Uvicorn server.
  * **Red/green control:** against a copy with the fixes removed, 18 of the 20 new tests fail. The remaining 2 are positive controls.
  * **Adjacent suites** (flash, fleet, release, NVS, MQTT; 10 files) were run on the base `0c669a5` and on H1. Both runs give the identical failure set, 10 failures and 4 errors, all environmental (no `mosquitto_passwd`, no NVS generator).
  * **CI under Python 3.12 is not yet confirmed.**
* **Still open:** H3 (artifact binding, addressing, retention), authentication (O-2) and firmware rollback (F1, V-1).
  H3 is now split: H3-A (storage and addressing) is delivered (§2.3); H3-B
  (job binding, retention reporting, OTA phases) is implemented but not yet
  committed or reviewed (§2.4).

### 2.3 H3-A artifact storage on this branch (qualified 2026-10-29)

H3-A is hub-side storage only. It creates no OTA job, enables no OTA command,
and changes nothing on the node. Every node stays `ota_eligible: false` with
`firmware_not_supported`, and `POST /api/ota/update` still creates no command.

* **Changed:**
  * `hub/nodegarden/ota/firmware_store.py`, `hub/nodegarden/ota/api.py`
  * `hub/nodegarden/flash/api.py`, `hub/nodegarden/flash/plan.py`,
    `hub/nodegarden/flash/release.py`, `hub/nodegarden/main.py`
  * tests: `test_ota_artifact_store.py`, `test_ota_artifact_store_remediation.py`,
    `test_ota_artifact_store_blockers.py` (new), `firmware_store_double.py`,
    `test_ota_firmware_download.py` (two H1 assertions made stricter for the
    staged generation manifest, see below)

#### 2.3.1 Immutable SHA-256 artifacts and atomic publication

* Every published firmware is stored as
  `/data/firmware/artifacts/<sha256>/{firmware.bin,manifest.json}`. The name is
  the SHA-256 the hub computed over the received bytes. Files are mode `0444`.
* An artifact is built in an `.incoming-*` staging directory, made durable, and
  named by one rename. A crash leaves either nothing or a whole artifact.
  Artifacts are never rewritten and never deleted (retention is H3-B, O-5).
* Publication is unchanged from H1: a generation directory and the atomic
  rename of `current.json`. The generation manifest is written under
  `.manifest.json.tmp` and renamed into place once complete, so a power cut
  cannot leave a torn record.
* Identity is bound once, at first publication:
  * the same bytes under another `(version, build_hash)`, or with another
    changelog → `409 firmware_identity_conflict`;
  * the same `(version, build_hash)` with other bytes → `409`;
  * re-uploading an older artifact republishes exactly it;
  * re-uploading the current firmware → `422` "already current" (but see
    §2.3.6).
* Generations remain a publication mechanism (current plus one grace). A
  generation or a pre-H1 flat pair is removed only when an artifact provably
  holds the same record and byte-identical, intact, durable bytes (SHA-256,
  size and identity checked). When in doubt, nothing is deleted.
* At startup `migrate()` copies every earlier generation and the legacy flat
  pair into the artifact layout, before release seeding runs.

#### 2.3.2 Identity reservation and conflict quarantine

* Every readable record reserves its `(sha256, version/build_hash, changelog)`,
  even when its own bytes are missing or damaged. An upload contradicting any
  reservation is refused with `409`.
* Records that contradict each other are quarantined, not merged: neither is
  adopted, deleted, served, flashed or bound to an upload. Unrelated firmware
  keeps working.
* A damaged artifact directory cannot be replaced by an upload
  (`500 firmware_integrity_failed`); an operator has to resolve it.

#### 2.3.3 Store states (`artifact_store.state` in `GET /api/ota`)

| State | Meaning | Effect |
|---|---|---|
| `not_run` | No scan yet in this process. | The first gated read runs the scan. |
| `ok` | The last scan of the stored **records** completed without contradictions. | Normal operation. |
| `degraded` | Contradicting records were found and are listed in `conflicts`. | Only the firmware involved is refused (`409 firmware_identity_conflict`). |
| `failed` | The scan could not complete, or found a record it cannot interpret (invalid JSON or UTF-8, wrong shape or field types). | **All** firmware hand-out and upload is refused (`503 firmware_store_unverified`). A gated read rescans after 30 s. The rest of the hub keeps starting and running. |

**`ok` is not a binary integrity scrub.** The scan reads and cross-checks
records; it does not hash every stored binary. Byte integrity is checked when
firmware is handed out (§2.3.4).

#### 2.3.4 Immutable downloads and integrity verification at hand-out

* `GET /api/ota/artifacts/<sha256>.bin` serves one artifact by its hash. A
  later upload or a change of "current" does not affect it, so a download and
  every Range resume of it return the same bytes. `/api/ota/firmware.bin`
  remains the "current" alias. Both use the H1 Range, If-Range and 416 rules.
* Every hand-out opens the file, verifies size and SHA-256 through the open
  descriptor, and only then serves it. A mismatch is refused with
  `500 firmware_integrity_failed` and is never served.
* The same gate (scan state, contradiction check, byte verification) applies
  to OTA HTTP, the USB flash plan (`read_for_flash`, the plan carries the
  verified bytes to every executor), the download package, Web Serial
  (`/api/flash/targets/<target>/artifacts/application`) and
  `/api/flash/firmware`. Every flash route, a USB reinstall for recovery
  included, builds the same plan, so a damaged or disputed firmware is refused
  before anything is erased.

#### 2.3.5 Fail-closed behaviour, empty versus damaged store

* A current firmware that cannot be interpreted (unreadable or undecodable
  pointer or manifest, missing mandatory field, wrong field type) is refused
  explicitly on every hand-out path (`500 firmware_integrity_failed`, or `503`
  once a rescan has closed the store). A malformed pointer does not fall back
  to an older legacy pair.
* An **empty** store (nothing ever published) and a **damaged** store
  (something published but unusable) are distinct. The bundled release seeds
  an empty store only; it never replaces damaged firmware, and an integrity
  refusal during seeding is logged without changing anything on disk.
  Startup continues in every case.
* Mandatory record fields: `sha256`, `version`, `build_hash`. `file_size`,
  `uploaded_at` and `changelog` **may be null or absent** in historical
  records and are reported as `null`.

#### 2.3.6 Status: `current_firmware_state`

`GET /api/ota` reports `current_firmware` together with
`current_firmware_state`:

| State | Meaning | `current_firmware` |
|---|---|---|
| `available` | A completed scan (`ok` or `degraded`), a record of the documented shape, and firmware no contradiction involves. | The six metadata fields, typed; optional ones may be `null`. |
| `absent` | Nothing was ever published. | `null` |
| `unavailable` | Something is published, but the hub cannot vouch for it: damaged or missing files, malformed or undecodable metadata, contested firmware, or a scan that did not complete. | `null` |

**`available` describes interpretable, uncontested metadata after a completed
scan. It is not a verdict on the firmware bytes.** A current binary corrupted
on disk can show `available` with store state `ok` while every download and
flash of it is refused (§2.3.4). Node status in the response is reported
unchanged whatever the firmware state; `is_current` is `false` for every node
while no firmware is `available`.

#### 2.3.7 Recovery after an uncertain publication

* If a fsync after the pointer switch fails, the firmware is visible but its
  durability is unconfirmed. The upload answers
  `500 firmware_publication_uncertain` and nothing is pruned.
* Re-uploading the same firmware re-confirms the whole chain (generation
  files and directories, the artifact, and a **rewritten** pointer) before it
  answers `422` "already current". This works after a restart too. While the
  storage still fails, it answers `500 firmware_publication_uncertain` again.
* Re-uploading over a damaged current copy publishes a fresh generation from
  the verified upload; the damaged one is kept.
* The uncertain state itself is not persisted. After a restart the status does
  not show it; recovery is the re-upload above or the next publication.

#### 2.3.8 Crash durability: what is shown and what is not

Shown by tests with fault injection on real temporary Linux files:

* order: file fsync → directory fsync → parent directory fsync → rename →
  directory fsync; the pointer is renamed only after everything it names is
  durable;
* every publication reconfirms the names from the store root up to its
  filesystem's mount point, created now or earlier, so an existing directory
  is never taken as durably named;
* a reused artifact is confirmed durable before anything points at it;
* `EINVAL`/`ENOTSUP` from a directory fsync count as **not durable**: a
  failure before the switch fails the upload; one after it is reported
  uncertain;
* a fsync failure is never retried as proof; the pointer is rewritten instead.

**Not shown:** physical power-loss resilience. No power-cut test on real
storage has been run. The guarantees also rely on the filesystem honouring
directory fsync (journalled filesystems such as ext4).

#### 2.3.9 Evidence

* Local, Python 3.13.5, isolated venv (versions as in §2.2), 2026-10-29:
  * OTA and seeding suites (`test_ota_artifact_store*.py`,
    `test_ota_firmware_download.py`, `test_firmware_release_seeding.py`,
    `test_release_security.py`): **318 passed, 0 failed, 2 skipped**, repeated
    5 times with identical results. The 2 skips are pre-existing: no local
    `dev_secrets.h`, and the real PlatformIO build is opt-in.
  * Adjacent flash, fleet, release, NVS, MQTT, recovery and OTA suites:
    598 passed, 10 failed, 37 skipped, 4 errors. The failure set is identical
    to H1 and to H3-A before remediation, and environmental only (no
    `mosquitto_passwd`, no NVS generator).
  * Red/green: the remediation tests failed on the unremediated code (51 of 58
    in round 1, 21 of 23 in round 2; the rest are positive controls). Removing
    each fix individually turned tests red (15 and 11 fix-removal checks).
    These repetitions and fix-removal checks were run by the implementer and
    were not independently re-established.
* Independent review (Codex), three rounds: two BLOCKs (F1–F5, then B1–B4)
  were remediated; the final verdict on 2026-10-29 is **ACCEPT WITH
  FOLLOW-UPS** with no remaining implementation blockers. The reviewer
  independently ran 292 OTA/remediation/blocker/seeding tests, 35 flash and
  firmware consumer tests and 15 Fleet firmware tests (all passed), plus four
  fix-removal checks. Report:
  `~/review-reports/nodegarden-ota-h3a-final-independent-verdict.md`
  (outside the repository).
* Not run: CI under Python 3.12, Docker-based suites, any hardware or
  power-cut test.

#### 2.3.10 Follow-ups from the H3-A review

* **P3, before broader deployment support:** the mount-point boundary uses
  `os.path.ismount()`, which does not recognise same-filesystem bind mounts.
  The reconfirmation then walks further up (to `/`), which is conservative but
  can block publication if an ancestor above the volume is unreadable or
  fails. Either detect bind boundaries from mount information or document the
  supported storage boundary; the mounted storage root itself is treated as
  durably provisioned infrastructure.
* **H3-B:** `POST /api/ota/update` answers `no_firmware` both for an empty and
  for a damaged store. It must distinguish them before OTA execution is
  enabled. **Resolved in H3-B (§2.4.10):** `no_firmware` (nothing published)
  versus `firmware_unavailable` (published, not vouched for).

### 2.4 H3-B persistent OTA operations on this branch (implemented 2026-10-30, corrected 2026-10-31, committed locally as `c30b7ef` + `e566e25`; production gate closed)

H3-B makes an OTA job a durable, evidence-bound record, wires it into the
command delivery, ack handling, startup and telemetry paths, and exposes it
through the API. **It does not enable OTA.** Every node stays ineligible,
`POST /api/ota/update` still creates nothing, and no OTA command reaches a
node (§2.4.1). The node side (F1) is not implemented; every node message in
the tests is synthetic.

* **Changed:** `hub/nodegarden/init/migrations/018_ota_operations.sql` (new),
  `hub/nodegarden/ota/{operations,policy,notifications}.py` (new),
  `hub/nodegarden/ota/api.py`, `hub/nodegarden/ota/firmware_store.py` (one
  added method, `open_artifact_strict`, §2.4.3; the H3-A methods are
  unchanged), `hub/nodegarden/commands/{delivery,ack_handler}.py`,
  `hub/nodegarden/startup.py`, `hub/nodegarden/ingestion/processor.py`,
  `hub/nodegarden/node_detail/actions.py`, `hub/nodegarden/ws/events.py`,
  `hub/nodegarden/main.py`.

#### 2.4.1 Two gates, both closed

An operation can only be created, and an OTA command only be sent, when
**both** hold:

1. the hub-wide gate: `'ota'` is in `FIRMWARE_SUPPORTED_COMMANDS` (it is not,
   and H3-B does not change that list);
2. the node's own capability: the registration reports an OTA protocol it
   implements. No firmware reports one and the hub stores no such fact, so
   `node_reports_ota_capability()` is always false.

A global gate alone never makes a node eligible: current firmware ignores
`cmd:"ota"` without acknowledging it (`config_handler.cpp:157`). The delivery
engine also still fails every active `ota` transport with
`firmware_not_supported` while the global gate is closed.

There is no setting, header or request field that opens either gate. The
routes take the gate from `get_ota_gate()`, which returns the production gate;
tests replace it only through FastAPI `dependency_overrides` on an app they
construct themselves, which the hub's own app never sets (asserted by tests).

#### 2.4.2 Transport versus installation

Each operation (`ota_operations`) owns exactly one `node_commands` row with
`cmd_type='ota'`. That row is **transport only** and keeps every generic rule
(retry, ack timeout, expiry, generation filter, priority 9). In particular a
transport `completed` with `ack_status='started'` means only that the node
answered. The operation carries what transport cannot:

| State | Class | Installation outcome | Meaning |
|---|---|---|---|
| `queued` | active | pending | Nothing sent yet. |
| `dispatched` | active | pending | A dispatch attempt was recorded. The intent is written **before** the publish, so the command may or may not have reached the broker or the node; no answer. |
| `downloading` | active | pending | Node accepted (transport complete); no install reported. |
| `installed` | active | pending | Node reported the image written, verified and selected; no new boot confirmed. |
| `verifying` | active | pending | A new boot confirmed the bound identity; health evidence being collected. |
| `unknown` | **unresolved** | unknown | The hub cannot tell what the node did. No deadline; still blocks the node and retains the artifact. Resolved only by node evidence or the end of the registration. |
| `succeeded` | terminal | installed and verified | §2.4.7 evidence complete. Source `hub_verification` only. |
| `failed` | terminal | not installed | Node-reported failure before the image switch (source `node`), **or** a hub-established pre-dispatch failure (source `hub`, §2.4.3). |
| `rolled_back` | terminal | rolled back | Node-reported: new image rejected at boot, previous image runs. |
| `declined` | terminal | not installed | Node did not attempt it: rejected, or claims to run the target already (a claim, never success). |
| `expired` | terminal | not installed | Never sent; dispatch TTL ended. |
| `cancelled` | terminal | not installed | Never sent; closed by the gate, removal or re-registration. |
| `abandoned` | terminal | **unknown** | Closed administratively (removal, re-registration) **after a possible dispatch**. This does not establish an installation outcome. |

The schema enforces who may set which outcome (`succeeded` only by hub
verification; `failed`/`rolled_back`/`declined` only by the node, except
§2.4.3; `expired` only by the transport; `cancelled` by transport or
lifecycle; `abandoned` by lifecycle or, later, an operator), the transition
table (a trigger mirrored pair by pair by `TRANSITIONS`), that terminal
outcomes and evidence are final, and that bound identity never changes.
These are backstops against any writer, not only the service:

* `expired` and `cancelled` mean "never sent". They need **both** an
  operation without dispatch intent (CHECK) **and** a transport without send
  history — no `last_sent_at`, `delivery_attempts = 0` — (trigger
  `ota_operation_never_sent_guard`), the same "intent or transport history"
  rule the transport and lifecycle triggers apply when they choose `unknown`
  or `abandoned` instead.
* SQLite accepts a CHECK that evaluates to NULL, so every rule is written to
  be false, not NULL, when a value is missing. Confirmation is recorded
  completely (boot, version, build hash, time) or not at all, and only for
  the bound identity; counted health evidence always has its first and last
  hub time and the node's last uptime; `succeeded` needs all of them. The
  numeric health policy stays in Python (§2.4.8).
* Evidence is append-only against `INSERT OR REPLACE` / `REPLACE INTO` too.
  A REPLACE deletes the conflicting row without firing delete triggers while
  `recursive_triggers` is off — SQLite's default and the hub's connection
  setting, left unchanged — so insert triggers refuse any insert that names
  a key an existing event (`event_id`, or operation and `seq`), request or
  operation already holds, with foreign keys on or off.

#### 2.4.3 Hub-origin pre-dispatch failure (W1)

The hub may set `failed` itself only when **all** hold, each enforced by the
schema and by `fail_before_dispatch()`:

* the operation is `queued` and recorded no dispatch intent;
* its transport is still `pending` with no `last_sent_at` and no publish
  attempt (`delivery_attempts = 0`) — trigger `ota_operation_hub_failure_guard`;
* the reason is one of `artifact_missing`, `artifact_integrity_failed`,
  `artifact_contested`, `artifact_mismatch` (a CHECK lists them);
* the event is recorded with source `hub`, event `predispatch_failed` and the
  exact reason, and the transport is closed `failed` with that reason.

The artifact is looked up with `FirmwareStore.open_artifact_strict`, which
keeps three answers apart:

* **proven absent** — the store's artifacts directory is there and the
  artifact's record is not; or the record is there and its binary is not:
  `artifact_missing`. A binary that is not found is not taken as absent at
  once — the store can vanish between reading the record and opening the
  binary — so the store and the record are checked again first. "Proven"
  is this lookup's classification for the supported layout (one store
  volume, immutable artifacts published whole); it is not proof of
  permanent absence across arbitrary external filesystem changes (see the
  limits below);
* **proven damaged or contradicted** — a record that does not describe the
  artifact or does not decode, bytes that do not match it, contested
  records, another identity: `artifact_integrity_failed`,
  `artifact_contested`, `artifact_mismatch`;
* **not answerable now** — any storage error (EIO on the record, the binary
  or while hashing, permissions, an artifacts directory that is not there
  such as an unmounted volume, a store or record that vanished between the
  record read and the binary open) or an incomplete store scan: the
  operation is **held**, not failed, for that delivery attempt. While the
  whole `artifacts` directory stays unavailable it keeps being held and is
  delivered once the store answers again. Should that never happen, the
  dispatch TTL ends it as `expired`, which is true: nothing was sent.

  Limits — temporary storage loss is recovered only partly:

  * I/O errors and an observed unavailable `artifacts` directory hold
    delivery. A missing record while that directory is there is classified
    `artifact_missing`, **including on a later tick after an earlier
    hold**: if only one artifact's directory or record is hidden and stays
    hidden, the first attempt can hold and the next one fail the operation
    permanently, and it does not recover when the artifact returns. A record
    hidden before the lookup fails at once. External temporary removal of an
    artifact's directory or record is therefore **not guaranteed to
    recover**.
  * The availability checks are not atomic: a store that disappears for the
    binary open and is back between the failed open and the availability
    recheck is still classified as absent. No timing bound is claimed for
    this window.
  * The store counts as present when its `artifacts` directory exists,
    which holds for the shipped layout (the volume is mounted at the store's
    base, above `artifacts`). Mounting or externally changing individual
    artifact directories or records is outside that model.

  These are documented follow-ups, not closed findings. They were
  reproduced in the acceptance review (2026-10-31, §2.4.12) by renaming
  directories and files, not by real unmounts or storage faults.

The H3-A lookup `open_artifact` is unchanged: the download routes still answer
404 for an unreadable artifact. Creation uses the strict lookup too, so
`POST /api/ota/update` answers a storage error with `503 artifact_unreadable`,
never `404 artifact_not_found`.

**After any possible send an unconfirmed outcome stays `unknown`; the hub
never claims a failure.** A damaged artifact is then simply not redelivered.

#### 2.4.4 Creation, binding and idempotency

* One `BEGIN IMMEDIATE` transaction writes the transport row, the operation
  and its `created` event, or nothing. Before it, the artifact is opened and
  verified through the H3-A hand-out gate; the size bound is the one read from
  the open descriptor.
* Bound once and immutable (trigger): artifact SHA-256 and size, version,
  build hash, node generation and a **target-policy snapshot** (the node's
  board-profile firmware target against this hub's single store release
  target, `esp32`). The snapshot is a statement about the configured
  contract, **not a verified property of the uploaded binary** — artifact
  manifests carry no hardware target. Compatibility qualification is H2/F1.
* Generation, eligibility and the one-unresolved-operation rule are checked
  again inside the creation transaction, with the same rules the status
  reports.
* Request keys: one key names one request (one artifact, one node set; the
  digest covers both). The same key and parameters return the same operation
  (`replayed`); another node set or artifact is `409 idempotency_conflict`
  for the whole request. Once the target SHA-256 is known, this is checked
  before the artifact is opened, so the answer does not depend on the
  store; a request that omits `artifact_sha256` first resolves the current
  firmware, which can answer `409 no_firmware` or `409
  firmware_unavailable` before any key is looked at. The conflict is also
  reported when another request commits the key between
  the route's lookup and the creation transaction, which detects it. (A
  request that finds another digest under its key has created nothing: the
  stored digest is immutable, so earlier nodes of a batch can only have been
  no-ops.) A replay after the node was re-registered or its target policy
  changed stays a per-node `idempotency_conflict` under 202. Concurrent
  duplicates serialize on SQLite's write lock: one operation, never two.
* Batches: nodes are processed in request order, each in its own
  transaction, and each gets one result (`created`, `replayed`,
  `already_current` — a no-op that creates nothing — or `rejected` with a
  code). Retrying with the same key never duplicates: created nodes replay,
  refused nodes are evaluated again.
* Creation is refused while a conflicting command (§2.4.5) is active, and
  while the node's runtime facts of the **current** generation do not show
  `power_policy = 'wired'` (unknown or battery is ineligible, §7).

#### 2.4.5 Delivery and command coexistence

* The OTA payload is built from the operation alone:
  `{cmd:"ota", artifact_sha256, size, url, target_version, target_build_hash,
  firmware_target, command_id, node_generation}` with
  `url = <hub_base_url>/api/ota/artifacts/<sha256>.bin`. Delivery never reads
  "current" firmware or `/api/ota/firmware.bin`. (`firmware_target` is an
  addition to the §6 envelope.)
* Order before every publish: operation `queued`/`dispatched`; both gates open
  for the node; no other command of the node awaiting its ack; bound artifact
  verifies; **dispatch intent committed** (`mark_dispatch_attempt`); a final
  read-only check that operation, transport and registration are still the
  ones the intent was for; publish. No transaction is held across the publish.
* The dispatch TTL (transport `expires_at`) is enforced at the selection, in
  the intent transaction and in the final check, each against the delivery
  engine's clock at that moment — verifying a large artifact can take long
  enough for the TTL to run out after selection. Expired before the intent:
  nothing is recorded, and the operation ends `expired`. Expired between the
  intent and the final check: not published, but the recorded intent makes
  the outcome `unknown`, never `expired`.
* The final check narrows the window to the publish call itself. It cannot
  close it — SQLite cannot transact with MQTT. A removal, re-registration or
  the TTL's end can land after the check and before or during the publish,
  so a publish can still leave at the very end of the TTL or for a
  registration that has just ended; and the broker and the node's persistent
  session queue a QoS 1 message beyond the hub's reach, possibly delivering
  it later. The TTL is a hub-side dispatch window, not carried in the
  payload. **F1 must therefore reject any command whose `node_generation` is
  not the node's current one**, and must deduplicate by `command_id`.
* Redelivery after an ack timeout reuses the same `command_id`. Once the node
  has accepted, the transport is complete and nothing is redelivered while the
  installation runs.
* While an operation is unresolved (`unknown` included), delivery holds back
  `config`, `calibrate`, `calibrate_save`, `sleep` and `on_demand` (they stay
  pending with their own expiry). Telemetry, `find`, `camera_capture`,
  `image_ack` and `calibrate_abort` are unaffected. The status lists the held
  commands, and the Node Detail `config_push` action reports
  `queued_until_contact` / `ota_unresolved`.

#### 2.4.6 Node events (planned F1 protocol) and correlation

Status-topic messages with `cmd:"ota"` go to the OTA handler, never to the
generic ack path; config, calibration and camera acks are unchanged (golden
payload and ack tests pin them, including the terminal `started`). Events:
`accepted` (alias `started`), `progress`, `rejected`, `already_current`,
`failed`, `installed`, `confirmed`, `rolled_back`.

* Correlation is by `command_id`, node and `node_generation`, **strictly** —
  a missing generation is refused even for a legacy lenient registration —
  and does not depend on the transport row's state, so a late `accepted` after
  an ack timeout still applies.
* Duplicates (`duplicate`), out-of-order events (`out_of_order`) and events
  after a terminal outcome (`ignored_terminal`) never change state. Detail
  fields are whitelisted and typed; stored detail is capped (1 KiB); events
  that change nothing are capped per operation (64); state changes are always
  recorded; `progress` is never stored. The hub has no progress percentage.

#### 2.4.7 Verification evidence and its limits

`succeeded` requires, in this order:

1. `installed` with the pre-install `boot_id`;
2. `confirmed` from a **different** `boot_id`, running the bound
   `fw_version`/`fw_build_hash`, with `img_state = "valid"` (the image marked
   itself valid);
3. two distinct qualifying health observations from telemetry
   (`boot_id`, `uptime_s`, identity, current `node_generation`): the confirmed
   boot, the bound identity, at least 60 s after confirmation by hub time and
   at least 60 s of node uptime, inside the 10-minute window, each with a
   strictly greater `uptime_s` (a replayed message never counts twice; the
   schema enforces it).

A message from the pre-install boot after confirmation is stale and ignored.
Another boot or identity is a contradiction: `unknown`, never success.
`boot_id`, `uptime_s` and `img_state` are **planned F1 fields; no firmware
sends them**, so for today's fleet no telemetry reaches this code.

Limits: this evidence is node-reported. A node that confirms itself and
reports healthy but misbehaves later is not caught (§8). `uptime_s` is the
node's own clock. Metadata-derived status (`current_firmware_state`) says
nothing about byte integrity, which is checked on every hand-out.

#### 2.4.8 Deadlines and restart grace (provisional)

Defined once in `hub/nodegarden/ota/policy.py`; no number in SQL. Approved as
defaults, **not qualified against real nodes**:

| Policy | Value |
|---|---|
| Queued dispatch TTL (transport `expires_at`) | 24 h |
| Download and install (from acceptance) | 15 min |
| Reboot and confirmation (from `installed`) | 10 min |
| Health minimum after confirmation | 60 s |
| Health observation window | 10 min |
| Health observations required | 2 |
| Post-restart grace | 5 min |

* Before any possible send a deadline yields `expired`; after one,
  `unknown`. "Possible send" is the operation's intent **or** the transport's
  own history (`last_sent_at`, `delivery_attempts`).
* After a restart, startup reconciliation applies only what is certain (a
  queued operation never sent expires). For 5 minutes after the delivery
  engine starts, no OTA deadline past a possible send fires, and generic
  transport expiry skips OTA rows; startup no longer expires a `sent` OTA
  transport immediately (it goes back to `pending` like any sent command).

#### 2.4.9 Registration lifecycle

Triggers close unresolved operations of an ending registration: removal
(`node_removed`), reinstall and reassociation (`generation_replaced`). The
result is `cancelled` when nothing was ever sent, `abandoned` otherwise, and
the still-active OTA transport is retired. These triggers only touch OTA rows
and never abort the removal or reinstall they react to. Late events of the old
generation are dropped.

#### 2.4.10 API and status

* `GET /api/ota` — existing fields kept. Added: `current_firmware_integrity`
  (`not_established` when metadata is available — the status never hashes
  bytes — else `not_applicable`), `ota_support` (hub-wide gate), and per node
  `ota_capability` (`capable`, `reason_code`), `ota_eligibility` (`eligible`,
  `reason_codes`) and `held_commands`. `ota_blocked_reason` is the first
  reason (`firmware_not_supported` while the gate is closed). **Changed:**
  `pending_ota` is now projected from `ota_operations` — the node's unresolved
  operation, `unknown` included — keeping `command_id` and `delivery_status`
  (the transport's) and adding state, class, installation outcome,
  explanation and bound identity.
* `GET /api/ota/operations/{operation_id}` — bound identity, target-policy
  snapshot (`verified_property_of_binary: false`), state with class,
  installation outcome and explanation, outcome class and source, a separate
  transport block, timestamps, evidence counters and the latest 50 events
  without their stored detail. Unknown or malformed ids answer 404.
* `GET /api/ota/retention` — §2.4.11.
* `POST /api/ota/update` — accepts optional `artifact_sha256` (default: the
  current firmware, resolved once) and `request_key`. **Changed:** a
  published but unusable current firmware answers `409 firmware_unavailable`
  instead of being treated as present. **Added:** a storage error while
  binding the artifact answers `503 artifact_unreadable` (§2.4.3); a request
  key conflict is `409 idempotency_conflict` wherever it is detected
  (§2.4.4). While the gate is closed, every existing node is rejected with
  `firmware_not_supported` and nothing is written (no transport, operation,
  event or request row).
* WebSocket: `ota_operation_changed` on `commands:{node_id}` and `nodes`,
  emitted from the evidence log (`OtaEventPublisher`), so trigger-driven
  changes are announced too. These are **best-effort refresh notifications,
  not exactly-once or durable delivery**:
  * the publisher's cursor is process-local, with no durable delivered
    marker and no client acknowledgement. A failed broadcast, a disconnected
    client, a crash or a restart can lose a notification; a restarted hub
    deliberately starts after the existing history and repeats none of it;
  * duplicates are possible: two publisher instances over one database both
    emit an event, and each event goes to two channels, so a client
    subscribed to both receives it twice;
  * the HTTP API and the SQLite state behind it are **authoritative**. A
    client treats a notification only as a hint to refetch, and after any
    (re)connection refetches `GET /api/ota` (unresolved operations through
    `pending_ota`) and the detail of the operations it knows. There is no
    operation-history listing: the node's status (`pending_ota`) shows
    unresolved operations only, so an operation that finished while a
    client was disconnected can be found only by an operation id the client
    already knows, until a history or listing endpoint exists (H4).

  Replays and late events emit nothing. The frontend does not consume the
  event yet (H4).

#### 2.4.11 Artifact retention: reporting only

No artifact is deleted, pruned or tombstoned; there is no garbage collection.
`GET /api/ota/retention` lists `retained` artifacts (referenced by an
unresolved operation — any future pruning must keep them), `historical` ones
(referenced only by finished operations) and `missing_retained` (retained but
no longer in the store). Operation and event records are never deleted
(RESTRICT keys and delete triggers), so a finished operation keeps naming the
exact SHA-256 it bound. The pruning policy itself remains O-5.

#### 2.4.12 Evidence and what is not shown

Two sources, kept apart, in the order they happened.

**Independent (Codex), preliminary review of 2026-10-30.** Ran 72 existing
test functions against migrated in-memory databases (all passed) and
targeted probes that established findings D1–D7 (§2.4.13) and the atomic
rollback of creation. It did **not** re-establish the implementer's test or
mutation counts, and found the implementer's mutation qualification at that
time incomplete. Verdict: BLOCK.

**Implementer (Claude), after the D1–D7 corrections, 2026-10-31** — Python
3.13.5, the isolated venv of §2.2:

* H3-B suites, 336 tests (`test_ota_operations.py` 183,
  `test_ota_operations_lifecycle.py` 25, `test_ota_delivery_integration.py`
  73, `test_command_payload_goldens.py` 2, `test_ota_api.py` 53). Together
  with the H1 and H3-A suites (279 tests): **615 passed, 0 failed, 0 skipped,
  repeated 5 times with identical results.** The API tests run over a real
  loopback Uvicorn socket against a migrated SQLite database and a real
  `FirmwareStore`.
* The seven review counterexamples were reproduced against the uncorrected
  code first (all seven confirmed), and fail against the corrected code.
* 50 regression tests were added. 40 fail when their own defect is restored
  exactly; the other 10 pin behaviour that was already right and must stay so
  (for example the lenient H3-A open, the product removal and expiry paths
  after a possible send).
* Concurrency, race and storage-error tests (52) repeated 20 times: all
  passed every time.
* Mutation qualification on scratch copies, re-run in full: **95 valid
  mutations, every pattern matching its target exactly once; 95 turn at
  least one test red.** They are the 68 still-valid B1/W1/B2/B3 mutations
  (four re-pointed to text this round changed), 7 that restore each original
  defect D1–D7 exactly and 20 that remove one sub-guard of a correction. Two
  initially survived: one was a faulty mutation (SQL operator precedence left
  the guard active) and was corrected; the other exposed an untested
  behaviour — a conflicting key is refused before the artifact is opened —
  for which a test was added. The earlier count of "69" was overstated: three
  of the mutations then listed (P4, P7, D22) no longer matched their target,
  so were not catches; they are retired in favour of their replacements.
* Adjacent regression (78 suites, per file): 2583 passed, 11 failed, 4
  errors, 45 skipped. Every failure is in the base's failure set
  (environmental: no NVS generator, no `mosquitto_passwd`, a sandbox loopback
  alias); some base failures (installer port probes, a flaky camera relay
  stress test) passed in this run. Two H3-A in-memory database doubles have
  an `ota_operations` table because the status reads it.
* `test_command_payload_goldens.py` passed with the four pre-H3-B
  integration modules restored from the base (2026-10-30): the golden
  payloads and ack outcomes are the base's.

**Independent (Codex), final review of 2026-10-31.** Verdict: **BLOCK**.
D2–D7 independently confirmed fixed; D1 partially fixed. One confirmed P2
defect: a store that disappears after the artifact's record was read and
before its binary is opened (simulated by renaming the `artifacts`
directory) was read as proven absence — the operation ended `failed /
artifact_missing` and did not recover once the store returned (zero
publishes). Plus three documentation corrections: completed operations are
not rediscoverable through the node's status (§2.4.10); the D1
storage-recovery claim was too broad (§2.4.3, §2.4.13); the conflict check
precedes the artifact only once the target SHA-256 is known (§2.4.4). Its
own runs: the nine OTA suites 615 passed; five adjacent suites 86 passed;
11 independent probes, 10 passed and 1 failed (the defect). It did not
repeat the implementer's repetitions, mutation campaign or baseline
comparison. This verdict stands as given; the correction below was
reviewed separately afterwards (acceptance review, below).

**Implementer (Claude), correction of the final review's finding,
2026-10-31** (§2.4.14), same venv:

* Reproduced first with the real `FirmwareStore` and `DeliveryEngine`:
  Codex's probe (run from an unmodified copy) failed against the
  uncorrected store with `failed artifact_missing`, 0 publishes after
  recovery.
* Five regression cases added (OTA suites now 620 tests; the delivery
  integration suite 78). Against the uncorrected store, 4 fail (store lost
  at binary open: strict lookup and delivery hold-and-recover; record lost
  at binary open: strict lookup and delivery); the fifth, a binary really
  missing from a present store, passes on both — it pins that real absence
  is still `None`. All pass after the correction; Codex's probe file passes
  11 of 11.
* Nine OTA suites: **620 passed, 0 failed, 0 skipped, 5 times.** The
  storage-fault, TTL, crash and concurrency subset (41 tests) passed 20
  times out of 20.
* Mutations: all 98 patterns (95 earlier + 3 new) match their target
  exactly once. The 10 that touch artifact lookup were re-run: 9 turn tests
  red (restoring the defect exactly; dropping the record recheck; the six
  earlier D1 mutations, one re-pointed). One survives: dropping the
  separate store check after a missing binary, because the record lives
  inside the store, so the record check already fails when the store is
  gone. It is an equivalent mutation, not a catch. The other 88 target
  unchanged code; they were pattern-checked, not re-run.
* Adjacent: the five suites Codex ran plus the ten other suites that use the
  firmware store, 15 suites: 322 passed, 10 failed, 4 errors, 34 skipped —
  the same environmental failures as before (no NVS generator, a sandbox
  loopback alias), none new.

**Independent (Codex), acceptance review of 2026-10-31.** Verdict:
**ACCEPT WITH FOLLOW-UPS for a local implementation commit.** It confirmed
the implementation unchanged since the final review except the store
correction and its tests, and that the store's download methods are
unchanged. The original residual D1 blocker is **fixed**: Codex's unmodified
probe now holds and then dispatches once (all 11 original probes pass); the
new regression cases plus that probe give 5 failed, 1 passed against the
previous store and 6 passed against the current one. General recovery from
temporary storage loss is **only partially guaranteed**: its own race probes
(9 passed, 3 failed) reproduced, by renaming real directories and files, a
store that returns before the recheck still read as absent, and an
artifact's directory or record that stays hidden failing the operation on a
later tick without recovering (§2.4.3). It accepted these as bounded
residual limits of a production-disabled implementation under the
whole-store, immutable-artifact layout; they are documented follow-ups, not
closed findings. It recommended a retry of the binary open after the
availability checks as a follow-up (tried only in its scratch copy: 4
passed), not as a precondition. Its own runs: 370 passed (the delivery
integration suite, the H1/H3-A suites, the goldens and its 11 original
probes). It did not repeat the implementer's 5× and 20× repetitions or
mutation runs. D2–D7 remain fixed. This acceptance does **not** authorize
real OTA activation, deployment or hardware flashing; production OTA stays
closed.

**Not shown:** CI under Python 3.12; Docker-based suites; any node-side
behaviour (F1 does not exist; all node messages are synthetic); hardware;
physical power loss or real storage faults (I/O errors are injected);
bootloader rollback (V-1); real MQTT broker behaviour, including QoS 1
queueing across the final pre-publish check (§2.4.5); authentication (O-2) or
provenance (O-1) — OTA must still not be described as secure (§5).

#### 2.4.13 Corrections after the preliminary independent review (2026-10-31)

The preliminary independent review (Codex, 2026-10-30) returned **BLOCK** with
six P2 findings and one P3 finding. Each counterexample was reproduced
against the uncorrected implementation before anything was changed, then
corrected:

| Finding | Defect | Correction |
|---|---|---|
| D1 (P2) | An I/O error while opening the bound artifact read as `None`, i.e. `artifact_missing`, and failed the operation permanently. | `open_artifact_strict` separates proven absence, proven damage and "not now"; storage errors hold delivery and recover (§2.4.3). Creation answers `503 artifact_unreadable`. The final independent review found one case still uncovered — the store lost between the record read and the binary open — corrected in §2.4.14. |
| D2 (P2) | A TTL that ran out while the artifact was verified was not checked again; the command was published after `expires_at`. | TTL checked in the intent transaction and in the final pre-publish check, against the engine's clock (§2.4.5). |
| D3 (P2) | NULL-valued CHECKs admitted `verifying` without a confirmed identity (then `succeeded` via health) and `succeeded` without health timestamps. | Complete-or-nothing confirmation and health evidence, explicit `IS NOT NULL`, `IS` comparisons throughout (§2.4.2). |
| D4 (P2) | `INSERT OR REPLACE` rewrote a recorded event: REPLACE deletes without delete triggers while `recursive_triggers` is off. | Insert-time guards on events, requests and operations (§2.4.2). The connection setting is unchanged. |
| D5 (P2) | A direct write could set `expired`/`cancelled` although the transport showed a send. | Trigger `ota_operation_never_sent_guard` (§2.4.2). |
| D6 (P2) | A request key committed by a concurrent request after the route's lookup became a per-node rejection under 202. | A distinct `OtaRequestKeyConflict` answered as request-level `409` (§2.4.4). |
| D7 (P3) | `dispatched` was explained as "handed to MQTT at least once" although only the intent is recorded. | Wording corrected in the status, the API projection and §2.4.2. |

The review also asked for the WebSocket semantics to be stated (now in
§2.4.10) and for its unfinished evidence to be completed (§2.4.12).

#### 2.4.14 Correction after the final independent review (2026-10-31)

The final independent review (Codex, 2026-10-31) returned **BLOCK** on one
residual D1 case; this section records its correction. The independent
acceptance review (2026-10-31, §2.4.12) found the original blocker fixed
and the general temporary-storage recovery only partly guaranteed; the
remaining storage races are documented follow-ups (§2.4.3).

| Finding | Defect | Correction |
|---|---|---|
| F1 / residual D1 (P2) | After the artifact's record was read, a binary open that found nothing returned `None` ("the record is there, so the store is too"). A store that vanished in between therefore became `failed / artifact_missing`, permanently. | On a binary that is not found, `open_artifact_strict` checks again that the store's `artifacts` directory and this artifact's record are still there; if not, it raises `FirmwareArtifactUnreadable` and delivery holds (§2.4.3). Only a binary missing beside a record that is still there is proven absent. |

Documentation corrected with it: completed-operation discovery needs a
known id (§2.4.10); the conflict check precedes artifact opening once the
target SHA-256 is resolved (§2.4.4); the storage-recovery statement now
names the remaining non-atomic window (§2.4.3).

---

## 3. Firmware target identity

An OTA job targets exactly one artifact, identified by the full tuple:

| Field | Source | Notes |
|---|---|---|
| `version` | `FW_VERSION` | Set by hand. It is a display label and is not unique. |
| `build_hash` | `FW_BUILD_HASH` | A git short hash. Ambiguous on its own, and `-dirty`/`nogit` must not be accepted for release (O-3). |
| `sha256` | Computed by the hub over the exact application bytes | **The artifact identity.** It is a 64-character lowercase hex string. |
| `size` | Byte length | Must fit within the app slot (≤ 1,310,720 B for the current table). |
| `hardware_target` | `target_id` / `chip` in `hub/firmware_targets/esp32/target.json` | Today this is `esp32` / `esp32dev`. An artifact is only offered to nodes of a matching target. |

* **Match rule.** A node counts as "current" for an artifact only when both
  `fw_version` and `fw_build_hash` match. The node does not report a sha256.
  The hub records the sha256 it delivered, so success means the node reports
  the expected `(version, build_hash)` **after** a reboot that the job
  correlates.
* **App descriptor (planned).** The ESP-IDF application descriptor in the
  image carries project version, date and an ELF SHA. Whether the hub parses it
  and cross-checks it against the declared version and `build_hash` at upload
  is open decision O-4.

---

## 4. Immutable, SHA-256-addressed artifacts

Status (2026-10-29): properties 1, 2, 4 (the addressed route), 6 and 7 are
delivered on the hub by H3-A (§2.3). Property 2 differs in one detail: a
re-upload of the bytes that are already current answers `422` "already
current" rather than a silent no-op. Properties 3 and 5 (job binding,
retention by reference) and the use of the addressed URL in the OTA payload
are H3-B: implemented on the branch (§2.4.4, §2.4.5, §2.4.11), accepted
with follow-ups by the independent acceptance review (§2.4.12) and committed
locally (`c30b7ef`, `e566e25`). Retention is **reporting only**; nothing
prunes.

Required properties:

1. **Content addressing.** An uploaded artifact is stored under its sha256,
   for example `/data/firmware/artifacts/<sha256>/firmware.bin` plus
   `manifest.json`. The name is derived by the hub from the bytes it received.
   It is never taken from the client.
2. **Immutability.** An artifact directory is never rewritten after it is
   published. A second upload of identical bytes is a no-op that returns the
   existing artifact. If the same bytes arrive with different metadata, the
   upload is rejected rather than merged (O-4).
3. **Job binding.**
   * An OTA command stores its `artifact_sha256` (and size) when it is
     created, in a column distinct from `generation_id`.
   * Every delivery and redelivery of that command uses exactly that artifact.
   * The payload is never rebuilt from "the current manifest".
   * A later upload, or a change of "current", must not change what an
     in-flight job downloads.
4. **Addressed download.**
   * The node downloads from an artifact-specific URL, for example
     `/api/ota/artifacts/<sha256>.bin`.
   * The legacy `/api/ota/firmware.bin` stays a "current artifact" alias for
     humans and tools. The OTA payload never uses it.
5. **Retention.**
   * An artifact referenced by any non-terminal OTA command must not be
     pruned.
   * Pruning of unreferenced artifacts must be bounded and explicit. The
     policy is open decision O-5.
   * H1's "current + one grace generation" rule does **not** meet this
     requirement and must be replaced or extended.
6. **Resume.**
   * Range requests are answered against the addressed artifact, so a resumed
     download can never splice bytes from two artifacts.
   * The hub keeps answering single-range requests itself, as H1 does.
7. **Legacy and seed.**
   * The existing seeding rule stays: the tracked release seed seeds an empty
     store only (`RELEASE_SECURITY_CONTRACT.md` §8).
   * A seeded or legacy artifact is migrated into the content-addressed layout
     under its computed sha256.

---

## 5. Authentication, authorization and the release trust model

**A matching SHA-256 proves integrity in transit relative to what the hub
asked for. It does not prove origin.** Whoever can upload an artifact or forge
an OTA command chooses the hash.

Facts today:

* There is no HTTP authentication on `/api/ota/*`, so anyone on the LAN who
  can reach the hub can upload and, once enabled, trigger.
* The download runs over plain HTTP.
* MQTT requires a password but has no TLS.
* There is no code signing or signature verification of firmware images.

Closed Alpha rules:

* **R-T1.** The trust anchor for the Alpha is the operator's hub on a trusted
  LAN. This is an explicit assumption of the Alpha and must appear in operator
  documentation. It is not a security property.
* **R-T2.** The node accepts an OTA command only from its authenticated MQTT
  session and topic. It verifies that the downloaded bytes' SHA-256 equals the
  command's `artifact_sha256` **before** marking the new slot bootable.
* **R-T3.** Upload must keep the guarantees of `RELEASE_SECURITY_CONTRACT.md`:
  * no artifact that declares or reveals development secrets;
  * an ESP32 magic byte and image-format validation;
  * the size cap.
  Whether OTA upload also requires a release manifest (`firmware.json` with
  `secret_source: example`) is open decision O-3.
* **R-T4.** Before any distribution beyond a closed, operator-controlled alpha,
  a provenance mechanism is required, for example:
  * ESP-IDF Secure Boot v2 / signed app verification;
  * a hub-side signature check against a release key.
  This contract does not choose one (O-1).
* **R-T5.** Who is allowed to upload and trigger (hub HTTP authorization) is
  open decision O-2. Until it is decided, OTA must not be described as
  "secure", only as "integrity-checked on a trusted LAN".

---

## 6. MQTT command / ack correlation

Hub side implemented by H3-B (§2.4.2, §2.4.5, §2.4.6): the envelope below
plus `firmware_target`, `started`/`accepted` non-terminal for the operation
(the transport is complete), one unresolved operation per node, the planned
event set (O-7, provisional) and phase deadlines (O-8, provisional). The
node side is F1 and does not exist.

* **Envelope (hub → node):**
  `{cmd:"ota", command_id, node_generation, artifact_sha256, size, url, target_version, target_build_hash}`.
  * `command_id` is the only correlation key, as today.
  * `node_generation` is the node's registration generation, as today. It is
    named distinctly from the artifact identity.
* **Node acks:** at minimum, `rejected` (with reason), `started`, and a final
  result.
  * Today `started` is mapped to the terminal `completed`. For OTA this must
    change:
    * `started` is **non-terminal**: the job moves to downloading or
      installing.
    * The job is only `completed` when the node reports the target identity
      after reboot.
  * The exact status set is open decision O-7. It must stay inside the
    `node_commands.ack_status` CHECK constraint, or come with a migration.
* **Generation:** acks with a stale or missing `node_generation` for strict
  registrations are dropped (`accepts_generation`). An OTA job for a node that
  was re-registered is not delivered (`delivery.py:175`) and must be reported
  terminally, not left hanging.
* **Idempotency:**
  * A redelivered command with the same `command_id` must not start a second
    install.
  * If the node already runs the target `(version, build_hash)`, it answers
    `already_current`.
  * If the node is already installing that `command_id`, it re-acks progress.
  * Terminal states are never rewritten by late acks, as today.
* **Concurrency:** at most one non-terminal OTA job per node. A second request
  is rejected with an explicit reason. It does not silently supersede.
* **Ack timeout and redelivery:** the current 30 s ack timeout followed by
  redelivery is wrong for a multi-minute download and reboot. OTA needs its own
  phase deadlines (download, install, post-boot confirmation). An expired job
  is reported as `expired`, or as a dedicated "outcome unknown" state, until
  the node's reported identity resolves it (O-8).

---

## 7. Offline queue and battery limit

Only what existing contracts already cover:

* Connectivity does not block queuing. Delivery happens when the node is
  online (`docs/api_endpoints.md` §OTA eligibility item 7;
  `delivery.py` "Contact, not power policy, is the delivery gate").
* `ota` is delivered after all other queued commands (priority 9).
* The existing contracts specify a battery gate: below 20 % the node rejects
  OTA with `battery_low`, and the hub should not attempt it. See
  `ARCHITECTURE_HAPPY_PATH.md:3525,4483`, `HUB_CONTRACT_EXTRACTION.md:432`
  and `api_endpoints.md:4889,5068`. **The firmware reports no battery value
  today.** Therefore:
  * the hub must treat "battery unknown" on a battery or backup node as
    **not eligible** (fail-closed), never as "assume OK";
  * enabling OTA for battery or backup nodes is out of scope until battery
    telemetry exists (O-9);
  * wired nodes are not battery-gated.
* An OTA TTL does not exist today. It must be defined (O-8). It must not be
  inherited by accident from `config`'s 7-day TTL.

---

## 8. ESP32 update and rollback path (F1)

Planned node sequence:

1. Validate the command: target hardware, size ≤ slot size, sufficient battery
   where applicable, and no other OTA in progress.
2. Select the inactive slot with `esp_ota_get_next_update_partition`.
3. Stream the HTTP download into the slot while computing SHA-256.
   * A Range-resume policy applies (O-10).
   * The download is bounded by the declared size.
4. Compare the hash with `artifact_sha256`. On mismatch, abort; the slot is
   not marked bootable and the running firmware is unaffected.
5. Mark the new slot as the boot slot (`esp_ota_set_boot_partition`), ack the
   install, and reboot.
6. On first boot of the new image (state `ESP_OTA_IMG_PENDING_VERIFY`), run a
   health check, reach MQTT, and report the new identity. Only then mark the
   app valid.
7. If the health check fails or the node resets before confirmation, the
   bootloader boots the previous slot.

**Verify before relying on it (open item V-1):**

* Automatic bootloader rollback requires `CONFIG_BOOTLOADER_APP_ROLLBACK_ENABLE`
  in the **bootloader actually shipped**, which is
  `hub/firmware_targets/esp32/bootloader.bin`, sha256 `3d234a74…`. That binary
  comes from the Arduino-ESP32 framework. Its exact version is pinned by
  F1-A1 (O-12; unpinned when this item was first written).
* Arduino-ESP32 may mark the running app valid automatically during startup
  unless the sketch overrides that behaviour (`verifyRollbackLater()` in some
  core versions).
* Both points must be checked against the pinned core version before any
  rollback claim is made. If rollback is not enabled in the shipped
  bootloader, then:
  * changing it needs a bootloader change, and OTA cannot deliver a
    bootloader change, so every existing node needs a USB reflash; or
  * an application-level fallback is needed.
  This is decision O-11.

**V-1 status after F1-A1 (2026-10-31, uncommitted;
`docs/OTA_F1_A1_BUILD_PROVENANCE.md`).** Both points are checked at code
level against the now-pinned framework, `framework-arduinoespressif32
3.20017.241212+sha.dcc1105b` (Arduino-ESP32 2.0.17 on ESP-IDF v4.4.7), with
`espressif32 @ 7.0.1`.

* **Bootloader.** The pinned build reproduces `bootloader.bin` `3d234a74…`
  byte for byte from the framework's `bootloader_dio_40m.elf`. That ELF's
  disassembly contains the `CONFIG_BOOTLOADER_APP_ROLLBACK_ENABLE` transitions
  NEW → PENDING_VERIFY and PENDING_VERIFY → ABORTED.
* **Arduino auto-confirmation.** Arduino 2.0.17 confirms a PENDING_VERIFY
  image in `initArduino()`, before `setup()`. A strong `extern "C"
  verifyRollbackLater()` returning true is resolved by the linker over the
  weak default; this is shown in the ELF and the map. It exists only in the
  bench envs; production keeps the default.

**V-1 is not closed.** Automatic rollback has not been observed on hardware
(F1-A2), and O-11 is moot only if that observation passes. The F1-A1
independent review's BLOCK findings D1–D6 (slot gate, image validation,
target coverage, release identity, bench reset sequencing, otadata reading)
are remediated, but not yet re-reviewed. See
`docs/OTA_F1_A1_BLOCK_REMEDIATION.md`. The six low-severity findings N1–N6
of the author's self-review are closed in
`docs/OTA_F1_A1_SELF_REVIEW_FOLLOWUPS.md`.

**Image-validation trust boundary (F1-A1).** `firmware/scripts/fwimage.py`
validates the partition table, the application image (pinned ESP-IDF 4.4.7
rules) and the embedded build identity. It runs only inside PlatformIO:

* **Guarded.** `pio run` for every target that can build, select, export or
  upload an application image. That includes the default build, `buildprog`,
  the direct `firmware.bin` file target, `upload`, `-t nobuild -t upload`,
  `size`, `checkprogsize` and `export-factory-bundle`
  (`scripts/ota_slot_gate.py`). `scripts/export_release.py` validates the
  table and the identity again before it writes anything. A failure stops
  the build before upload or export.
* **Not guarded: direct esptool.** `esptool.py write_flash`, run by hand or
  by any script, bypasses the PlatformIO gate entirely. It writes whatever
  bytes it is given. This includes the F1-A2 bench procedure, which is why
  that procedure checks image hashes and placeholders itself
  (`docs/OTA_F1_A1_BUILD_PROVENANCE.md` §7.4).
* **Not guarded: the Hub's USB flashing path.** `hub/nodegarden/flash/`
  (`esptool_runner.py`, `release.py`) flashes the bundled release with its own
  esptool process. It checks the release's manifest: schema, target id,
  `secret_source`, SHA-256 against the manifest, declared size. It does
  **not** run `fwimage.py`, so the new PlatformIO hook does not protect it
  automatically. Its images are protected only to the extent that they were
  produced by the guarded export, and the manifest checksum ties the bytes to
  that export.
* So this is a **tooling trust boundary**: the gate prevents NodeGarden's
  own build from producing, exporting or uploading an invalid image. It is
  **not** proof that every image flashed to a node was validated, and it is
  no authenticity check. Image authenticity is §5's subject.

**Follow-up F1-FU-1 (not in F1-A1 scope):** decide whether the Hub's USB flash
boundary must also validate image format, table and identity before writing,
for example by sharing `fwimage.py`'s rules with `hub/nodegarden/flash/`.
Until then, the boundary above is the documented state.

**Two kinds of rollback, which must not be conflated:**

* **Bootloader safety rollback.** It is node-local and automatic. It applies
  only to an image that has not been confirmed (it crashed or reset before
  being marked valid). It is in scope, subject to V-1.
* **Hub fleet rollback** ("revert nodes to version X"). It is **not provided**.
  A firmware that confirms itself but misbehaves later is not caught by the
  bootloader. Recovery is a new manual OTA or a USB reinstall.
  `ARCHITECTURE_HAPPY_PATH.md` §"OTA rollback required" describes a 60 s window
  and a Safe Mode. Neither has been verified in code, and neither may be cited
  as delivered.

---

## 9. Failure matrix

Outcome names follow §2.4.2. In H3-B the hub-controlled rows are tested with
synthetic node events: a node-reported download or image failure is
`failed` (source `node`); a missing answer after a possible send is
`unknown`, never `failed`; a removal or re-registration is `abandoned` (or
`cancelled` if nothing was sent); `already_current` from a node is `declined`,
not success; a hub restart defers post-dispatch deadlines by the grace
(§2.4.8); a stale generation is dropped. The rows below that need a real
node (power loss, rollback, health) are not shown.

| Failure | Required behaviour | Job outcome |
|---|---|---|
| Download aborted (Wi-Fi drop, hub unreachable) | The slot is never marked bootable and the node keeps running its current image. A bounded resume or restart policy applies (O-10). | `failed` with reason `download_failed`, or a bounded retry under the same `command_id` and the **same** artifact |
| Corrupt or wrong image (hash or size mismatch, bad magic) | Abort before `set_boot_partition`. | `failed` with `checksum_mismatch` or `invalid_image` |
| Power loss during download or write | The inactive slot is incomplete and never selected; the node boots its old image. | The hub sees the node back on its old identity → `failed` (`interrupted`) or "outcome unknown" until resolved (O-8) |
| Power loss after `set_boot_partition`, before confirmation | The bootloader tries the new image, if V-1 holds. | Resolved by the identity the node reports after boot |
| New image fails to boot or crash-loops | Bootloader rollback to the previous slot, if V-1 holds. | `failed` with `rolled_back`. This needs a node-reported reason or an inference from the old identity |
| Image boots but fails its health check | No mark-valid, then reboot and roll back (V-1). | `failed` with `rolled_back` |
| Image confirms but misbehaves later | Not covered by any rollback. | Out of scope; recovery is manual |
| Duplicate command (QoS redelivery, hub retry) | Same `command_id` → no second install; re-ack the current phase. | Unchanged |
| Second OTA request while one is active | Rejected with `ota_in_progress`. | The first job is unaffected |
| Hub restart mid-job | The job is persisted in SQLite and stays bound to its artifact, which is not pruned. Delivery or tracking resumes. | Unchanged; resolved by acks or reported identity |
| New upload or "current" change mid-job | No effect on the job (§4.3). | Unchanged |
| Stale `node_generation` (node re-registered) | Acks dropped; command no longer delivered. | Must become terminal with an explicit reason, not stay `pending` forever |
| Node already on the target | Hub sees it: no operation is created (`already_current` no-op). Node claims it: `already_current`. | No-op, or `declined` (`node_reports_already_current`) — never `succeeded` |
| Battery or backup node with unknown or low battery | Not eligible (hub), or `battery_low` (node). | `rejected` / `failed` |

---

## 10. Work packages and status

The table distinguishes code that has been verified, work that is uncommitted,
and work that has not started.

| Package | Scope | Status (2026-10-30) |
|---|---|---|
| H1 Hub API / artifact download | Atomic generation store, Range-capable download, coherent headers | **Committed on this branch, including the D1–D4 fixes (§2.2).** 97/97 tests pass locally with 0 skips (Python 3.13.5). The CI check under Python 3.12 is still pending. Content addressing (§4.1) is now provided by H3-A on top of the generation store. |
| H2 Status / eligibility | Real per-node eligibility (target, version, battery fail-closed, duplicate check, `ota_update` availability) | Partly by H3-B (committed locally, `c30b7ef`): the status evaluates the hub-wide gate, node capability and the per-node rules (§2.4.10). Still open: a real capability source, target compatibility qualification, battery telemetry (O-9), `ota_update` availability (still `firmware_missing`). |
| H3-A Immutable artifact storage | SHA-addressed immutable artifacts, identity reservation and quarantine, store states, addressed download, verification at hand-out, migration, seeding precedence, durability | **Committed on this branch (§2.3)**, after independent review ACCEPT WITH FOLLOW-UPS. Two follow-ups open (§2.3.10). Python 3.12 CI and power-cut testing not done. |
| H3-B Queue correlation and retention | Retention by reference, `artifact_sha256` on the command, addressed URL in the payload, OTA phases, TTL and deadlines, non-terminal `started`, `no_firmware` versus damaged store in the trigger | **Implemented on this branch and committed locally (`c30b7ef`, `e566e25`; §2.4).** The preliminary independent review's BLOCK findings D1–D7 are corrected (§2.4.13). The final independent review (2026-10-31) returned BLOCK on one residual D1 case, corrected in §2.4.14; the acceptance review returned ACCEPT WITH FOLLOW-UPS for a local implementation commit (§2.4.12), with storage-race follow-ups (§2.4.3). OTA stays disabled. Retention is reporting only. Python 3.12 CI not done. |
| H4 Frontend | Manual single-node update UI driven by `assessment.actions.ota_update`, with job and phase display | Partial scaffolding: `OtaEvidence` and `triggerOtaUpdate` exist but are unreachable. There is no OTA page, by design (FirmwarePage). |
| F1 ESP32 OTA / rollback | §8 | **F1-A1 prerequisites done, uncommitted (2026-10-31):** pinned build reproducible on one host, OTA slot/image gate, distinct dev/release labels, bench-only deferred confirmation with link evidence (`docs/OTA_F1_A1_BUILD_PROVENANCE.md`). The independent review's BLOCK (D1–D6) is remediated (`docs/OTA_F1_A1_BLOCK_REMEDIATION.md`): strict table/image validation, every image target gated, reserved build identity checked in the bytes, corrected bench reset sequencing and otadata reading. The final independent review (2026-10-31) found D1–D6 fixed and returned BLOCK on C1/C2 (CI cross-check qualification) and P1/P2 (bench restart and classification), plus L1/L2; these are corrected and await a narrow independent re-review (`docs/OTA_F1_A1_FINAL_BLOCK_REMEDIATION.md`). There is still no OTA, HTTP-client, SHA or production rollback code. V-1 is established at code level, not on hardware (F1-A2 pending). |

---

## 11. Acceptance criteria

OTA may be called "Alpha-available" only when **all** of the following hold:

1. H1–H3 are merged, with host tests green **including the FastAPI route
   tests**, executed in an environment that actually has FastAPI. Skipped tests
   do not count.
2. A test proves that an in-flight job downloads its original artifact after a
   new upload. Another proves a referenced artifact survives pruning.
3. Tests cover every row of §9 that the hub controls: idempotency, the
   stale-generation outcome, hub-restart persistence, and phase deadlines.
4. V-1 is resolved and documented against the pinned framework version.
5. Q2 (below) has passed on real hardware, including at least one forced
   rollback (an image that does not confirm) and one interrupted download.
6. `FIRMWARE_ALPHA_CONTRACT.md` §15, `api_endpoints.md` and the Node Detail
   contract have been updated to match what was actually proven.

State on 2026-10-31: criterion 2 (first half) and criterion 3 are shown at
hub level by H3-B tests on the branch, committed locally (§2.4.12). "A referenced
artifact survives pruning" is moot while nothing prunes (§2.4.11). Criteria
1, 4, 5 and 6 are open; `api_endpoints.md` and the Node Detail contract have
**not** been updated for H3-B.

## 12. Qualification stages

| Stage | Where | What |
|---|---|---|
| Q0 | Host, no hardware | Python unit and route tests (needs a FastAPI test environment, see the blocker in §15). The MQTT payload and ack state machine are tested with doubles. |
| Q1 | Host, firmware logic | Pure-logic firmware units (hash streaming, state machine) as native host tests. The host currently has no g++, which is a blocker. |
| Q2 | Real ESP32, dedicated bench | Happy path, then a corrupt image, an interrupted download, a non-confirming image and a power cut. It runs only on bench hardware that is **not** part of any running qualification, and only after explicit human authorization for flashing. |
| Q3 | Closed-Alpha operator hub | Manual single-node OTA under real LAN conditions. |

## 13. Isolation from the WLAN qualification line

* OTA work happens only in this worktree and branch. It does not modify:
  * the main worktree;
  * `.d452-qualification/`, `scripts/qualification/` or D4.5.2 / D5.4.2
    evidence, packages, pins or frozen authorities;
  * appliance images, Pi hardware, or containers in use by the qualification.
* No OTA test touches the qualification Pi, its Wi-Fi profiles, or its nodes.
  OTA hardware tests use a separate bench ESP32 and a hub that is not used for
  qualification.
* No Docker, deployment, flashing or firmware build happens as part of
  contract work. Each such step later needs its own explicit authorization.
* `firmware/include/dev_secrets.h` is never read, printed or committed.
  Release builds remain bound to `RELEASE_SECURITY_CONTRACT.md`.

## 14. Open decisions (deliberately not fixed here)

| ID | Decision |
|---|---|
| O-1 | Provenance mechanism (Secure Boot v2 / signed apps / hub-side signature) and the stage at which it becomes mandatory. |
| O-2 | Hub HTTP authorization for upload and trigger. |
| O-3 | Whether OTA upload requires a release manifest (`secret_source: example`, non-dirty `build_hash`), aligned with `RELEASE_SECURITY_CONTRACT.md`. |
| O-4 | Parsing the app descriptor from the image and cross-checking it against the declared metadata. Handling of identical bytes with different metadata. |
| O-5 | Artifact retention and pruning policy, plus a disk cap. H3-B reports references only (§2.4.11); nothing is pruned. |
| O-6 | Whether a downgrade, or reinstalling the same version, is allowed, and how it is confirmed. |
| O-7 | The exact OTA ack status set, the phase model, and any schema migration. **Provisionally implemented hub-side by H3-B** (§2.4.2, §2.4.6, migration 018); to be confirmed with F1. |
| O-8 | OTA TTL, phase deadlines, and the "outcome unknown" state with how it resolves from reported identity. **Provisional values implemented by H3-B** (§2.4.8); not qualified against real nodes. |
| O-14 | The node capability field and its source (what a registration reports to become OTA-capable), with H2 and F1. |
| O-15 | Operator closure of an `unknown` operation (H4), recorded as `abandoned` with source `operator` — never as an installation outcome. |
| O-9 | Battery telemetry, and when battery or backup nodes become OTA-eligible. |
| O-10 | Download resume (Range) and the node retry policy. |
| O-11 | Path if the shipped bootloader lacks rollback support (V-1). |
| O-12 | Pinning `espressif32` / Arduino core versions so V-1 stays true. **Pinned by F1-A1 (uncommitted).** The pins reproduce the tracked seed bit for bit (`docs/OTA_F1_A1_BUILD_PROVENANCE.md` §1–§2). |
| O-13 | TLS for HTTP and MQTT in the alpha, or a documented acceptance of plain transport on a trusted LAN. |

## 15. Known blockers for verification

* System `python3` on this host has no FastAPI. The H1 route tests therefore
  need the isolated temporary venv described in §2.2, which made them run with
  0 skips. CI under Python 3.12 has not yet confirmed them. The same holds
  for the H3-A tests (§2.3.9) and the H3-B tests (§2.4.12).
* The scratch filesystem on this host is a small tmpfs. A single pytest run
  of all H3-B suites fills it, so they are run in chunks; one existing stress
  suite (`test_wiring_plan_api_stress.py`) fills it alone and is excluded from
  the adjacent regression comparison, before and after.
* There is no system PlatformIO toolchain or g++ on this host.
  * F1-A1 built the firmware with the pinned toolchain in an isolated,
    session-scoped PlatformIO directory (provenance doc §1). That directory is
    not durable.
  * Host firmware tests (`scripts/ci/run-firmware-host-tests.sh`) still cannot
    run here, because they need a host g++.
  * The physical half of V-1 needs bench hardware (F1-A2).
