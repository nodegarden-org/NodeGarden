# Firmware Flash / Recovery — Closed Alpha Contract

**Scope: USB flashing and reinstall/recovery.** OTA and ESP32-CAM camera
firmware are separate workstreams and are explicitly *not* covered here.

This is a living contract. It describes what the product actually does today,
including where it stops.

> **How firmware is built, and where credentials may live, is owned by
> [`RELEASE_SECURITY_CONTRACT.md`](RELEASE_SECURITY_CONTRACT.md)** — the
> development/release env split, the release secret-source rule, the clean-tree
> requirement, manifest provenance, and the tracked-seed vs operator-store
> distinction. This contract covers what is flashed and how; that one covers
> what may be *in* it.

---

## 1. Firmware distribution

A normal self-hosted NodeGarden install ships with a matching Node firmware.

The firmware build exports two things together, from one PlatformIO build:

```
hub/firmware_targets/esp32/                 the factory-flash bundle
    bootloader.bin  partition-table.bin  ota_data_initial.bin  target.json
hub/firmware_targets/esp32/release/         the application
    firmware.bin  firmware.json
```

`firmware.json` carries the version, build hash, sha256, byte size, firmware
target, PlatformIO environment, and whether the tree was dirty at build time.

At startup the Hub can seed an empty store from the
[tracked bundle](../hub/firmware_targets/esp32/release/firmware.json).
The pre-OTA seed cited in [the P5 report](OTA_RELEASE_ENABLEMENT.md) is
historical. A missing or unusable bundle can leave the store empty. Seeding preserves
an existing publication even if its bytes are unusable. It never upgrades it.

USB uses one current publication. The store also retains immutable artifacts
by SHA-256 for OTA. Selecting one for OTA leaves the USB publication unchanged.
Missing, damaged or quarantined artifacts cannot be used.

A normal user never installs PlatformIO, never builds firmware, never uploads
a binary, and never types a version or a build hash.

## 2. Build metadata authority

For a bundled build, the exporter derives the metadata from these inputs.

- `FW_VERSION` — read out of `firmware/include/config.h`, the same header
  compiled into the binary.
- `FW_BUILD_HASH` — Git short hash from `scripts/build_meta.py`, with
  `-dirty` for detected changes and `+dev` for non-release builds.
- `sha256` / `file_size` — computed over the bytes just linked.
- `git_dirty` — recorded truthfully, so a developer build is distinguishable
  from a release build.

The build checks embedded `NGFWID1` and `NGFWID2` records. The exporter
writes the checked bundle file by file, with the application manifest last.
A version alone cannot identify the bytes. Check the build and digest too.
The Hub can accept a USB upload that fails the separate
[V1 compatibility check](../hub/nodegarden/ota/image_identity.py).

## 3. Supported boards for initial flash

Standard flash path: **ESP32 DevKit 30-pin**, **ESP32 DevKit 38-pin**,
**DFRobot FireBeetle 2 ESP32-E**.

Board choice is the user's, always. There is no automatic board detection: the
USB-serial bridge chip a hub can see says nothing about which board the ESP32
is soldered to. The picker offers recognition guidance (pin counts, printed
markings) which is presentation only — every hardware fact stays in the board
profile the hub owns.

**ESP32-CAM is on the standard path, as a camera board.** Camera firmware
exists and was accepted on physical hardware, so the board is offered in the
picker with an explicit "Camera only" role. Choosing it flashes the same
universal binary and provisions the same Wi-Fi/Hub NVS keys as any other
board. It is never presented as a general-purpose sensor node:
`standard_planning.enabled` stays `false` with reason
`board_resources_reserved`, and the Standard planner still refuses it. See
`CAMERA_RUNTIME_CONTRACT.md`.

## 4. Universal target truth

Unchanged, and still the single authority:

```
board_profile_id → firmware_target → target bundle + current application
                                   + generated per-device NVS
                                   → canonical FlashPlan → executor
```

`flash/plan.py` decides what is written, at which offset, from which bundle.
No frontend offset, no executor-specific layout, no duplicate target
authority. Hub-Direct, Web Serial and the download package share the plan.
Only a targeted Hub-Direct reinstall checks the expected node ID (§10).

## 5. Flash vs Node Online

For Hub-Direct, distinguish two outcomes.

- **Firmware installed** — the complete FlashPlan was written and verified and
  the ESP32 was reset. Terminal, and never revoked afterwards.
- **Node online** — the node subsequently joined Wi-Fi/MQTT and announced
  itself to the hub.

A discovery timeout leaves connectivity unconfirmed. It neither revokes a
verified write nor establishes the cause of the timeout.

Where possible the hub waits for a *specific* node: esptool reads the factory
MAC during the connect handshake, and the node id is derived from it with the
same rule the firmware uses (`flash/node_identity.py`, bound by test to
`firmware/src/core/node_identity.cpp`).

## 6. Progress semantics

Hub-Direct reports these phases. For Web Serial see §17.

```
preparing → connecting → erasing → writing → verifying → restarting → completed
                                                                    ↘ failed
```

Only **writing** measures itself. Its percentage is counted bytes of the plan
over the plan's total — a measurement, not an interpolation. Every other phase
reports `progress_percent: null` and is rendered as active-without-a-number.

There is no fabricated 0%, no hardcoded 20%, and no interpolation to 100%.
`100` appears only as terminal completion.

Numbers come from esptool 5's `TemplateLogger` interface, whose `progress_bar`
hook receives the byte counters as arguments, so the primary path parses no
text. Text parsing is retained for the diagnostics stream and understands both
the esptool 5 bar and the esptool 4 `(35 %)` form.

## 7. Integrity guarantees

Before **every** flash, on all three executor paths:

- the stored application is re-hashed and held against its manifest;
- the recorded byte size must match;
- the ESP32 image magic byte must be present;
- the image must fit the target's app partition;
- the target bundle must be complete;
- plan steps must not overlap or run past the flash.

These checks run during plan preparation. A refusal here precedes erase.
A subsequent write or verification failure can leave the device unbootable.

Operator uploads are read in bounded chunks against a limit derived from the
app partition capacity of installed targets. An oversized upload is refused
with a structured 413 and never replaces the stored artifact.

## 8. Wi-Fi bootstrap

Hub-Direct validates these limits in **bytes**.

| Field | Limit |
|---|---|
| SSID | 1–32 bytes (IEEE 802.11 SSID element) |
| Password | 8–63 bytes (WPA/WPA2 personal), or empty for an open network |

Not validated, deliberately: whether the network exists, whether it is
2.4 GHz, or whether the password is right. The hub cannot see the user's air.
The 2.4 GHz constraint is real for classic ESP32 and is surfaced as guidance,
never as a rejection.

The Hub builds NVS from the supplied Wi-Fi credentials and saves a
plaintext password in `hub_secrets`. The flash context omits the password.
Both the NVS response and the ZIP contain live credentials. Keep them
private even though the responses specify `no-store`. Web Serial requires
a non-empty password in the browser.

---

## 9. Recovery truth audit

What the hub can reconstruct after a full chip erase.

**A** — Hub-side record available for preservation or replay ·
**B** — hub has data but no safe replay path ·
**C** — firmware-only, lost on erase ·
**D** — derived/recomputed

| Fact | Authority | Class | After reinstall |
|---|---|---|---|
| Node name | `nodes.name` | **A** | preserved, untouched |
| Garden assignment | `nodes.garden_id` | **A** | preserved, untouched |
| System assignment | `nodes.system_id` | **A** | preserved, untouched |
| node_id | ESP32 factory MAC | **D** | identical — same board, same id |
| Board identity | flash-time NVS declaration + `nodes.board_profile_id` | **A/D** | re-declared by the flash, re-reported on announce |
| Configuration (devices, intervals) | `node_config_revisions.payload_json` | **A** | selected for replay as described below |
| Applied config | `node_config_state.last_applied_config_version` | **A** | requires confirmation in the new generation |
| WiringPlan | `node_config_revisions.wiring_plan_json` | **A** | travels with the replayed revision |
| Analog scaling (`v_min`/`v_max`/`out_min`/`out_max`/`unit`) | inside the config payload, as device `params` | **A** | replayed — it *is* the configuration |
| pH / EC calibration | `calibration_records.slope`/`offset` | **A** | replayed as a new record + `calibrate_save` |
| Wi-Fi bootstrap | SSID and password supplied for this flash | — | rewritten into NVS by the flash itself |
| MQTT bootstrap | `hub_secrets` `node_shared` | **A** | rewritten into NVS by the flash itself |
| Historical readings | InfluxDB, tagged by generation | **A** | retained, and followed across the boundary |
| node generation | `nodes.registration_generation` | — | **changes** (see §11) |
| Runtime facts (uptime, RSSI, heap) | firmware | **C** | re-reported on next status |
| `ng_cfg` / `ng_cal` NVS contents | firmware | **C** | erased, recovery depends on confirmed replay |

[Recovery](../hub/nodegarden/flash/recovery.py) prefers the previous
generation's last applied revision. If unavailable it falls back to that
generation's newest revision, which may never have been applied. Confirm
the resulting settings and wiring. Unconfirmed calibration saves are
retired. Replaying active coefficients requires configuration confirmation,
a start acknowledgement for the probe and the matching save acknowledgement.
A failed recovery transaction can leave synchronization unknown.

A provisioned node without a configuration revision
has nothing to replay. The hub records that in `node_recovery_state` rather
than inventing values, and the user is routed back through setup.

## 10. Reinstall semantics

A targeted reinstall erases the chip to repair an existing installation.
Confirm the physical board, profile and USB port first. Stop if the target
or an earlier operation's outcome is uncertain. Never bypass a block by
switching to a new installation, Web Serial or a package.

For `intent: reinstall`, the Hub checks the active registration and rejects
unresolved OTA operations, including `unknown`, at request time. Before
erase the [runner](../hub/nodegarden/flash/esptool_runner.py) requires a
valid unicast factory MAC whose last three bytes match `node_id`. This
short ID cannot uniquely prove physical identity. An ordinary first install
has no expected node ID.

On the same registered board, recovery keeps the node ID, name, Garden,
System and history across a new generation. Verify replay separately (§9).

### Factory Reset / Start Over

There is no separate factory reset control. **Remove from Hub** ends a
registration and commits permanent camera media deletion. If the result
is uncertain, check the registration and media status before acting.
Keep it out of recovery procedures. A subsequent unprovisioned discovery
after removal starts a separate association. Prior placement and active
state do not transfer. [Retained records](api_endpoints.md#registration-removal)
keep their own lifetimes.

## 11. node_id and generation semantics

`node_id` is **stable** across a reinstall. The registration generation
**changes**.

**Why the generation must change.** A generation is what makes stale traffic
fail closed, and two guards already depend on it, both pinned to the *current*
generation:

- `lifecycle.accepts_generation` — an ack is rejected unless its payload
  echoes the current generation;
- `commands/ack_handler.py` — a command is correlated only within it;
- `commands/delivery.py` — only commands matching it are ever delivered.

Opening a new generation therefore strands every pre-erase command and ack by
construction, with no new comparison for anyone to get wrong. Keeping the same
generation would have left that hole open.

**Why history still follows.** A generation boundary previously meant only one
thing: reassociation, where the board is repurposed and the previous life's
readings are not this node's. A reinstall is the opposite intent. Migration
015 separates them:

| `continuity` | Meaning | Identity | History |
|---|---|---|---|
| `initial` | first registration | — | — |
| `reassociation` | same board, different logical node | cleared | not carried |
| `reinstall` | same logical node, repaired | preserved | carried forward |

History and charted readings query the **lineage** — the chain of generations
walked back through reinstalls (`lifecycle.generation_lineage`). Command and
ack correlation deliberately do **not** follow the lineage; they stay pinned
to the exact current generation.

Additionally, commands left in flight by the erase are marked `superseded`.
They could never be delivered again (delivery is generation-scoped), and
`idx_commands_one_active_config` allows one active config command per node
regardless of generation — so a stranded one would otherwise have blocked the
recovery from creating the config that repairs the node.

## 12. Recovery detection

Recovery triggers on protocol evidence only:

> a node the hub records as **provisioned**, announcing a **non-empty**
> `hardware_info` on the **unprovisioned** namespace, with a
> `discovery_id` unseen for that node when the firmware supplies one.

The firmware clears the retained topic on successful provisioning. A repeat
from any boot ID the Hub still knows for this node cannot trigger recovery
or reverse removal, even if the broker delivers it later. Firmware without a
marker keeps its existing recovery behavior. See the [MQTT contract](MQTT_CONTRACT.md).

The Hub attempts to set `nodes.reinstall_expected_at` only after the
worker receives the erase event for a verified reinstall. The marker is
context only. Recovery depends on the announcement above.

## 13. Flash session model

Hub-Direct sessions are **process-local**, and the contract says so.

- One serial port admits at most one active flash. A second request is refused
  with HTTP 409 / `flash_port_busy`. Different ports may run concurrently.
- The port claim and the busy check happen under one lock, so two simultaneous
  requests cannot both find a port free.
- Every exit path — success, classified failure, timeout, unexpected
  exception — releases the port and removes the staging directory.
- A timeout terminates, waits, kills and **reaps** the runner. `proc.wait(
  timeout=)` raises and leaves the process alive, still holding the USB port;
  that was the defect.
- Sessions retain a bounded tail (200 lines) of esptool output for Technical
  details.
- Terminal sessions are evicted by age (30 min) and by count (20). Active
  sessions are never evicted.

**A Hub restart interrupts session tracking.** Reloading with
`flash_session` can recover progress only while the process retains the
session. If the outcome is unknown, check the actual board, registration
and operation history with the coordinator before considering another erase.

## 14. Error model

| Code | Meaning |
|---|---|
| `usb_not_found` | the port vanished |
| `usb_busy` | another program holds the port |
| `usb_permission` | the hub cannot access the device |
| `usb_disconnected` | unplugged mid-flash |
| `connect_failed` | no answer from the board |
| `target_identity_failed` | invalid reinstall target or identity check failed |
| `ota_in_progress` | unresolved OTA operation blocks targeted reinstall |
| `erase_failed` | erase did not complete, previous contents uncertain |
| `write_failed` | write failed after erase, bootability uncertain |
| `verify_failed` | written bytes did not read back |
| `flash_timeout` | exceeded the ceiling and was stopped |
| `chip_mismatch` | connected chip is a different family than the plan |
| `artifact_invalid` | stored firmware is not flashable |
| `artifact_too_large` | stored firmware does not fit the partition |
| `artifact_integrity_failed` | stored firmware failed its checksum |
| `flash_tool_unavailable` | esptool missing from the hub |
| `internal_error` | anything unclassified |

Inspect the error code and the stage reached. The Hub rejects invalid
targets and unresolved OTA before creating the session. A runner refusal
can also arrive after the API accepted the request.

<a id="15-ota--currently-unavailable"></a>

## 15. OTA — controlled V1 updates

[Controlled V1 activation](OTA_HUB_PRODUCT_INTEGRATION.md) permits requests
for eligible wired nodes under supervised Closed Alpha conditions. Legacy
OTA and M7 remain disabled. The `ready` executor describes build capability.
It grants no physical qualification or distribution approval.

Use the [current OTA API guidance](api_endpoints.md#current-ota-behavior)
for admission, request recovery and individual results. Never infer a need
to erase from a journal or image warning during an update. USB cannot be
relied upon to clear exhausted Hub counters.

## 16. ESP32-CAM — qualified

[Wired camera acceptance](CAMERA_RUNTIME_CONTRACT.md) covers one physical
AI-Thinker ESP32-CAM. The board uses the standard flash path. Current image
and hardware checks remain in the P7 handoff (private record).

What it is not: a sensor board. Its exposed GPIOs are almost entirely claimed
by the camera bus, the microSD slot, the console and the strapping pins, so
Standard planning stays disabled for it and camera-plus-sensors remains
post-Alpha. Camera GPIOs are firmware truth and never reach the UI or the
provisioned NVS.

## 17. Web Serial

Use **Hub-USB** for supervised Closed Alpha installations. Browser USB
remains experimental.
A1 (private record) disabled payload tracing
in the shared Web Serial component. Physical Browser USB verification for
both onboarding and firmware installation remains open in
P7 (private record)
(pre-alpha issue 46).

For a new installation the [Web Serial component](../frontend/src/features/firmware/WebSerialFlash.tsx)
checks the profile, target and chip family before erasing. A missing
`CHIP_NAME` blocks the write. It checks static artifacts by size and
SHA-256 and the generated NVS image by size. Progress includes a preparation
step and per-file percentages. The completion message asks for a power cycle.
This path lacks the targeted reinstall check in §10.

The download package is fully implemented on the backend and is not a Closed
Alpha blocker.

## 18. Serial device enumeration

The hub reports only what it can actually see: path, and vendor/model/serial/
VID/PID where udev knows them. A recognised USB-serial bridge is named as the
bridge it is (`Silicon Labs CP210x`); anything else reads **"USB serial
device"**.

Nothing is labelled "ESP32 USB serial" without evidence. A bridge chip is not
a board and never selects a board profile.

---

## 19. Known Alpha limitations

1. An interrupted Hub session can leave the result unknown (§13).
2. Flash cancellation is not implemented. A flash runs to completion, failure
   or timeout.
3. USB uses the current artifact, even if another digest was selected for OTA.
4. OTA is restricted to controlled V1 operation (§15).
5. ESP32-CAM is camera-only: no sensors alongside the camera, and Standard
   planning stays disabled for it (§16).
6. Serial enumeration does not use `/dev/serial/by-id` and does not track
   hotplug; the device list refreshes when the flash context is refetched.
7. For the supervised USB path and Browser USB qualification, see [§17](#17-web-serial).
8. A node that was provisioned but owns no config revision has nothing to
   replay on recovery; the user is routed back through setup.
9. The Hub cannot verify that physical wiring still matches the revision
   selected for recovery (§9).

## 20. Where the guarantees are tested

| Area | Tests |
|---|---|
| Bundled release + seeding precedence | `hub/tests/test_firmware_release_seeding.py` |
| Artifact integrity, upload bounds | `hub/tests/test_flash_artifact_safety.py` |
| Worker behaviour, port lock, timeout, cleanup | `hub/tests/test_flash_execution.py` |
| esptool v5/v4 progress, stage model | `hub/tests/test_flash_progress_parsing.py` |
| Reinstall lifecycle, stale-command safety | `hub/tests/test_firmware_reinstall_recovery.py` |
| node_id ↔ firmware binding | `hub/tests/test_flash_node_identity.py` |
| API surface, Wi-Fi validation, serial descriptions | `hub/tests/test_flash_api_surface.py` |
| Plan/target authority | `hub/tests/test_factory_flash_bundle.py` |
| UI claims, progress honesty, accessibility | `frontend/scripts/test-flash-experience.mjs` |
| Plan execution parity | `frontend/scripts/test-flash-plan-contract.mjs` |
