# NodeGarden — Guided First-Boot Presentation Contract (D4.4.1)

Status: **D4.4.1, D4.4.2 and D4.4.3 complete.** The page ships in the frozen
D4.4.2 image, which was physically qualified on a Raspberry Pi 4 with Firefox
155 (§7.7). §7 is the authority for the Guided First-Boot lifecycle:
completion, owners, states and reboot.

D4.4.1 turns the existing read-only bootstrap page into a guided first-boot
surface. It does not change D4.0 status, D4.1 resolution, D4.2 convergence or
D4.3.1 recovery semantics. Port 8090 remains GET/HEAD-only and incapable of
mutation.

Implementations:

| Concern | Source |
|---|---|
| Authoritative appliance status | `scripts/appliance/bootstrap/evidence.py` |
| Auxiliary network reader | `scripts/appliance/bootstrap/network.py` |
| Presentation and HTTP | `scripts/appliance/bootstrap/service.py` |
| Auxiliary network writer | `install.sh` |
| Contract tests | `hub/tests/test_appliance_bootstrap_contract.py`, `hub/tests/test_installer_appliance_contract.py` |

## 1. Inputs and authority

The D4.1 `/api/status` document is the only appliance-status authority. Its
schema, fields, derivation and precedence are unchanged.

The installer-owned `/opt/nodegarden/.appliance-network` record is an
**auxiliary observation**. It answers only whether the installer, during this
boot, is waiting for one unambiguous usable IPv4 LAN address. It cannot:

- establish `ready` or `failed`;
- override any D4.0/D4.1 state;
- turn `unknown` into `starting`;
- write or amend D4.0 status;
- schedule work or become a second state machine.

## 2. Presentation precedence

Applied in this exact order:

| Authoritative D4.1 answer | Auxiliary observation | Presentation key | Status label |
|---|---|---|---|
| `ready` | ignored | `ready` | Setup complete |
| `failed`, `retryable=true`, `action_required=none` | ignored | `retryable_failure` | Couldn't finish |
| any other `failed` | ignored | `terminal_failure` | Needs attention |
| `preparing` or `waiting` | ignored | `convergence_in_progress` | Preparing (Waiting for network when `reason=network_unavailable`) |
| `starting` | valid, current-boot `waiting_for_network` | `waiting_for_network` | Waiting for network |
| `starting` | absent, invalid, stale, or `ready` | `starting` | Starting |
| `unknown` / unresolved | ignored | `status_unavailable` | Checking |

The raw `/api/status` response never includes the auxiliary record. The root
page reads it independently and only the one `starting` branch consults it.

## 3. Auxiliary record

Schema: `nodegarden-appliance-network/1`.

The file is printable ASCII, LF-framed with a required final LF, at most 1024
bytes, and contains the following keys exactly once and in this order. Values
are at most 64 characters.

```text
schema=nodegarden-appliance-network/1
boot_id=11111111-2222-3333-4444-555555555555
state=waiting_for_network
reason=no_lan_address
hub_address=
waiting_since=2026-09-24T08:00:00Z
attempts=3
updated=2026-09-24T08:00:20Z
```

Two printable comment lines emitted by the installer may precede the fields;
comments are never surfaced as data.

Field rules:

- `boot_id`: canonical lowercase Linux boot UUID and equal to the live boot;
- `state`: `waiting_for_network` or `ready`;
- waiting reason: `no_lan_address` or `ambiguous_lan_address`;
- ready reason: `resolved`;
- `hub_address`: empty while waiting, a usable non-loopback IPv4 address when ready;
- `waiting_since`: required UTC timestamp while waiting; optional after resolution;
- `attempts`: unsigned integer, at least one while waiting;
- `updated`: calendar-valid UTC timestamp.

The installer publishes by a same-directory temporary file, mode 0644, and
atomic rename. It writes no SSID, passphrase, interface secret or credential.
Failure to publish this optional observation never blocks installation.

The reader uses `O_NOFOLLOW | O_NONBLOCK`, validates the opened descriptor as
a regular file, bounds the read before parsing, refuses malformed/unknown/
duplicate/out-of-order fields and rejects a stale boot ID. Every refusal is
equivalent to no auxiliary refinement.

## 4. Guided states and actions

Copy lives in `service.presentation()`. The headline and explanation are plain
language. The "What to do" line is the one next step.

| Presentation | Tone / indicator | Headline | Next step |
|---|---|---|---|
| `status_unavailable` | neutral grey, breathing | Checking on your NodeGarden | Keep your hub powered on; the page keeps checking. It never implies failure, progress or health. |
| `convergence_in_progress` | info, breathing | Preparing your NodeGarden (Waiting for a network connection for `network_unavailable`) | Follows `action_required`: `none` says nothing else is needed; `optional`/`required` point to Technical details; `null` says only to keep it powered. |
| `starting` | info, breathing | Starting NodeGarden | Keep your hub powered on. An authoritative reason is appended in plain language. |
| `waiting_for_network` | info, breathing | Waiting for a network connection | `no_lan_address`: connect Ethernet to the router. `ambiguous_lan_address`: leave one connection. Setup continues automatically. Wi-Fi is not offered here (D4.5). |
| `ready` | ok green, steady | NodeGarden is set up | "Open NodeGarden" port-80 link, plus "NodeGarden reported ready at <time>." Never a redirect or a live-health claim. |
| `retryable_failure` | warning amber, steady | NodeGarden couldn't finish starting | The plain reason, "NodeGarden will try again automatically", keep powered. Technical details say systemd owns the retry. D4.4.2.1 adds a **Try again** button when the D4.3.1 helper's own predicates allow it (see below). |
| `terminal_failure` | warning amber, steady | NodeGarden needs your attention | `payload_invalid`, `storage_growth_failed` and `storage_readonly` use the approved conservative media/data-preservation text verbatim. Any other case uses a fallback that makes no retry claim and says not to erase the storage card yet. |

Every failure whose record says `data_safe=false` adds "NodeGarden reported
that data on the storage card may not be safe." to the default view.

**Actions.** The verdict card has one `.actions` slot. D4.4.1 fills it in the
ready state with the port-80 link. D4.4.2.1 fills it in the retryable view
with **Try again**, but only when three things hold: the D4.3.1 helper's own
pure predicates, applied to the page's evidence, say ALLOW; the request Host
is a valid `<host>:8090`; and the browser supports `fetch`. The button talks
to the separate retry bridge on port 8091, because this page stays GET-only.
The bridge contract, the page behaviour and the copy ("Trying again…",
"NodeGarden is already trying again.", "Couldn't request a retry right now.
NodeGarden will still try again automatically.") are in
[APPLIANCE_RETRY_BRIDGE.md](APPLIANCE_RETRY_BRIDGE.md). That copy is
browser-local presentation, not appliance state (§7.4). D4.5's Wi-Fi
onboarding replaces the `waiting_for_network` next step. *(Amended by the
D4.5.2 authority freeze: Closed-Alpha Wi-Fi is provisioned at flash time by the
SD-prep tool, not from this page, so this page offers no Wi-Fi entry —
APPLIANCE_WIFI_ONBOARDING.md §14. Any change to the `waiting_for_network`
copy, such as mentioning SD re-prep, is separate presentation work and is not
frozen.)*

## 4.1 Presentation UX

The page is laid out like the frontend's first-run screen, without reusing
its code. The page embeds the two-leaf Alpha mark and the outlined Inter
650 wordmark inline, without a font or asset request. A status pill (dot plus
text label, with a screen-reader "Status:" prefix) precedes the headline, one
explanation and a bordered "What to do" card. Below that come the collapsed
Technical details disclosure and a read-only footer ("updates automatically,
last checked <local time>").

- **Tokens.** Colour, spacing, radius, motion and touch values mirror
  `frontend/src/styles/tokens.css` by role name. `color-mix()` tints are
  resolved to literals. Light and dark follow `prefers-color-scheme`. A
  contract test fails if a mirrored value drifts.
- **Liveness.** The dot breathes (the frontend's 1.8 s `overview-breathe`
  pattern) only in live states: preparing, starting, waiting and checking. A
  changed verdict settles in with the frontend's `overview-settle`. On the
  transition into ready, the mark plays `overview-pop` once and a polite live
  region announces the new headline. There are no percentages, countdowns,
  spinners or invented milestones.
- **Poll failure.** After two consecutive failed polls the page keeps the last
  rendered verdict. It stops the breathing indicator, shows "Can't reach your
  hub right now … the status above may be out of date", and keeps polling. A
  successful poll clears the notice.
- **Reduced motion.** `prefers-reduced-motion: reduce` disables every
  animation and transition.
- **Touch and focus.** The link and the disclosure summary are at least 44 px
  tall. Both show a visible 2 px focus outline.

## 5. Discovery and ports

- `http://nodegarden.local:8090/`: permanent guided/status surface;
- `http://<DHCP-IPv4>:8090/`: IPv4 fallback;
- explicit Ready link: the same hostname or IPv4 on port 80;
- no redirect, authentication, cookie, CORS, TLS or DNS-SD addition on 8090;
- port 8090 remains IPv4 `0.0.0.0:8090`, GET/HEAD only;
- D4.4.2.1: the retry bridge is IPv4 `0.0.0.0:8091`, called only by the page
  on the same host, with exact-origin CORS (APPLIANCE_RETRY_BRIDGE.md).

## 6. Security and non-goals

No POST endpoint, recovery action, retry scheduler, reboot, reset, factory
reset, Docker manipulation, filesystem repair, shell, SSH, credential, login,
configuration editor, Wi-Fi field, network scan or NetworkManager mutation is
part of D4.4.1.

The presentation pass adds one browser-side behaviour: the fixed inline
refresh script (APPLIANCE_BOOTSTRAP_CONTRACT §8). Its CSP is
`script-src 'sha256-<PAGE_SCRIPT>'` and `connect-src 'self'`; every other
directive stays `'none'` as before. The script's only request is
`GET /` with `credentials: 'omit'`, `cache: 'no-store'` and
`redirect: 'error'`. It uses no storage, `eval` or HTML-string insertion. It
moves nodes only from a `DOMParser` document of the same server-rendered page,
where every record value is already escaped. To revert to the script-free page,
delete `PAGE_SCRIPT`, restore the unconditional meta refresh and drop the two
CSP directives.

The physical D4.4.1 qualification covered the page as it was before this
pass. Its repository record is the payload pin `d4.4.1-f2425757` in
`scripts/appliance/payload/identity.pin` (commit `a6c5535`). The pin's comment
describes that payload as carried by the guided first-boot image that passed
static and physical qualification. The repository
records no evidence seal for that run. The changed page was then built into the frozen D4.4.2 image and checked
in a real browser there. That check was Firefox 155 only, and it exercised
only the states listed in §7.7.

D4.4.2.1 adds the second browser-side behaviour, for a valid `<host>:8090`
only: a second hash-pinned inline script (`retry_action.SCRIPT`) and the one
bridge origin `http://<host>:8091` in `connect-src`. An invalid Host keeps
the CSP above exactly. The narrow privileged adapter on 8091 is the retry
bridge (APPLIANCE_RETRY_BRIDGE.md); D4.4.2 qualified it physically, including
one real-browser Try again in Firefox 155 (APPLIANCE_RETRY_BRIDGE.md §11). D4.5 owns
Wi-Fi provisioning, AP/captive portal behavior, credentials, scanning,
NetworkManager mutation, validation and rollback. A device with no reachable
LAN address cannot show this browser page until D4.5 supplies a path.
*(Amended by the D4.5.2 authority freeze: in Closed Alpha that path is
flash-time provisioning, APPLIANCE_WIFI_ONBOARDING.md §14–§19. There is no AP
or captive portal, and none is reachable from this page. Authenticated
setup-AP recovery is deferred as D4.5.2b.)*

## 7. Guided First-Boot lifecycle (D4.4.3)

This section is the single authority for three things: when Guided First Boot
is complete, who owns each piece of related state, and what a reboot does.
Other documents point here instead of restating it. D4.4.3 added tests and
documentation only. No runtime or browser byte changed.

### 7.1 Completion

> The Guided First-Boot presentation is complete for the current boot when
> authoritative current-boot appliance status is READY.

"Authoritative current-boot appliance status" is the D4.0 effective state that
`status.resolve` selects for the live boot id. READY can only come from a
volatile `/run/nodegarden-appliance/status` record that carries the live
`BOOT_ID`. The convergence worker publishes it (`SOURCE=converge`) after its
local API-health and UI gates pass. READY is a point-in-time observation, not
live health (APPLIANCE_STATUS_CONTRACT decision D-4).

There is no persistent "first boot complete" marker. Nothing else may own READY
or Guided First-Boot completion.

### 7.2 Owners

| State | Owner | What it is | What it is not |
|---|---|---|---|
| `/var/lib/nodegarden-appliance/bootstrap-complete` | convergence worker. It is written once the installer succeeds, before the health gate. | Persistent installer-success marker. It selects the later-boot convergence path. | Readiness. The Guided First-Boot verdict. |
| `/run/nodegarden-appliance/status` with `STATE=ready` | convergence worker, the only publisher | The authoritative current-boot completion and readiness verdict. Volatile, and proven again on every boot. | Persistent. Evidence about any other boot. |
| "Open NodeGarden" | 8090 page (`service.render_page`) | A link to the normal UI on port 80 of the same host | A state transition. Anything persisted. |
| Hub `hub_settings.first_run_completed_at` | Hub (`POST /api/setup-state/complete`, the "Start setup" action) | Downstream Hub onboarding | Appliance Guided First Boot. Appliance readiness. |

The 8090 page and the retry bridge never read `bootstrap-complete` or the Hub
database. Nothing on the appliance side reads or writes Hub first-run state.
`hub/tests/test_appliance_first_boot_lifecycle.py` asserts these boundaries
against the known source files.

### 7.3 State model

These are the D4.0 states as the §2 presentation shows them. The "Moves on"
column names what moves each state; the page moves nothing.

| Step | Authority | Page | Moves on when |
|---|---|---|---|
| Checking | no current-boot record (`unknown`) | Checking on your NodeGarden | the worker publishes |
| Preparing / waiting | `preparing`, `waiting` | Preparing your NodeGarden | the worker publishes `starting` or a failure |
| Starting | `starting`, with an optional auxiliary refinement (Waiting for network, §2) | Starting NodeGarden | the worker publishes `ready` or a failure |
| Ready | current-boot `ready` | NodeGarden is set up, with **Open NodeGarden** | nothing more this boot: complete (§7.1) |
| Retryable failed | `failed`, `retryable=true`, `action_required=none` | Couldn't finish, with **Try again** only when the helper's own predicates allow it (§4) | automatic retry or retry request |
| Non-retryable failed | any other `failed` | Needs attention | nothing in this boot: exits 20–23 are `RestartPreventExitStatus`. The next boot runs convergence again. |
| Retry request | Try again → bridge `:8091` → D4.3.1 helper → `systemctl start` of convergence | the failure, plus the browser-local note (§7.4) | the worker publishes |
| Automatic retry | systemd `Restart=on-failure`, `RestartSec=60s` | the failure, unchanged | the worker publishes |
| Navigation to Hub | the Open NodeGarden link | the page is left behind | Hub onboarding ("Start setup") is the Hub's own |

A retry, manual or automatic, is another run of the same worker. The marker
rule of §7.5 decides whether that run takes the fresh path or the later-boot
path.

### 7.4 No recovering state

- There is **no** authoritative `recovering` state. D4.0 has six states and the
  page has seven presentation keys. None of them means recovering.
- "Trying again…" is **browser-local presentation only**. The retry script
  writes it into the note outside the verdict after the bridge answers `202`.
  The server never renders it, and `/api/status` has no field for it.
- Browser-local presentation never manufactures appliance state. The script
  never writes the verdict. Every state after a click comes from a
  server-rendered `GET /`. Until the worker publishes, the page keeps showing
  the failure.

### 7.5 Reboot and re-entry

- `/run` is tmpfs, so current state is boot-scoped. A reboot empties it,
  including the volatile status record and the retry helper's cooldown
  reservation in `/run/nodegarden-appliance-recovery`.
- A record from an earlier boot never establishes current state. That holds
  for READY and for FAILED, and for records from either tier. Until
  convergence reports in the new boot, the page shows Checking. The earlier
  record is at most history in Technical details
  (APPLIANCE_STATUS_CONTRACT §6, *Reboot semantics*).
- The helper's manual-retry cooldown is per boot.
- Every boot proves READY again. The timer starts convergence
  (`OnBootSec=15s`).
  - With a valid `bootstrap-complete`, the worker takes the later-boot path:
    `starting`, `docker compose up -d --pull never`, the same health/UI gate,
    then `ready`. It never reruns the installer.
  - Without the marker, it takes the fresh path from `preparing`.
- Same-boot re-entry follows the same rule, whether it comes from systemd's
  automatic retry or from Try again. A health or UI timeout after the marker
  was committed therefore re-enters by the later-boot path.
- Hub state, including `first_run_completed_at`, survives reboots under
  `/opt/nodegarden/data` and takes no part in any of this.

Covered by `hub/tests/test_appliance_first_boot_lifecycle.py`:

- journeys J1 (happy path) and J2 (retry path);
- the reboot cases R1–R7: fresh boot, reboot while preparing, reboot from a
  retryable failure, reboot right after an accepted retry, reboot during
  convergence, reboot after READY before Open NodeGarden, and reboot after
  entering the Hub.

The worker re-entry tests (`test_d4_4_3_*`) are in
`hub/tests/test_appliance_firstboot.py`.

### 7.6 Open hardening and owners

These items are recorded here and not fixed in D4.4.3. None of them blocks
D4.4.3.

| Item | Owner |
|---|---|
| H1: on a fresh-path retry after the images are loaded, the capacity gate still requires `LOAD_BYTES` + 1 GiB free, so small media can turn a retry into a terminal `capacity_refused` | D5 supported-media contract, which sets the minimum blank-media size. Any edge case left after that goes to A0. |
| H2: marker present but `/opt/nodegarden/docker-compose.yml` missing. The later-boot path ends in the generic finalizer (retryable `unexpected_worker_failure`). The normal flow cannot produce this, because the marker is written only after the installer, which installs that file, has succeeded. | A0 hardening |
| H3: the Open NodeGarden fallback for a Host that is neither mDNS nor IPv4 is `http://nodegarden.local/` | D4.6 end-to-end and discovery coverage |
| H4: READY is point-in-time | accepted decision D-4; no action |
| H5: a worker killed by a signal can leave a transient record showing until systemd restarts it | A0 hardening |
| Chromium; a phone browser; the hostname × raw-IPv4 matrix | D4.6 end-to-end |
| The real helper-cooldown `429` on PID1; `TasksMax=16` under load; polkit negative verbs | A0 |
| Bridge stopped, as seen in a browser | optional coverage |

### 7.7 Evidence and provenance

D4.4.3 creates no new physical evidence. It needs no image rebuild and no
requalification, because `scripts/` is byte-identical to the D4.4.2 commit
`eb21bdadc084bccab04974f34885d86240a9065d`.

The qualified artifact is still the frozen D4.4.2 image:

```text
COMPRESSED_SHA256   = 1bc1e635fccb06fe7ddb3e8891b84cf6155c81844b5d9c9340de1f4f27e6c0d0
UNCOMPRESSED_SHA256 = fe76c540c216df1312270377502f87edbf873bc16b042c7f5257714fe2a258c9
```

It was built from source tree `6f5baec8e691c6da37efe10bb02dc0621cae939e` (base
`a6c5535`), not from any later tree. The installed runtime files are
byte-identical at `eb21bda`, where only the host-side qualifier differs
(APPLIANCE_RETRY_BRIDGE.md §11).

The physical browser authority is the D4.4.2 Q-K run: **Firefox 155 on a real
Raspberry Pi 4, running the frozen D4.4.2 image**, merged Q-K seal
`bdcf66cdcacb50aef5f16428e4147d6c89e6b73c24bb89eed6d22b8bd93a3b69`. The run
covered:

- the retryable `docker_unavailable` page with Try again;
- the browser-local "Trying again…";
- the return to the Ready page after authoritative READY.

In the final clean recheck on the reflashed image (raw readback `fe76c540…`),
Open NodeGarden reached the Hub. §11 records no separate seal for that
recheck. None of these results extends to Chromium, Android or phone
browsers, or any other browser.
