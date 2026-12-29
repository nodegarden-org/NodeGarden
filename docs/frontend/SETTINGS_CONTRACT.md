# NodeGarden — Settings Contract

> Status: **SETTINGS — FROZEN ALPHA.** Pass 1 qualified the backend truth and
> froze this contract; Pass 2 built the product surface against it and
> qualified it in the browser. Both are complete.
>
> There is no Settings Pass 3. Later cross-application visual work belongs to
> Global Alpha QA / Design System Conformance, which may standardise the app
> globally but must not reopen this product contract without a real defect.
>
> Route: `/settings`
>
> Stand: 2026-08-19
> Owner amendment of 2026-12-17 applies to §23 and the corresponding §33
> criterion 12 for the connected Alpha reference. Pass 2 evidence remains historical.
>
> Scope: what Settings is responsible for, which values a user may change, what
> changing each one actually does and when, how the surface is structured, and
> what is deliberately excluded from Alpha.
>
> This document is the canonical product contract for Settings work and the
> authority Pass 2 implements against. The
> [Frontend Information Architecture](Frontend_Information_Architecture.md)
> remains authoritative for routing and navigation (§6.10 records these
> decisions in IA terms), [`api_endpoints.md`](../api_endpoints.md) remains the
> API reference, and
> [`ALERT_LIFECYCLE_CONTRACT.md`](ALERT_LIFECYCLE_CONTRACT.md) remains
> authoritative for Alert Rules.
>
> There is no second Settings architecture document. If another file disagrees
> with this one about the Settings surface, this one wins.

## Normative language

`must`, `must not`, `only` and `remains` are normative. Descriptions of the
current runtime are not permission to preserve behaviour that conflicts with
this contract.

---

## 1. Status

**P6.8 integration candidate · 2026-12-25.** The connected P5 reference with
the P4.5a–d owner decisions and OE1 governs production. §§11, 13, 15–17,
19 and 23–24 record the current navigation and runtime obligations. The
Pass 2 implementation notes, wire diagrams, evidence and acceptance record
describe the earlier implementation. They do not qualify this candidate.

### Pass 2 baseline

| Item | State |
|---|---|
| Backend truth | **Qualified** — every user-configurable value has a strict type, validation, a real runtime consumer, documented apply timing and honest side-effect semantics |
| Product scope | **Frozen** — the inventory in §5 and §6 is closed for Alpha |
| Information architecture | **Frozen** — §11 |
| Design / token / responsive / a11y obligations | **Frozen** — §26–§30 |
| Frontend surface | **BUILT AND QUALIFIED** — Pass 2 |
| Responsive / theme / accessibility | **Qualified** — 1440 · 1024 · 390 in both themes, keyboard-only pass |
| Known P0 defects | **None** |
| Known P1 defects | **None** |

Pass 1 made narrow frontend *safety* changes only: retired keys and the broker
Rotate buttons were removed from the existing page so it could not offer a
control that cannot work while Pass 2 was in flight.

Pass 2 replaced the stacked setting rows with the grouped hierarchy of §11.
What it added, beyond the sections themselves:

| Piece | Where it lives |
|---|---|
| The curated eight-setting inventory (§31's "no auto-rendered settings") | `frontend/src/features/settings/settingsInventory.ts` |
| Confirmation rules, copy, liveness translation, failure language | `frontend/src/features/settings/settingsModel.ts` |
| The per-setting save lifecycle, as a reducer that returns the write it wants | `frontend/src/features/settings/settingsFieldModel.ts` |
| Section composition and the `#timelapse` gateway landing | `frontend/src/features/settings/SettingsPage.tsx` |
| Contract tests | `frontend/scripts/test-settings-surface.mjs` (`npm run test:settings-surface`) |

Two product decisions Pass 2 made inside the frozen contract, both recorded
here so a later pass does not read them as drift:

- **The custom path.** §12.1 requires that a valid non-preset value such as
  7 fps stay representable. Each numeric control therefore offers its curated
  presets, the stored value when it sits outside them, and a `Custom…` entry
  that opens a labelled, range-checked number field. The Standard control
  stays curated; the API's wider range stays reachable.
- **Two switches, never one.** The global gate and each channel's own gate are
  separate `role="switch"` controls with distinct names, and the channel card
  carries a delivery-state chip that names which gate is holding delivery.

### 1.1 Qualification evidence

| Check | Result |
|---|---|
| Frontend contract suites | 27/27, including `test:settings-surface` |
| Hub suite | 2098 passed, 7 skipped |
| Browser matrix | 1440 · 1024 · 390 × light/dark — no horizontal overflow, no control below `--touch-target-min`, no console errors |
| Product E2E against the live hub | 79 checks, 0 failures, every stored value restored |
| Injected states (legacy value, empty media, failed read, failed write) + keyboard pass | 27 checks, 0 failures |

Destructive-path safety: the only retention reduction executed against a real
database was `180 → 90`, performed after raising `90 → 180`, so the hub ended
on the value it started with and no snapshot became newly eligible for
deletion. The timelapse reduction dialog was qualified up to Cancel.

## 2. Page job

> **Manage how NodeGarden stores media, sends notifications, renders
> timelapses, and handles hub-wide behavior.**

Settings configures **the hub**. It configures the workshop, not the workers.

## 3. IA role

Settings is the one Mode-B surface whose atom is the hub rather than the node.
It is a **grouped form, not a table**: settings are a fixed, known,
heterogeneous set, seeded on first boot. A user never *adds* one. A table is
the wrong primitive and reads as chaos.

Settings **remains optional**. Sane defaults mean a grower reaches first
success without ever opening it. Nothing in onboarding may gate on Settings.

## 4. Scope boundary

**Not Settings**, and must not be moved here:

| Concern | Home |
|---|---|
| Per-node config — pins, drivers, intervals, camera capture settings, snapshot interval, stream resolution | Node Detail |
| Alert rule logic, thresholds, Episodes | The shared Rule editor / Alert Lifecycle contract |
| WiFi credentials | Flashing |
| User accounts | Not Phase 1 |
| Journal authoring | Journal |

Settings owns notification **delivery channels**, not Episode history.

Settings **does** keep the `Manage global rules…` gateway, which opens the
shared Rule editor at global scope. That is a gateway, not rule logic moving
in.

## 5. Final Alpha setting inventory

Eight controls. This list is closed for Alpha.

| Key | Product label | Type | Validation | Runtime consumer | Apply timing | Surface | Danger |
|---|---|---|---|---|---|---|---|
| `global_notifications_enabled` | Send notifications | boolean | `true`/`false` only | `NotificationDispatcher._dispatch()` global gate | Next recipient check | Standard | Reversible |
| `snapshot_retention_days` | Keep snapshots for | integer | 7–365 | `RetentionPruner.prune_once()` | **Next daily prune pass** | Standard | **Destructive side-effect when reduced** |
| `timelapse_retention_days` | Keep timelapses for | integer | 7–3650 | `RetentionPruner.prune_once()` | **Next daily prune pass** | Standard | **Destructive side-effect when reduced** |
| `timelapse_fps` | Frame rate | integer | 1–60 | `TimelapseRenderer._settings()` → ffmpeg `-r` | Next render started | Standard | Safe |
| `timelapse_resolution` | Resolution | string | exactly `640x480`, `1280x720`, `1920x1080` | `TimelapseRenderer._settings()` → ffmpeg `scale=` | Next render started | Standard | Safe |
| `offline_grace_seconds` | Extra offline grace period | integer | 30–600 | `calculate_liveness()` | Next liveness evaluation | Advanced | Reversible |
| `multiplier` | Missed reporting intervals before offline | integer | 1–10 | `calculate_liveness()` | Next liveness evaluation | Advanced | Reversible |
| `calibration_timeout_seconds` | Warn if calibration hasn't settled after | integer | 60–1800 | `CalibrationTimeoutService._timeout_seconds()` | Next evaluation tick of an active session | Advanced | Safe |

`snapshot_retention_days` keeps its established 7–365 bound. `timelapse_retention_days`
uses 7–3650: rendered MP4s are small, so a longer window does not threaten the
card the way a year of snapshots does.

**Strict typing is normative.** Python's `bool` is an `int` subclass, so a
validator that only checks `isinstance(v, int)` accepts `true` and stores a
one-day retention window. Every integer setting **must** reject `true`,
`false`, numeric strings (`"30"`) and floats (`30.5`, `30.0`) before any range
check. Validation **must not** depend on the frontend.

**There is no "keep forever" sentinel.** `0` and `-1` are invalid retention
values. No caller may interpret an unset or malformed value as infinite
retention.

## 6. Internal / non-user-configurable keys

These rows exist in `hub_settings`. They are **not** product controls, **must
not** be rendered, and `PATCH` refuses them with `405`.

| Key | Why it is not a control |
|---|---|
| `retention_days_raw` | InfluxDB retention policies are created at setup and never reconciled from this row. Nothing reads it at runtime. |
| `retention_days_downsampled` | Same. |
| `ntp_sync_interval_wired` | The hub injects this into every config envelope — for every node, regardless of `power_policy` — and **the firmware never reads the field**. `TimeSync::begin()` calls `configTime()`; the ESP32 SNTP daemon owns its own poll cadence. |
| `ntp_sync_interval_battery` | Reaches no payload at all. |
| `first_run_completed_at` | Setup-managed; written by `POST /api/setup-state/complete`. |

They stay readable and seeded so existing databases need no migration. No
documentation and no UI copy may claim that changing them does anything.

**A seeded row is not a product control.** User-configurability is declared in
`hub/nodegarden/settings/contract.py`. Adding a key to `hub_settings` leaves it
readable and unwritable until it is named there — a product decision, not a
schema one.

## 7. Runtime consumer for each setting

Every user-configurable setting has exactly one authoritative consumer, named
in §5. Two are worth stating explicitly:

**Liveness** — `multiplier` and `offline_grace_seconds` are consumed by the
single authoritative path `calculate_liveness()`:

```text
threshold = multiplier × (expected_interval × mode_factor) + offline_grace_seconds
```

For a measurement or camera cadence, `mode_factor` is 2 on battery or backup
and 1 otherwise. The Safe Mode status cadence always uses 1. See §19 for
aggregation and boundaries.

**Media retention** — both retention windows are read by `RetentionPruner`,
which owns all scheduled media deletion.

## 8. Apply timing

| Setting | When the change takes effect |
|---|---|
| `global_notifications_enabled` | At dispatch and before each remaining recipient |
| Media retention (both) | **At the next prune pass.** The pruner runs once ~60s after hub start, then every 24h. The `PATCH` itself deletes nothing. |
| `timelapse_fps`, `timelapse_resolution` | Renders **started after** the change. Existing videos are never re-rendered or altered. |
| `multiplier`, `offline_grace_seconds` | Next liveness evaluation |
| `calibration_timeout_seconds` | Next evaluation tick; affects active sessions |

Copy **must not** claim immediate deletion for retention changes.

## 9. Standard / Advanced placement

The complexity axis governs **visibility**, nothing else. Advanced is
**collapsed, not hidden** — the expert expands it, the state is there, the
beginner does not trip over it.

## 10. Danger classification

Two orthogonal axes. They **must not** be conflated.

- **Complexity** (obscure ↔ plain) → governs visibility (Standard/Advanced).
- **Danger** (harmless ↔ irreversible) → governs weight and confirmation.

| Example | Complexity | Danger |
|---|---|---|
| Shortening snapshot retention | Standard | Destructive side-effect |
| Extra offline grace period | Advanced | Reversible |
| Broker credential status | Advanced | Safe |
| Broker rotation | Advanced | Destructive action — **not shipped in Alpha** |

**Danger has two shapes.** A *destructive action* is a discrete button and
would earn a Danger Zone. A *destructive side-effect of a value change* lives
in its normal group — you can also lengthen retention harmlessly — and
confirms at the dangerous moment.

**Alpha ships no Danger Zone.** With rotation unshipped, no discrete
destructive infrastructure action is exposed. An empty Danger Zone **must not**
be created to satisfy the model. Retention shortening **remains** inside
Data & Storage as a confirm-at-commit side-effect; it must not be relocated to
a Danger Zone.

## 11. Production hierarchy · P4.5a–d and P5

```text
Settings
├── Appearance              (browser preference)
├── Gardens & Systems       (navigation)
├── Data & Storage          (Standard)
├── Notifications           (Standard)
├── Timelapse               (Standard)
└── Advanced settings ▸     (collapsed)
    ├── A. Node connectivity
    ├── B. Calibration
    └── C. Network & Security
```

Every viewport starts on the overview at `/settings` with Advanced collapsed.
Opening a category shows one workspace. From 58rem the category list remains
visible alongside that workspace. Paths and compatibility links follow IA §6.10.
Appearance shares the Capsule preference. If browser storage fails the choice
is temporary. Gardens & Systems reads the real inventory, distinguishes equal
names, checks parentage before linking and uses the existing garden creation
journey. Neither category adds a hub setting. Maintenance and Danger Zone stay
outside the inventory.

The following two diagrams are retained as the **historical Pass 2 layout**.

### 11.1 Wire hierarchy — 1440

Not a mockup; a proof that the page has hierarchy. Single column, centred,
max-width bounded. Sections are cards; related controls share a card.

```text
┌──────────────────────────────────────────────────────────────────────┐
│  Settings                                    [ Manage global rules… ]│
│  Manage how NodeGarden stores media, sends notifications, renders    │
│  timelapses, and handles hub-wide behavior.                          │
├──────────────────────────────────────────────────────────────────────┤
│  DATA & STORAGE                                                      │
│  ┌────────────────────────────────────────────────────────────────┐  │
│  │  Camera media                                                  │  │
│  │    Snapshots                                          1.4 GB   │  │
│  │    Keep snapshots for                     [ 90 days      ▾ ]   │  │
│  │                                                                │  │
│  │    Timelapses                                          82 MB   │  │
│  │    Keep timelapses for                    [ 365 days     ▾ ]   │  │
│  │                                                                │  │
│  │    Older camera media is cleaned up automatically based on     │  │
│  │    these limits.                                               │  │
│  └────────────────────────────────────────────────────────────────┘  │
├──────────────────────────────────────────────────────────────────────┤
│  NOTIFICATIONS                                                       │
│  ┌────────────────────────────────────────────────────────────────┐  │
│  │  Send notifications                                  ( ●——— )  │  │
│  │  Turning this off stops delivery but does not stop alerts      │  │
│  │  from triggering or appearing inside NodeGarden.               │  │
│  └────────────────────────────────────────────────────────────────┘  │
│  ┌────────────────────────────────────────────────────────────────┐  │
│  │  Grow Room Alerts                              Configured ✓    │  │
│  │  Telegram · last sent 2 hours ago                              │  │
│  │  Send test sends even when notifications are muted or this     │  │
│  │  channel is disabled.                                          │  │
│  │            [ Send test ] [ Replace credentials ] [ Disable ] [ Delete ]│
│  └────────────────────────────────────────────────────────────────┘  │
│                                                   [ + Add channel ]  │
├──────────────────────────────────────────────────────────────────────┤
│  TIMELAPSE                                                           │
│  ┌────────────────────────────────────────────────────────────────┐  │
│  │    Frame rate                             [ 24 fps       ▾ ]   │  │
│  │    Resolution                             [ 1280 × 720   ▾ ]   │  │
│  │    Applies to timelapses rendered from now on. Existing        │  │
│  │    videos are unchanged.                                       │  │
│  └────────────────────────────────────────────────────────────────┘  │
├──────────────────────────────────────────────────────────────────────┤
│  ▸ Advanced settings                                     (collapsed) │
│  ┌─ when expanded ────────────────────────────────────────────────┐  │
│  │  Node connectivity                                             │  │
│  │    Missed reporting intervals before offline  [ 2         ▾ ]  │  │
│  │    Extra offline grace period                 [ 2 minutes ▾ ]  │  │
│  │    NodeGarden waits 2 expected reporting intervals plus 2      │  │
│  │    extra minutes before marking a node offline.                │  │
│  │                                                                │  │
│  │  Calibration                                                   │  │
│  │    Warn if calibration hasn't settled after   [ 5 minutes ▾ ]  │  │
│  │    This shows a warning in NodeGarden. It does not stop        │  │
│  │    calibration or change how the probe is calibrated.          │  │
│  │                                                                │  │
│  │  Network & Security                                            │  │
│  │    Hub connection credentials                    Configured    │  │
│  │    Node connection credentials                   Configured    │  │
│  │    ▸ Technical details                                         │  │
│  └────────────────────────────────────────────────────────────────┘  │
└──────────────────────────────────────────────────────────────────────┘
```

### 11.2 Stacking order — 390

Same order, one column, full width. Label above control once the row would
otherwise collide. Every control stays at or above `--touch-target-min`, and
action rows wrap deliberately rather than scrolling sideways.

```text
Settings
Manage how NodeGarden stores media, …
[ Manage global rules… ]              ← full-width button

DATA & STORAGE
  Camera media
  Snapshots                    1.4 GB
  Keep snapshots for
  [ 90 days                       ▾ ]  ← control on its own line
  Timelapses                    82 MB
  Keep timelapses for
  [ 365 days                      ▾ ]
  Older camera media is cleaned up …

NOTIFICATIONS
  Send notifications      ( ●——— )
  Turning this off stops delivery …
  ── channel card ──
  Grow Room Alerts
  Configured ✓
  Telegram · last sent 2 hours ago
  Send test sends even when …
  [ Send test          ]              ← actions stack,
  [ Replace credentials]                 full width,
  [ Disable            ]                 destructive last
  [ Delete             ]
  [ + Add channel ]

TIMELAPSE
  Frame rate
  [ 24 fps                        ▾ ]
  Resolution
  [ 1280 × 720                    ▾ ]
  Applies to timelapses rendered …

▸ Advanced settings
    Node connectivity → Calibration → Network & Security
    (same order, same stacking rules)
```

The retention dialog at 390 fits the viewport, keeps its title and description
connected, and stacks `[Cancel]` / `[Keep 30 days]` full width.

## 12. Control type for every setting

| Setting | Control |
|---|---|
| `global_notifications_enabled` | Switch (`role="switch"` + `aria-checked`, or the shared native equivalent) |
| `snapshot_retention_days` | Curated select — 7 / 30 / 90 / 180 / 365 days |
| `timelapse_retention_days` | Curated select — 30 / 90 / 180 / 365 days |
| `timelapse_fps` | Curated select — 12 / 24 / 30 fps |
| `timelapse_resolution` | Select — `640 × 480`, `1280 × 720 — HD`, `1920 × 1080 — Full HD` |
| `offline_grace_seconds` | Human duration control, not raw seconds |
| `multiplier` | Bounded select/step control over reporting intervals |
| `calibration_timeout_seconds` | Human duration control |

**No raw unlabelled integer boxes. No raw `WIDTHxHEIGHT` text input.**

### 12.1 Presets vs. the API range — normative

The curated presets are a **UI** decision. The API range is wider and
**remains** wider:

| Setting | Visible presets | API accepts |
|---|---|---|
| `timelapse_fps` | 12, 24, 30 | any integer 1–60 |
| `snapshot_retention_days` | 7, 30, 90, 180, 365 | any integer 7–365 |
| `timelapse_retention_days` | 30, 90, 180, 365 | any integer 7–3650 |

An existing valid value outside the visible presets (say 7 fps, or 45 days)
**must remain representable and must not be silently changed by the UI.** The
control must show the true stored value. Pass 2 may add a Custom/Advanced path
to preserve the 90/10 rule, but the Standard control stays curated.

`Never delete` **must not** be offered.

### 12.2 Legacy / unsupported stored values

A stored value may predate a tightened validator. When that happens:

- `GET` reports the stored value and adds `"unsupported_value": true`.
- The API **must not** rewrite it. Reading a setting never mutates it.
- The runtime applies its documented fallback until corrected — for
  `timelapse_resolution`, `TimelapseRenderer` renders at `1280x720`.
- The UI **must** present it as a legacy/unsupported value, not as a working
  choice, and require the user to pick a supported one.
- A new `PATCH` **must** use a supported value; no successfully stored value
  may reach the renderer's silent fallback.

## 13. Retention confirmation semantics

Confirmation happens **before** the `PATCH`, never after.

For `snapshot_retention_days` and `timelapse_retention_days` the client reads
the key again before every write, including increases. Send the observed
integer as `expected_value` with the requested `value`. A reduction requires
the dialog decision for that exact key and pair of values. If the baseline
has changed, discard that decision. The hub conditionally updates only the
matching stored value. An absent or invalid precondition returns 422.
A conflict returns 409 without changing the row. Reload the key, show the
requested value alongside the current one and require a new user action.
If the read fails, block that field until a successful read. Never replay
the PATCH. The dialog is a client responsibility. The hub checks the
baseline and target and cannot attest that a person saw the dialog.

- Trigger: the user commits a **reduction** of either media retention setting.
  Increasing or leaving a value unchanged **must not** confirm.
- Use the shared `ConfirmDialog`. Return focus to the field on cancellation.
- The dialog **must** name: the old value, the new value, the media type, what
  becomes eligible for deletion, when cleanup occurs, and that it is
  irreversible.
- Generic "Are you sure?" copy **must not** be used.

Reference copy:

```text
Reduce snapshot history?

You're changing snapshot retention from 90 days to 30 days.

Snapshots older than 30 days may be removed during the next cleanup cycle.
Deleted snapshots cannot be recovered.

[Cancel]  [Keep 30 days]
```

- **Cancel** restores the control to the actual stored value.
- Read the individual key again before **any** retention write. A concurrent
  change can turn an increase into a reduction. The decision binds to the
  medium and exact stored and proposed values. A changed period invalidates
  the decision. An unavailable period blocks the write.
- Preserve the API warning through the read-back, including when the current
  state cannot yet be established (§24). Only the pruner removes media.

The API returns that warning on reduction only, and it describes the real
schedule. It **must not** claim immediate deletion.

## 14. Media aggregate contract

`GET /api/settings/media-storage` — hub-wide, logical, no disk capacity.

Response: `snapshot_count`, `snapshot_storage_bytes`, `timelapse_count`,
`timelapse_storage_bytes`, `total_media_bytes`, `calculated_at`.

Exact query semantics:

```sql
snapshots:  COUNT(*), COALESCE(SUM(file_size),0)  WHERE fetch_status  = 'stored'
timelapses: COUNT(*), COALESCE(SUM(file_size),0)  WHERE render_status = 'completed'
total_media_bytes = snapshot_storage_bytes + timelapse_storage_bytes
```

- **Logical, not filesystem.** It reports what the product considers stored, so
  the number matches what the grower can still open.
- **Excluded**, because they occupy no logical NodeGarden storage:
  `pending_fetch`, `fetch_failed`, `pruned` and deleted snapshots; `pending`,
  `rendering` and `failed` renders; temp and partial files.
- **Hub-wide and not generation-scoped.** Media retained from an earlier
  registration generation still occupies storage, and hiding it would
  understate the truth. Coherent with, not contradictory to, the per-node
  figure: `GET /api/nodes/{node_id}/camera/storage` counts that logical node's
  whole reinstall lineage — the same media its Camera surface can list and
  open — so for active nodes the two agree. The one legitimate difference is
  media belonging to a previous logical node after a reassociation, which is
  never counted as the new node's but is still real bytes here. See
  `CAMERA_RUNTIME_CONTRACT.md` §24.
- **No disk capacity, ever, until something measures it.** No free bytes, no
  total, no percentage, no days-to-full, no pressure level. No `statvfs`, no
  filesystem scan.

## 15. Notification gate model

**Automatic** alert delivery requires all three:

```text
global_notifications_enabled = true
  AND the alert rule's notify flag = true
  AND channel.enabled = true AND channel.configured = true
```

**Send test** deliberately bypasses `global_notifications_enabled` **and**
`channel.enabled`. This is intentional and **remains**: it is the user asking
"do these credentials work?", not automatic delivery. It still requires a
structurally usable stored credential.

Normative consequences for copy:

- Near the Test action, the surface **must** state that Send test sends even
  when automatic notifications are muted or the channel is disabled.
- A successful test **must not** be presented as evidence that automatic
  delivery is enabled.
- The global switch's copy **must** state: turning global notifications off
  stops delivery but does **not** stop alerts from triggering or appearing
  inside NodeGarden.

Use `/api/settings/notifications/global` for the global gate. The shared
global rule editor remains reachable from Notifications and from the bell
under Alert settings. Both open the same dialog. Delivery settings leads
to Notifications. Rules and Episodes retain their existing owners.

Public projection, explicit test and dispatcher use the same check for an
active linked secret and two non-blank strings. Test outcomes depend on
`success` even for HTTP 200. Display the last successful send, including a
test, from `last_sent_at` with a UTC label. A timestamp alone cannot establish
the outcome of a particular request.

Each manual POST carries the displayed `config_version`. Bind the result
to the requested channel, that version and the server's random `test_id`.
A fresh list must still match all three, including `last_test_id`.
A changed list invalidates earlier feedback. An older create response
must never clear a later channel operation or its recovery marker.
No pair, fingerprint or secret ID is involved in this public comparison.
Keep the UTC time as channel history when `last_sent_current` is false.
Migration 025 leaves historical timestamps without a known version
unattributed. Superseded tests cannot update the current timestamp.

Queued alerts carry the original enabled channel IDs and configuration
versions. The dispatcher checks the rule flag, global gate and each
remaining recipient against the current row before calling its transport.
Skip deleted, disabled, replaced and unusable destinations. Newly added
channels and replacement pairs cannot inherit a queued message. In the
single-process hub an automatic handoff and mutations of that channel
share a per-channel lock. An edit may wait for that channel's transport.
Other channels remain editable. No SQLite transaction or global lock
spans network I/O. A message already handed to the transport cannot be
recalled. A manual test in flight may finish after replacement or deletion.
Its late result cannot establish success for a new configuration.

## 16. Telegram secret lifecycle

- Credentials are **write-only through the API**. They are never returned, in
  any projection, in any error, or in any log line.
- **Storage reality:** plaintext in SQLite `hub_secrets.secret_blob`.
  Write-only-through-the-API is not encryption at rest. The Alpha security
  contract is a single-user, local-only deployment protected by filesystem
  permissions. **No document or UI copy may claim encryption at rest.**
  Encryption at rest is out of scope for Alpha.
- `configured: true` means an active linked secret exists **and** the stored
  fields are structurally usable. A legacy row holding empty strings reports
  **not** configured — a channel that cannot deliver has to say so. The check
  never surfaces the blob.
- Request validation, test failures and worker logs omit raw input, URLs and
  transport exceptions. Mask both inputs, leave them empty on entry, request
  no autofill and clear them when preparing the request. Browser extensions
  and password manager policies remain outside application control.
- Keep the pair out of history, URLs, client storage and query or mutation
  caches. On rejection keep the label and switch and request both fields again.
  Creation always transmits the chosen `enabled`, including false. A rename or
  switch change sends only its own field.

## 17. Telegram Replace

`PATCH /api/settings/notifications/{channel_id}` with optional `label`,
`enabled` and `config`.

- If `config` is present it **must** be a **complete** replacement credential
  object (`bot_token`, `chat_id`). Secrets are write-only, so there is nothing
  to merge against. Partial replacement is `422`.
- Replace **must** preserve channel identity: `channel_id`, `created_at`,
  `last_sent_at` / delivery history, and `label` / `enabled` unless explicitly
  changed.
- **Implemented lifecycle:** the existing linked `hub_secrets` row is updated
  **in place**, in the same transaction as the metadata. Chosen because
  `hub_secrets.secret_key` is UNIQUE and derived from the channel id, so a
  second secret for the same channel would collide. There is never a window
  with two active secrets ambiguously attached, never an orphaned active
  secret, and never a moment where the channel has no valid credential.
- Rejection or transaction rollback leaves the old credential intact. A lost
  acknowledgement leaves the result unknown. See §24.1.
- A channel whose `secret_id` was cleared by `ON DELETE SET NULL` is healed by
  the same path.
- Validation is **structural only**: present, string, non-blank after trimming,
  within length limits, no unknown fields. A well-formed but wrong token is
  stored and then fails Send test honestly. The API **must not** claim external
  validity before a test succeeds.

A configured channel supports: **Configured ✓ · Send test · Replace
credentials · Enable/Disable · Delete**. Add channel remains available.

### 17.1 Setup guidance

The form explains, briefly:

- the bot token comes from Telegram's BotFather;
- the chat ID identifies where messages are sent;
- Send test confirms the credentials.

No BotFather automation. No Telegram account integration. No configuration-file
instructions.

## 18. Timelapse control contract

Frame rate and resolution only. Both apply to renders started from now on;
existing videos are unchanged, and the copy **must** say so.

**Not here:** camera capture settings, snapshot interval, stream resolution.
Those remain Node Detail Camera config.

## 19. Liveness product translation

Both parameters are exposed in Advanced → Node connectivity, and both are
**translated**:

| Key | Product label |
|---|---|
| `multiplier` | Missed reporting intervals before offline |
| `offline_grace_seconds` | Extra offline grace period |

`multiplier` and `offline_grace_seconds` **must not** appear as primary copy.

Use confirmed values for the P5 explanation. With 2 intervals and 120 s of
grace the text reads

> Contact becomes stale after 2 intervals plus 2 minutes of grace. The hub marks the node offline at 3× that window.

Only the hub computes status. Take the longest applicable reporting window
from the measurement, camera and applicable Safe Mode status cadences. For
each measurement or camera cadence, double the interval on battery or backup
before applying the multiplier. Safe Mode has its own 300 s status cadence
with factor 1. Add grace once per candidate window. With no usable cadence
the result is **unknown**.

Contact age **up to and including one window** is **online**. Greater ages
below three windows are **stale**. Age **at or above three windows** is
**offline**. A 30 s cadence at 2 intervals plus 120 s gives boundaries of
180 and 540 s on wired power, 240 and 720 s on battery or backup. A single
absolute timeout cannot describe the whole fleet.

## 20. Calibration truth

`calibration_timeout_seconds` produces a **hub-side warning** when a probe has
not settled in time.

It **does not**: abort calibration, change firmware behavior, or change probe
calibration math. Copy must not imply otherwise.

## 21. Broker status-only policy

Alpha shows **status only**:

```text
Hub connection credentials      Configured
Node connection credentials     Configured
```

- **No Rotate action ships in Alpha.** Not as a button, not in a Danger Zone.
- No passwords, no hashes, no raw secrets.
- Raw roles and usernames (`node_shared`, `hub_internal`,
  `nodegarden_nodes`, `nodegarden_hub`) **must not** be primary labels. They may
  live one disclosure deeper under technical detail. MQTT jargon must not be
  mandatory on the Standard surface.

`POST /api/settings/broker/rotate` **remains implemented and tested** as an
operator/backend capability and must not be removed or weakened. It is withheld
from the product surface because `node_shared` rotation has a fleet-wide
delayed consequence — every node must be re-flashed — with no guided recovery
journey, and because **the change is not enforced by the running broker until
the password file and broker lifecycle apply it**. It is not a safe instant
user action and must not be presented as one.

## 22. Maintenance omission

**There is no Maintenance section in Settings Alpha.** Not built, not stubbed:

- no sqlite-check UI — `POST /api/diagnostics/sqlite-check` **does not exist**
  and no `/api/diagnostics` namespace exists;
- no backup UI, no restore UI, no log download;
- no manual storage cleanup, no disk-pressure UI — graduated shedding is
  unimplemented design.

The startup `PRAGMA quick_check` **is** implemented and may be documented as
such. Backup and restore remain operator responsibility under the Phase-1
failure contract. No Settings copy may promise diagnostics.

## 23. Journal gateway

**Owner decision · P4.5b-OE1 · 2026-12-17.** This decision supersedes
the earlier requirement for a Journal link to Settings → Timelapse.
Alpha Journal presents neither camera media nor timelapses, so the
connected reference and P6.7 production Journal omit the link. Frame rate and
resolution remain exclusively in Settings → Timelapse (`/settings/timelapse`
in production, `#/settings/timelapse` in the reference). The old production
link `/settings#timelapse` resolves to the category.

A future Timelapse creation experience could offer contextual access
to render settings. This is an idea for later review only. P6.7 replaces
the Pass 2 link test with absence in Journal and direct access in Settings.
The owner accepted and froze this placement on 2026-12-17 after live
evaluation. See P4 handoff §§0.36–0.37 (private record)
and the reference acceptance record (private record).
The revised §33 item 12 covers navigation. T18 still requires independent
verification of setting values, timing, confirmation and error handling.

## 24. Save model

**Per-setting writes. There is no whole-page Save button**, because settings
have heterogeneous side effects and one button would flatten them into a single
undifferentiated commit.

- Safe setting → save directly.
- Retention reduction → confirm (§13), then save.

Required lifecycle:

```text
edit/select → pending → backend accepted → refetch/reconcile → true stored state
```

or

```text
failure → the current stored state remains authoritative → useful explanation
```

**No optimistic "Saved".** The UI must not claim success before the backend
confirms it.

### 24.1 Cancel and refetch truth

- Cancelling a destructive confirmation **must** return the control to the
  current stored value.
- If query data changes or refetches while a control is **not** actively being
  edited, the draft **must** reconcile to the new stored value.
- For the seven numeric and choice controls, allow one operation per key per
  tab. Compare reads by start order per key. Require an acknowledging PATCH
  and a subsequent fresh single-key GET agreeing on the supported target for
  a confirmed save. A read alone can establish the observed value. Distinguish
  a different current value, explicit rejection and an unknown result. After
  an uncertain response, retry only reads. Reconnection never replays writes.
- Notification actions have separate locks by channel, creation and global
  gate. After an uncertain response read the list and let the user check
  before any further action. A list cannot attribute a creation, verify a
  replacement pair or prove that a test succeeded. Only the public slot and
  operation kind may survive reload as a pending marker in session storage.
  If storage is blocked, that marker lasts only in memory.
- Last-write-wins remains in effect for ordinary settings. The two media
  retention periods require the value precondition in §13. Another writer
  can still intervene after a confirmed read. The comparison concerns the
  current value, so a change away and back to that same value is allowed.

## 25. Error-state principles

- A failed write leaves the stored value authoritative and says what happened.
- The explanation is human. A raw error code **must not** be the only
  explanation offered.
- Validation messages name the real constraint (the API returns it).
- A `405` on an internal key must never be surfaced to a user, because such a
  key is never rendered.
- Errors are announced to assistive technology (§30).

## 26. Design Principles obligations

Pass 2 must already obey — this is not deferred to global QA:

calm hierarchy · grouped sections · progressive disclosure · Standard path
first · technical detail one layer deeper · user controls meaningful tradeoffs ·
no config-file editing · honest state · clear consequence before destructive
action · no unnecessary alarming UI · no raw internal vocabulary as primary UI ·
no page-specific visual language.

## 27. Design Token obligations

Settings-specific (Pass 1 does **not** perform the global app-wide token audit):

- existing type tokens and roles;
- spacing tokens;
- radius tokens;
- surface and border tokens;
- status tokens;
- `--touch-target-min` for every interactive control;
- shared Button patterns;
- shared `ModalDialog`;
- shared status/chip patterns where appropriate;
- light **and** dark mode.

**No page-specific color palette. No raw hardcoded shadow or radius system.**

### 27.1 Layout philosophy

The current stacked-setting-row architecture **must not** be preserved merely
because it exists. Pass 2 may reuse data hooks, API clients, formatters and
mutation logic, but visual composition follows §11.

Cards and sections are the primary product unit. **Do not create one card per
tiny setting** — that recreates the visual noise this contract exists to
remove. Group related controls.

## 28. Responsive contract

Browser targets: **1440 · 1024 · 390**, in **both** light and dark mode.

At every width:

- no horizontal page overflow;
- the storage summary stays readable;
- actions wrap intentionally;
- Telegram cards stay understandable;
- the Advanced disclosure stays usable;
- dialogs fit the viewport;
- controls stay at or above `--touch-target-min`;
- no label/value collisions;
- long channel names do not break layout.

## 29. Pass-2 browser matrix

1440, 1024 and 390 px widths × light and dark themes. Both retention
confirmation dialogs, the Telegram Replace flow and the Advanced disclosure
must be exercised at each.

## 30. Accessibility contract

- Section headings are semantic.
- The global switch is labelled and exposes switch semantics.
- Every select is labelled.
- The Replace button is named. The Test button is named.
- The destructive dialog's title and description are programmatically
  connected.
- Focus moves into `ModalDialog` on open and returns to the invoking control on
  close.
- Cancel restores the truthful current value.
- Save status is announced appropriately.
- Errors are announced appropriately.
- No raw code as the only explanation.
- Full keyboard-only operation.
- No focus trap after async completion.

## 31. No auto-rendered Settings

**Pass 2 must not render every row returned by `GET /api/settings`.**

Settings is a fixed, heterogeneous product surface. The frontend uses an
explicit curated product contract. Unknown, future or internal keys **must not**
become visible by appearing in the API response.

Adding a backend key in future **must** require an intentional product decision
before it appears in the UI. This is desirable, not a bug.

## 32. Explicit Alpha exclusions

Out of scope for Alpha, deliberately:

- dynamic InfluxDB retention (raw / downsampled) — *planned/deferred*;
- NTP interval product controls and any firmware NTP interval behavior;
- broker credential rotation as a UI action;
- any Maintenance surface — sqlite-check, backup, restore, log download,
  manual cleanup;
- disk capacity, free space, percentage, days-to-full, disk-pressure UI;
- encryption at rest for secrets;
- per-node overrides of any hub-wide setting;
- notification channel types other than Telegram;
- a "keep media forever" option;
- user accounts and multi-user permissions.

## 33. Freeze acceptance criteria — met

Settings is declared **Frozen Alpha**: every criterion below held at the end of
Pass 2, proven by the evidence in §1.1.

1. The rendered hierarchy is exactly §11, with no Maintenance and no Danger
   Zone.
2. Exactly the eight settings of §5 are user-editable; none of §6 is rendered.
3. Every control matches §12, including preset/legacy behavior in §12.1–12.2.
4. Retention reduction confirms per §13 via the shared `ModalDialog`, never
   `window.confirm`, and cancellation restores the stored value.
5. The Data & Storage summary consumes `GET /api/settings/media-storage` and
   displays no disk capacity of any kind.
6. Notifications provides Configured / Test / Replace / Enable-Disable / Delete
   plus the global switch, with the §15 copy present.
7. Broker is status-only with no Rotate control and no raw role name as a
   primary label.
8. Advanced is collapsed by default and contains exactly the three subsections
   of §11, with liveness translated per §19.
9. Save behaves per §24, with no optimistic "Saved" and correct
   cancel/refetch reconciliation.
10. The surface renders a curated inventory (§31), proven by a frontend
    contract test.
11. §26–§28 and §30 pass at all three widths in both themes.
12. Pass 2 verified the Journal link. The owner superseded that criterion
    in §23. Verify that Journal omits the link
    and Settings → Timelapse remains directly accessible.
13. Hub and frontend regression suites are green, including
    `hub/tests/test_settings_api.py`.

Two limits are recorded rather than hidden. A shortened retention window is
still enforced only by the daily pruner, so a user who checks immediately after
confirming will find their media intact — which is what the copy says, and why
it says it. And `configured ✓` means a structurally usable stored credential;
only Send test can prove Telegram accepts it.
