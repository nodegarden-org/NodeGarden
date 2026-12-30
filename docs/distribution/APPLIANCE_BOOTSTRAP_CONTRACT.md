# NodeGarden — Appliance Bootstrap Status Contract (D4.1a, D4.1b)

Stand: 2026-09-15 (D4.1a: isolated bootstrap status service; D4.1b: appliance
integration and early discovery)

> **Scope.** This document is authoritative for the bootstrap status service:
> a read-only, early-boot HTTP surface that tells someone with only a browser
> what can safely be known about the appliance. It answers:
>
> *What can an external user safely know about this appliance during early boot?*
>
> It does **not** answer what the appliance should change or repair. The
> service is observational only. It never repairs, mutates, restarts, retries,
> configures or deletes anything.
>
> D4.4.1 changes only the human presentation and adds a strict boot-scoped
> auxiliary network observation. `/api/status`, D4.0 resolution and every D4.1
> derivation remain unchanged; see
> [APPLIANCE_FIRST_BOOT_PRESENTATION.md](APPLIANCE_FIRST_BOOT_PRESENTATION.md).
>
> It consumes the D4.0 status contract
> ([APPLIANCE_STATUS_CONTRACT.md](APPLIANCE_STATUS_CONTRACT.md)) and does not
> amend it. Where this document and D4.0 appear to disagree, D4.0 wins.

Implementations:

| Part | File |
|---|---|
| Evidence reader and resolver | `scripts/appliance/bootstrap/evidence.py` |
| D4.4.1 auxiliary network reader | `scripts/appliance/bootstrap/network.py` |
| HTTP service and human page | `scripts/appliance/bootstrap/service.py` |
| Inline WebP artwork | `scripts/appliance/bootstrap/growth.css` |
| systemd unit | `scripts/appliance/bootstrap/nodegarden-appliance-bootstrap.service` |
| Static service identity | `scripts/appliance/bootstrap/nodegarden-appliance-bootstrap.sysusers` |
| Early identity unit (D4.1b) | `scripts/appliance/bootstrap/nodegarden-appliance-identity.service` |
| Image installation (D4.1b) | `scripts/appliance/stages.sh`, `stage_install_firstboot` |
| Image qualification (D4.1b) | `scripts/appliance/qualify-appliance-image.sh` |
| Contract tests | `hub/tests/test_appliance_bootstrap_contract.py` |
| Stage and image tests (D4.1b) | `hub/tests/test_appliance_firstboot.py`, `hub/tests/test_appliance_image_builder.py` |

**Installed by D4.1b.** D4.1a installed nothing. D4.1b installs the service,
the D4.0 reader it consumes and the early identity unit into the D3.4
first-boot and D3.5 hygiene image profiles, and enables both units (§11, §13).
The only change to accepted D4.1a service behaviour is the request timeout
(§9).

---

## 1. Authority: recovered vs newly ratified

The D4.1 design is only partly recoverable from the repository. This document
keeps the two apart so a later reader does not mistake a D4.1a choice for older
authority.

### 1.1 Recovered architecture (from D4.0)

These are written into D4.0 (§4.1, §7, §8, the implementations table and the
`status.py` docstrings) and hold as recovered authority:

* D4.1 is **the bootstrap service**, implemented in **Python**.
* It is a **read-only, early-boot** status surface: "the one component whose
  whole job is to stay answerable when everything else has failed".
* It **consumes D4.0** through the Python read-model (`status.resolve`), and
  never writes status. The writer path is D4.2.
* It is **independent of the Docker stack**: it must answer when Docker, the
  Hub and the payload are absent or broken.
* Converge **exit 21** may serve as current-boot fallback evidence when neither
  status tier carries a current record; it is runtime evidence only (D4.0 §7).
* A selected `ready` is **not proof of current usability** (D-4).
* Recovery actions are D4.3; browser UX and product copy are D4.4.

### 1.2 Newly ratified in D4.1a

None of these exist in earlier authority. They are **D4.1a engineering
decisions**, ratified here:

| Decision | Value |
|---|---|
| Port and bind | `0.0.0.0:8090`, TCP, IPv4 |
| Routes | `GET`/`HEAD` on `/`, `/api/status`, `/health` |
| Service liveness | `/health` is about this service, never the appliance |
| Live verification | `live_verified` is `false` on every response (§6) |
| Human page | self-contained HTML; one hash-pinned in-place refresh script (5 s GET of `/`), `<noscript>` meta refresh fallback (§8) |
| API envelope | `nodegarden-appliance-bootstrap/1`, D4.0 vocabulary only (§7) |
| Storage mapping | exit 21 **and** a valid active marker → `storage_growth_failed`; otherwise no specific reason (§5) |
| Unit name | `nodegarden-appliance-bootstrap.service` |
| Port 80 | unchanged; `PORT80_DECISION=KEEP_8090_FOR_NOW` |

**The `ready` wording is a change of approach from D4.0's literal text.** D4.0
§4.1 says D4.1 "must combine the selected record with live checks before
telling a user that the appliance is currently usable". D4.1a performs no live
checks. It therefore **never tells a user the appliance is currently usable**:
the contract's intent is kept by making the overclaim impossible, not by adding
polling. `live_verified` is the extension point for a later increment that does
check.

### 1.3 Newly ratified in D4.1b

None of these are recovered D4.0 history, and none are D4.1a choices. They are
**D4.1b design decisions** (design disposition `D41B_DESIGN_READY`), ratified
here:

| Decision | Value |
|---|---|
| Primary discovery | `http://nodegarden.local:8090/` |
| Discovery fallback | `http://<DHCP-IPv4>:8090/` |
| Hostname owner | early runtime identity unit, `nodegarden-appliance-identity.service` (`HOSTNAME_OWNER=MOVE_TO_EARLY_BOOT`) |
| Sealed image hostname | upstream's, unchanged; `nodegarden` is set only at runtime |
| DNS-SD | none (`DNS_SD_REQUIRED=NO`, `DNS_SD_TYPE=NONE`) |
| Port 80 | unchanged (`PORT80_DECISION=KEEP_8090`) |
| HTTP availability | 3-second socket timeout per connection; 16-request cap unchanged |
| IP version | IPv4-only HTTP for Closed Alpha |
| Bootstrap ordering | `Before=docker.service nodegarden-appliance-converge.service`, ordering only |
| Closed Alpha limit | one appliance per broadcast domain |

D4.1a's `PORT80_DECISION=KEEP_8090_FOR_NOW` is superseded: port 8090 is the
bootstrap surface's permanent home, not an interim one.

### 1.4 D4.1b static-service-identity runtime repair

D4.1a originally selected `DynamicUser=yes`. Runtime qualification on the
NodeGarden Debian 13/systemd 257 VM proved that this identity could not finish
the system-bus `Hello`: the system `dbus-daemon` could not resolve the
transient UID in its local NSS-bypass environment, closed the connection, and
left the existing read-only `systemctl show` evidence unavailable. This is the
authority for NodeGarden's Debian 13 image; it is not a claim that every
upstream systemd/D-Bus environment behaves identically.

D4.1b therefore uses the dedicated files-backed system identity
`nodegarden-bootstrap`, declared by the canonical sysusers entry
`nodegarden-appliance-bootstrap.sysusers`. It has an allocated (not fixed)
non-root UID/GID, its own primary group, `/` as its non-home, the packaged
non-login shell, a locked password, no supplementary groups and no
capabilities. The entry is installed under `/usr/lib/sysusers.d`, and the
account is materialized into `/etc/passwd` and `/etc/group` during the offline
image build from that one config. Boot availability does not depend on
`systemd-sysusers.service` deciding to run; that service remains only an OS
backstop. Repeat real-systemd VM acceptance of the implemented repair is still
pending.

---

## 2. Non-goals

D4.1a does none of the following, and no code path in it can:

* write any D4.0 record, under any `SOURCE`, including `bootstrap`;
* start, stop, restart, reload or re-trigger any unit, convergence included;
* call Docker, the Hub, MQTT, InfluxDB or nginx, or probe the network;
* change the hostname, the network, the firewall or storage;
* delete, rewrite, rename or "repair" any evidence file;
* accept any method other than `GET` and `HEAD`;
* authenticate, or serve TLS;
* bind port 80, proxy or redirect to it;
* publish anything over Avahi / DNS-SD (D4.1b ratified ordinary mDNS host
  resolution only, §13);
* derive `preparing`, `waiting`, `starting` or `ready` from anything but a
  D4.0 record.

The early identity unit D4.1b adds (§11) is a separate unit with one job. The
service itself still changes nothing, the hostname included.

---

## 3. Evidence sources

The complete read set. Nothing else is read.

| Source | Path / query | Role |
|---|---|---|
| D4.0 volatile tier | `/run/nodegarden-appliance/status` | via `status.resolve` only |
| D4.0 persistent tier | `/var/lib/nodegarden-appliance/status` | via `status.resolve` only |
| Boot id | `/proc/sys/kernel/random/boot_id` | required by `status.resolve`; one trailing LF removed (P-5) |
| Growth-failure marker | `/var/lib/nodegarden-appliance/rootfs-growth-failure` | qualifies exit 21 only (§5) |
| Converge unit | `systemctl show --no-pager --no-ask-password --property=LoadState,ActiveState,SubState,Result,ExecMainStatus -- nodegarden-appliance-converge.service` | current-boot fallback evidence |
| D4.0 read-model | `status.py`, loaded by explicit path | the D4.0 implementation itself |

Every path and the `systemctl` command are fixed when the collector is
constructed. **No request value becomes a path, an argument or a command.**

Every file is read the way `status.read_record` reads a tier: `O_RDONLY |
O_NOFOLLOW | O_NONBLOCK`, `fstat` on the descriptor, only a regular file,
bounded (4096 bytes; 64 for the boot id). A symlink, FIFO, directory, device or
socket is refused and never hangs the reader.

The `systemctl` query runs without a shell, with a fixed argument vector, a
minimal environment, `stdin` closed, and a 2-second timeout. `show` reads
properties; it changes nothing.

Evidence is re-read on every request. There is no evidence cache, so a record
published mid-boot is visible on the next refresh.

---

## 4. Resolution and precedence

```text
1. D4.0 effective status = status.resolve(volatile, persistent, boot_id)
   D4.0's precedence applies unchanged, including D-3
   (same-boot persistent failed > current unknown).

2. If the D4.0 effective state is anything other than `unknown`
   → that is the answer. No derivation is attempted. Converge-unit and marker
     evidence cannot override, refine or re-reason a D4.0 state.

3. If the D4.0 effective state is `unknown`, converge-unit evidence may derive
   a failure, in this order:

   3a. positive specific failure evidence
       converge unit LoadState=loaded, ActiveState=failed, Result=exit-code,
       ExecMainStatus=21
       AND a strictly valid growth-failure marker with ACTIVE=true
       → state=failed  reason=storage_growth_failed

   3b. generic failure evidence
       converge unit LoadState=loaded, ActiveState=failed, Result=exit-code,
       ExecMainStatus ∈ {20, 21, 22, 23}
       → state=failed  reason=null

   3c. anything else → no derivation; the D4.0 `unknown` stands.
```

So, in order of strength:

```text
D4.0 specific state  >  3a specific failure  >  3b generic failure  >  D4.0 unknown
```

**Why only terminal exits.** `{20, 21, 22, 23}` is exactly the converge unit's
`RestartPreventExitStatus`. Any other failure is one systemd restarts, so it is
not evidence that setup has stopped. A unit in `activating`/`auto-restart`, or
failed by signal, timeout or start limit, derives nothing.

**Why no non-failure derivation.** A running converge unit does not prove
`preparing`: on an already-installed appliance the same unit is bringing up the
installed stack. D4.1a derives no transient state.

**There is no latch.** Nothing is remembered between requests. A later valid
specific D4.0 record supersedes a derivation on the next request, because rule 2
is evaluated first every time.

**A derivation is not a record.** It may carry `reason: null` with
`state: failed`, which D4.0 coherence forbids for a record. That is legal only
because D4.1 never writes it. It is reported under `evidence.derived`, and
`resolved_from` says `converge_evidence`, so nothing can mistake it for a
published record. A derivation asserts nothing it has not proven:
`action_required` and `retryable` are `null`, `data_safe` is `unknown`.

**Degraded inputs.** Each of these becomes a note and a more conservative
answer, never an error response:

| Condition | Effect |
|---|---|
| `status.py` missing or broken | synthetic `unknown` (identical to D4.0's for two absent tiers); note `status_module:unavailable`; loading is tried again next request |
| boot id unreadable or not canonical | synthetic `unknown`; `boot_id: null`; note `boot_id:<code>` |
| a D4.0 tier missing, malformed, stale | whatever `status.resolve` says; its own notes preserved |
| `systemctl` missing, failing, hung, garbled | no converge evidence; no derivation; note `converge_unit:<code>` |
| marker missing, malformed, partial, inactive | no specific reason; note `rootfs_marker:<code>` |
| marker valid but not paired with exit 21 | no derivation from it; note `rootfs_marker:not_current_evidence` |

---

## 5. Storage-failure mapping

Converge exit **21** (`CAPACITY_EXIT`) is raised for root-growth refusal **and**
for insufficient free space, undeterminable free space and geometry-command
failure. Exit 21 alone is therefore **not** a storage-growth diagnosis.

| Evidence | Result |
|---|---|
| exit 21 + valid marker, `ACTIVE=true` | `failed` / `storage_growth_failed` |
| exit 21, marker absent | `failed` / `null` |
| exit 21, marker malformed, partial or `ACTIVE`≠`true` | `failed` / `null` |
| valid marker, no terminal exit 21 | no derivation |
| exit 20, 22 or 23 (with or without a marker) | `failed` / `null` |

`storage_io_failed` and `storage_readonly` are never produced by D4.1a. Nothing
it observes gives positive evidence for either.

### Marker parsing is strict

The marker is accepted only if it is exactly what the accepted convergence
worker's `write_rootfs_growth_failure` writes:

* all 14 keys present, each once, no other key, no blank or comment line;
* LF framing, final LF required, no other line break, printable ASCII;
* `SCHEMA=nodegarden-appliance-rootfs-failure/1`, `ACTIVE=true`,
  `FAILURE=ROOT_FILESYSTEM_GROWTH_INCOMPLETE`, `REQUIRED_FILESYSTEM_PERCENT=95`;
* `ATTEMPTS` and `PARTITION_END_TOLERANCE_BYTES` unsigned integers;
  byte fields unsigned integers or `unknown`; device fields `/dev/…` or
  `unknown`; `OBSERVED_UTC` a calendar-valid timestamp or `unknown`.

Anything else is refused, and a refused marker's content is never passed on.
Malformed evidence can only make the answer less specific, never more.

The marker carries no boot id and is cleared only on paths convergence reaches,
so it can outlive its condition. It is **never** current evidence on its own;
it only qualifies a current-boot exit 21, which systemd holds in `/run`-backed
runtime state.

---

## 6. `live_verified`

`live_verified` is `false` on every `/api/status` response and shown on every
page. D4.1a performs no Docker, Hub, MQTT, InfluxDB, nginx or network check, so
nothing it returns is live-verified. It may become `true` only in a later
increment that actually performs an explicitly authorised live verification,
and only for what that verification covered.

---

## 7. HTTP API

Every response carries `Cache-Control: no-store`, `X-Content-Type-Options:
nosniff`, `Referrer-Policy: no-referrer` and a `Content-Security-Policy` of
`default-src 'none'` (page exceptions in §8). No cookies, no redirects, no CORS, no
request body is read, and no request is logged. The `Server` header is the
service name only. HTTP/1.0; the connection closes after each response.

| Request | Status | Body |
|---|---|---|
| `GET /health` | 200 | `{"status":"ok"}`, `application/json` |
| `GET /api/status` | 200 | status document, `application/json` |
| `GET /` | 200 | HTML page, `text/html; charset=utf-8` |
| `HEAD` on any of the above | same as `GET` | headers only, same `Content-Length` |
| any other path | 404 | `404 Not Found` (text) |
| any method other than `GET`/`HEAD` | 405 | `405 Method Not Allowed`, `Allow: GET, HEAD` |
| a request the server cannot parse | 4xx from the HTTP parser | fixed text such as `400 Bad Request`, no request echo |
| an internal error | 500 | `500 Internal Server Error`, no traceback |

A query string is ignored; routing is on the exact path. The standard-library
parser collapses a leading `//` to `/` before routing. A request line that
never establishes an HTTP version is answered HTTP/0.9-style by that parser:
the same fixed error text, without a status line or headers.

### `/health` — this service, not the appliance

`/health` is about this service. `/api/status` is about the appliance.

`/health` reads no evidence and returns `200 {"status":"ok"}` whenever the
process can answer. It never reflects appliance state. If the process cannot
answer, the connection fails, and that is the signal.

### `/api/status`

Always `200` when a document can be rendered, including when every evidence
source is absent, unreadable or malformed. HTTP status describes the HTTP
exchange; appliance state is in the body.

```jsonc
{
  "schema": "nodegarden-appliance-bootstrap/1",
  "observed_utc": "2026-09-15T08:41:07Z",   // when this service read the evidence
  "boot_id": "4f1c2a6e-…",                   // null if not read and accepted
  "live_verified": false,                    // always false in D4.1a (§6)

  // The resolved answer (§4). D4.0 vocabulary and D4.0 value spellings.
  "state": "unknown",                        // one of D4.0 STATES
  "reason": null,                            // one of D4.0 REASONS, or null
  "action_required": null,                   // "none"|"optional"|"required"|null
  "retryable": null,                         // "true"|"false"|null
  "data_safe": "unknown",                    // "true"|"false"|"unknown"
  "resolved_from": "none",                   // "status_record"|"converge_evidence"|"none"

  // status.Effective, verbatim: every field, nothing renamed or recomputed.
  "appliance": {
    "state": "unknown", "origin": "synthetic", "reason": null,
    "action_required": null, "retryable": null, "data_safe": "unknown",
    "source": null, "detail": null, "since_utc": null, "updated_utc": null,
    "history": null,                         // a status.Record, or null
    "notes": ["volatile:absent", "persistent:absent"]
  },

  // What D4.1 read on its own account.
  "evidence": {
    "converge_unit": {                       // null if unavailable
      "load_state": "loaded", "active_state": "failed", "sub_state": "failed",
      "result": "exit-code", "exec_main_status": 21
    },
    "rootfs_growth_failure": {
      "present": true, "valid": true, "error": null,
      "failure": "ROOT_FILESYSTEM_GROWTH_INCOMPLETE",
      "observed_utc": "2026-09-15T08:40:00Z", "attempts": "120"
    },
    "derived": null,                         // non-null only when appliance.state is unknown
    "notes": ["converge_unit:unavailable"]
  }
}
```

Rules, each enforced by test:

1. `appliance` has exactly the fields of `status.Effective`. Adding a field to
   D4.0 fails the D4.1 conformance test until the envelope agrees.
2. `evidence.derived` is `null` whenever `appliance.state` is not `unknown`.
3. When `derived` is `null`, the top-level answer equals `appliance`'s.
4. `state` and `reason` are always D4.0 values (or `null` for `reason`).
5. `null` is never converted to `false`/`"none"`, and `unknown` is never
   converted to `true`/`false`.
6. Tri-state values keep D4.0's string spellings (`"true"`, `"false"`,
   `"unknown"`) rather than JSON booleans, so `unknown` has a place to live.

Naming: the conceptual field "observed at" is `observed_utc`, matching D4.0's
`updated_utc` and `since_utc`.

---

## 8. HTML page semantics

`GET /` renders its authoritative fields from the `/api/status` document. The
only additional input is D4.4.1's auxiliary network observation, which may
refine an authoritative `starting` into the presentation label "Waiting for
network" under the separate presentation contract. It never changes the API
or its authority. The page is not the Hub frontend and must not become it.

The UTF-8 document is self-contained. It uses the system font stack, inline
brand paths, the embedded Hub favicon and the ten NodeGarden growth illustrations in `growth.css`.
The service reads this fixed sibling once when it starts. Missing artwork
leaves the text and actions usable. The image builder and qualifier require
the file and verify it against the source. The page has no external assets,
forms or input fields. Theme, disclosure and copy controls work locally.
The ready link and the optional retry action retain their existing targets.

`img-src data:` permits the embedded WebP and favicon data URLs. No network image origin
or new route is allowed. The refresh script sets `X-NodeGarden-Refresh: 1`
on its existing GET so the response omits just the artwork stylesheet. The
original document already has all stage and pose selectors. A full request,
including a no-script reload, always gets the artwork. The header never
selects a file or affects the verdict, status API or retry eligibility.

Refresh (amended by the D4.4.1 presentation pass): the page carries exactly
one fixed inline script, `service.PAGE_SCRIPT`, allowed by its SHA-256 hash
in `script-src` and by `connect-src 'self'`. Every five seconds it re-fetches
`/` with GET and swaps the rendered status and Technical details regions in
place. It reads no JSON, renders nothing itself, stores nothing and makes no
other request. A page without script support gets the previous behaviour from
`<noscript><meta http-equiv="refresh" content="5"></noscript>`. Before this
amendment the page had no JavaScript at all. The amendment exists because a
whole-page reload every five seconds collapsed the disclosure, reset keyboard
focus and restarted screen-reader reading.

The maintainer accepted this amendment as an intentional contract change,
under these binding rules:

- The script is presentation-only progressive enhancement. It is never status
  authority. The server-rendered `GET /` response is the only renderer and is
  complete, truthful and usable without JavaScript.
- Its only request is a same-origin, read-only `GET /`. It sends no `POST`,
  `PUT`, `PATCH` or `DELETE`, mutates no state, and offers no Docker, recovery
  or network control.
- It loads no external script or resource. `script-src` is exactly the one
  SHA-256 hash of the fixed inline script and never contains `'unsafe-inline'`
  or `'unsafe-eval'`; no other directive contains `'unsafe-eval'`.
  `connect-src` is `'self'` only. `style-src 'unsafe-inline'` is the existing
  allowance for the page's inline stylesheet, not for script.
- Without JavaScript, the `<noscript>` meta refresh keeps working.
- Its only purpose is to keep continuity, disclosure and focus state and
  accessibility intact while the same server-authoritative status changes.

D4.4.2.1 amendment (physically qualified in D4.4.2; APPLIANCE_RETRY_BRIDGE.md
§11). For a request whose
single `Host` is a valid `<mDNS name or IPv4>:8090`, and only then, the page
may carry a second fixed inline script, `retry_action.SCRIPT`, pinned by its
own hash, and `connect-src` gains exactly `http://<host>:8091`. That script
POSTs `{}` to the separate retry bridge and writes only a status note. It
never renders a state, and every state still comes from `GET /`. The
**Try again** button appears in the retryable view only when the D4.3.1
helper's pure predicates, applied to this page's evidence, allow it. This
service itself still answers only `GET` and `HEAD`, runs only `systemctl show`
and mutates nothing. `/api/status` is unchanged. All retry-aware code lives in
`bootstrap/retry_action.py`; see APPLIANCE_RETRY_BRIDGE.md §9.

The page leads with a plain-language verdict: the product identity, a short
status label, a headline, one explanation and one "What to do" instruction.
Only in the reported-ready state does that instruction include the port-80
link. Every recorded value sits in the collapsed Technical details `<details>`
block: the past-tense status sentence, authoritative state, reason code,
action needed, data safety, retry guidance (only when known), record and
observation times, live-check status, origin, source, `DETAIL`, notes,
converge unit state, derivation and boot id. `DETAIL` is operator text. It is
never the headline and never appears in the default view. One exception: a
failure whose record reports `data_safe=false` also says so in the default
view.

| Value | Rendered as | Never rendered as |
|---|---|---|
| `state: ready` | "NodeGarden reported ready at 2026-09-15 08:41:07 UTC." | "NodeGarden is ready / running / healthy / usable" |
| every record state | "At <time>, NodeGarden reported that …" (past tense) | a present-tense claim |
| `resolved_from: none` | "No current status record is available, so this page cannot tell yet what NodeGarden is doing." | reassurance |
| derived `failed` | "The NodeGarden setup service stopped with an error during this boot. No status record describes this boot." + "The specific cause is not known." if `reason` is null | a named reason |
| `action_required: null` | "Not known yet" | "No action required" |
| `retryable: null` | no retry guidance at all | "try again" / "do not try again" |
| `data_safe: unknown` | "Unknown" | "Safe" / "Not safe" |
| `live_verified: false` | "Live check: Not performed … current health has not been checked by this page." | omitted |

Authoritative presentation details remain derived from `STATE` and `REASON`
only (D4.0 P-1). D4.4.1 additionally permits a valid current-boot auxiliary
network observation to refine only the `starting` label and guidance. The
ratified product copy and fail-closed precedence are in
`APPLIANCE_FIRST_BOOT_PRESENTATION.md`.

---

## 9. Error behaviour

The service exists for degraded environments. A missing, malformed, stale or
inaccessible D4.0 record, a missing or broken `status.py`, an unreadable boot
id, unavailable or hung `systemctl`, and a malformed marker all yield `200` with
a conservative answer and a note (§4). An unexpected internal error yields a
fixed `500` body with no traceback. Handler exceptions are not logged per
request.

Bounds: at most 16 concurrent requests (further connections are closed
unanswered), a 3-second socket timeout per connection (D4.1b; 10 seconds in
D4.1a), the stdlib request-line and header limits, no request body read. A
connection that opens and never finishes its request is closed unanswered when
the timeout expires, and its slot is released.

The timeout bounds each socket read, not a whole request: a client that keeps
sending a byte inside every 3 seconds holds its slot for longer. Sixteen such
clients on the LAN can keep the page unavailable while they persist. That is a
known Closed Alpha limit of a LAN-only surface and is not solved here.

**The limit that no software removes** (D4.0 §7): a storage failure severe
enough to stop this service from executing cannot be surfaced by it. If the
kernel cannot read the root filesystem, nothing answers on 8090, and the user
sees a device that does not respond.

---

## 10. Security posture

* **Read-only.** No file is opened for writing, created, renamed, deleted or
  re-moded. The only subprocess is the fixed `systemctl show` query (§3).
* **No request-controlled input** reaches a path, a command, an argument or the
  evidence reader. Routing is an exact match on three constant strings.
* **No mutation route.** Only `GET` and `HEAD` do anything; every other method
  is `405` before any evidence is read.
* **No outbound connection.** No Docker, Hub, MQTT, InfluxDB, nginx or network
  call. The server also skips the stdlib's reverse-DNS lookup at bind, which
  would otherwise stall on an early-boot device with no resolver.
* **No authentication, no TLS** — deliberately. There is no credential and no
  certificate at this point in the lifecycle, and the data is non-identifying
  (enums, timestamps, a boot id, unit state).
* **Unprivileged.** Port 8090 needs no capability.
* **No retry authority.** D4.4.2.1's Try again is a browser request to the
  separate retry bridge on 8091. This service neither proxies it nor holds
  any privilege for it (APPLIANCE_RETRY_BRIDGE.md).
* **Standard library only.** No package, no pip, no framework.

---

## 11. systemd model

`scripts/appliance/bootstrap/nodegarden-appliance-bootstrap.service` was a
**source template** in D4.1a. Since D4.1b it is installed to
`/usr/lib/systemd/system/` and enabled under `multi-user.target` in the D3.4
first-boot and D3.5 hygiene image profiles, together with
`nodegarden-appliance-identity.service` (§13).

### Ordering

```text
local-fs.target + dbus.service
  → nodegarden-appliance-identity.service    hostname := nodegarden
  → avahi-daemon.service                     publishes nodegarden.local
  → nodegarden-appliance-bootstrap.service   0.0.0.0:8090
  → docker.service, nodegarden-appliance-converge.service   (when started)
```

* `Wants=nodegarden-appliance-identity.service` and
  `After=network.target nodegarden-appliance-identity.service systemd-sysusers.service`.
  **Wanted, never
  required**: if the identity unit fails, the bootstrap service still starts and
  is reachable by IPv4 address. `network.target` is there for orderly
  shutdown. Binding `0.0.0.0:8090` needs no configured network, so there is no
  `Wants=network.target` and **no `network-online.target`**: waiting for a
  routable address would hide the service in exactly the "waiting for network"
  situation it must report.
* `Before=docker.service nodegarden-appliance-converge.service`. **Ordering
  only.** `Before=` pulls in nothing and requires nothing. When Docker (enabled
  for boot) and convergence (started by its timer) start anyway, the status
  surface is up first. The bootstrap service does not start them, does not wait
  for them, and does not fail when they fail or never start.
* **No activation or failure coupling** with `docker.service`,
  `nodegarden-appliance-converge.service` or its timer, the Hub, nginx, MQTT or
  InfluxDB: no `Requires=`, `Wants=`, `BindsTo=`, `PartOf=`, `Requisite=` or
  `After=` on any of them, and **no `ConditionPathExists`** on the payload. If
  convergence fails, the bootstrap service stays active and `:8090` keeps
  answering.
* `WantedBy=multi-user.target`. Unlike the converge unit, this unit belongs in
  `multi-user.target.wants`.
* `After=systemd-sysusers.service` documents lifecycle order only. There is no
  `Requires=` or other failure coupling, and runtime account creation is not
  the primary mechanism: the account already exists in the prepared image.

### Early identity unit (D4.1b)

`nodegarden-appliance-identity.service`:

| Directive | Value | Why |
|---|---|---|
| `Type=` | `oneshot`, with `RemainAfterExit=yes` | one action per boot |
| `ExecStart=` | `/usr/bin/hostnamectl set-hostname nodegarden` | the whole unit: no helper script, no state file |
| `After=` | `local-fs.target dbus.service` | a writable `/etc`, and the bus `hostnamectl` talks over |
| `Before=` | `avahi-daemon.service nodegarden-appliance-bootstrap.service` | Avahi publishes the hostname it reads when it starts |
| `TimeoutStartSec=` | `30s` | a oneshot is otherwise unbounded, and discovery waits for it |
| `WantedBy=` | `multi-user.target` | |

It carries **no `ProtectHostname=`** and no other sandboxing: its only job is to
change the hostname. It requires and pulls in nothing, and nothing requires it.
If it fails (a root filesystem that cannot be written, a bus that never
answers), the device keeps the upstream hostname, the bootstrap service still
starts and answers at `http://<DHCP-IPv4>:8090/`, and convergence is unaffected.

The mutation happens only on a running device. The sealed image keeps
upstream's hostname. On every later boot the name is already `nodegarden` and
the unit changes nothing. `install.sh --mode=appliance`, unchanged, then takes
its existing "Hostname already 'nodegarden'" path. Its own
`hostnamectl set-hostname` remains the owner for manual appliance-mode
installations, which have no identity unit.

`ProtectHostname=yes` on the **bootstrap** service is unaffected: that service
serves no hostname.

### Runtime

* `Type=exec`; `ExecStart=/usr/bin/python3 -I -B /usr/lib/nodegarden-appliance/bootstrap/service.py`.
  `-I` isolates the interpreter from environment and `sys.path` injection; `-B`
  prevents bytecode writes under the read-only root.
* `Restart=always`, `RestartSec=5s`, `StartLimitIntervalSec=0`: no exit status
  and no crash rate may latch the surface off.

### Hardening

`User=nodegarden-bootstrap`, `Group=nodegarden-bootstrap`,
`NoNewPrivileges=yes`, empty `CapabilityBoundingSet=` and
`AmbientCapabilities=`, `ProtectSystem=strict`, `ProtectHome=yes`,
`PrivateTmp=yes`, `PrivateDevices=yes`, `ProtectProc=invisible`,
`ProtectKernelTunables=yes`, `ProtectKernelModules=yes`,
`ProtectKernelLogs=yes`, `ProtectControlGroups=yes`, `ProtectClock=yes`,
`ProtectHostname=yes`, `RestrictNamespaces=yes`, `RestrictRealtime=yes`,
`RestrictSUIDSGID=yes`, `LockPersonality=yes`, `MemoryDenyWriteExecute=yes`,
`RemoveIPC=yes`, `SystemCallArchitectures=native`,
`SystemCallFilter=@system-service`, `RestrictAddressFamilies=AF_INET AF_INET6
AF_UNIX`, `UMask=0077`, `TasksMax=64`.

Compatibility decisions:

* **No `ProcSubset=pid`.** It hides `/proc/sys`, and with it the boot id that
  `status.resolve` requires. `ProtectProc=invisible` is kept.
* **No `ReadOnlyPaths=` / `ReadWritePaths=`.** `ProtectSystem=strict` already
  makes the evidence paths read-only. Naming `/run/nodegarden-appliance` or
  `/var/lib/nodegarden-appliance` would fail the unit at start, because neither
  exists early in boot; directories created later on the same filesystems stay
  visible.
* **`AF_UNIX`** is kept for the system bus that `systemctl show` uses. Property
  reads are permitted to unprivileged clients.
* `PrivateTmp=yes` and `PrivateDevices=yes` are compatible: no evidence lives in
  `/tmp` or `/dev`.

Removing `DynamicUser=yes` changes only how the unprivileged identity is
resolved. The complete explicit sandbox above remains in force. Runtime VM
forensics measured zero effective, permitted, bounding and ambient
capabilities, no writable application state, no login or shell-facing
privilege, no Docker group/access, and the same `systemd-analyze security`
exposure as the dynamic identity. No helper, root proxy, custom D-Bus policy or
polkit rule is part of this repair.

---

## 12. Requirements this contract places on D4.1b and D4.2

* **Install layout.** `service.py`, `evidence.py` and D4.4.1's auxiliary
  `network.py` reader in
  `/usr/lib/nodegarden-appliance/bootstrap/`, and D4.0's `status.py` and
  `lib.sh` in `/usr/lib/nodegarden-appliance/status/`. `evidence.py` locates
  `status.py` as `../status/status.py` relative to itself. D4.1b installs all
  four runtime files (§13); only convergence sources `lib.sh`.
* **Readable evidence.** The dynamic user reads only world-readable evidence:
  `/run/nodegarden-appliance` and `/var/lib/nodegarden-appliance` must be
  traversable (`0755`) and records `0644`. D4.0 pins the record mode but not the
  `/run` directory mode; D4.2 must create it `0755`.
* **Terminal-state publication.** D4.1a honours a D4.0 record over converge
  evidence. If D4.2 publishes `preparing` and the worker then exits without
  publishing `failed`, the page keeps showing the stale `preparing`. D4.2 must
  publish a terminal record before a terminal exit.

---

## 13. D4.1b: image integration and early discovery

D4.1b owns installation into the image, enablement, early identity, and
build-stage and qualification integration. Its decisions are in §1.3.

### The gap D4.1a left

`nodegarden.local` did not resolve during much of the window this service
exists for. The hostname was set only by `install.sh`, which the converge worker
runs after root growth, payload verification, the capacity gate and the image
load succeed, and the image deliberately does not preset it.
`_nodegarden-bootstrap._tcp` was never ratified (it exceeds the 15-character
DNS-SD service-name limit).

### Discovery

D4.1b moves hostname ownership to early boot without moving it into the image:

1. The sealed image still carries upstream's hostname, `machine-id =
   uninitialized` and no `/var/lib/dbus/machine-id`, so every card flashed from
   it starts clone-safe. The builder never writes `nodegarden`, and stage 90
   and the qualifier still refuse an image that says it.
2. On the running device, `nodegarden-appliance-identity.service` sets the
   hostname before Avahi starts (§11).
3. The packaged `avahi-daemon` publishes `nodegarden.local` by ordinary mDNS
   host resolution of the system hostname. No DNS-SD service is published and
   nothing is written under `/etc/avahi`.
4. The bootstrap service answers at `http://nodegarden.local:8090/`, and at
   `http://<DHCP-IPv4>:8090/` whether or not the name resolves.

### Product journey

```text
flash official image → insert SD → Ethernet → power
→ open http://nodegarden.local:8090/     early bootstrap status, refreshing
→ once NodeGarden has reported ready, select "Open NodeGarden" (http://nodegarden.local/)
```

When this journey is complete, what each state means, and what a reboot does
are defined once, in APPLIANCE_FIRST_BOOT_PRESENTATION.md §7. What has been
physically shown is scoped under *Qualification status* below.

Port 8090 is permanent. The bootstrap service keeps running after the Hub is
up, so the page stays reachable if convergence later fails. Port 80 remains the
normal UI, owned by the installed stack and unchanged. There is **no automatic
redirect** from 8090 to 80: a D4.0 `ready` is a past report, not live health
(§6), so it cannot justify sending a browser to a UI that may not answer.

### Installed layout

| Image path | From | Owner and mode |
|---|---|---|
| `/usr/lib/nodegarden-appliance/bootstrap/` | directory | `root:root 0755` |
| `/usr/lib/nodegarden-appliance/bootstrap/service.py` | `scripts/appliance/bootstrap/service.py` | `root:root 0644` |
| `/usr/lib/nodegarden-appliance/bootstrap/growth.css` | `scripts/appliance/bootstrap/growth.css` | `root:root 0644` |
| `/usr/lib/nodegarden-appliance/bootstrap/evidence.py` | `scripts/appliance/bootstrap/evidence.py` | `root:root 0644` |
| `/usr/lib/nodegarden-appliance/bootstrap/network.py` | `scripts/appliance/bootstrap/network.py` | `root:root 0644` |
| `/usr/lib/nodegarden-appliance/bootstrap/retry_action.py` | `scripts/appliance/bootstrap/retry_action.py` (D4.4.2.1) | `root:root 0644` |
| `/usr/lib/nodegarden-appliance/status/` | directory | `root:root 0755` |
| `/usr/lib/nodegarden-appliance/status/status.py` | `scripts/appliance/status/status.py` | `root:root 0644` |
| `/usr/lib/nodegarden-appliance/status/lib.sh` | `scripts/appliance/status/lib.sh` | `root:root 0644` |
| `/usr/lib/sysusers.d/nodegarden-appliance-bootstrap.conf` | `scripts/appliance/bootstrap/nodegarden-appliance-bootstrap.sysusers` | `root:root 0644` |
| `/usr/lib/systemd/system/nodegarden-appliance-identity.service` | `scripts/appliance/bootstrap/` | `root:root 0644` |
| `/usr/lib/systemd/system/nodegarden-appliance-bootstrap.service` | `scripts/appliance/bootstrap/` | `root:root 0644` |
| `/etc/systemd/system/multi-user.target.wants/nodegarden-appliance-identity.service` | symlink to `/usr/lib/systemd/system/nodegarden-appliance-identity.service` | |
| `/etc/systemd/system/multi-user.target.wants/nodegarden-appliance-bootstrap.service` | symlink to `/usr/lib/systemd/system/nodegarden-appliance-bootstrap.service` | |
| `/etc/passwd`, `/etc/group` | build-time materialized `nodegarden-bootstrap` system identity | allocated non-root UID/GID; no home or login |

The Python files are modules run by the image's own `/usr/bin/python3` and
carry no executable bit. `status.py` and `lib.sh` are the canonical D4.0 reader
and writer, installed byte for byte rather than copied logic. The writer is
sourced only by convergence; the bootstrap process remains read-only and no
writer service or timer exists. No status record, no
`/run/nodegarden-appliance` and no `/var/lib/nodegarden-appliance` is baked in.

`stage_install_firstboot` (stage 89.5) installs these only in the D3.4 and D3.5
profiles, and refuses before touching the image if any input is missing, the
config/account already exists, or an enablement link already exists. It invokes
the target image's `/usr/bin/systemd-sysusers` through the established appliance
chroot and passes only
`/usr/lib/sysusers.d/nodegarden-appliance-bootstrap.conf` as its positional
config, then verifies the resulting non-root passwd/group identity before
enablement. This keeps systemd tooling out of the release-factory builder,
uses the target OS's own allocator, and prevents unrelated target sysusers
configs from being processed. The account is still materialized before first
boot; `systemd-sysusers.service` remains a runtime backstop/order relation, not
the primary creation mechanism. D3.2 prepared and D3.3 payload images must
contain neither the assets nor the account, and stage 90 fails the build if
they do.
`qualify-appliance-image.sh` holds every installed file to the SHA-256 of its
canonical source. It also checks ownership and modes, the exact wants-links,
the allocated system-account semantics, offline `systemctl is-enabled`, that
Avahi is installed and enabled, the ordering directives and the service's bind
and timeout constants. It runs the
target's own `systemd-analyze verify` over the identity, bootstrap and converge
units together. All of that is static.

### Closed Alpha limits

* **One appliance per broadcast domain.** Every official appliance claims
  `nodegarden.local`. On a LAN with two, Avahi renames one of them (for example
  `nodegarden-2.local`), and which one is not defined. Use the IPv4 fallback to
  tell them apart.
* **IPv4-only HTTP.** The service binds `0.0.0.0:8090` only. Avahi keeps its
  packaged behaviour, so `nodegarden.local` may also resolve to an IPv6
  address. A client that tries IPv6 first is refused there and must fall back
  to IPv4. D4.1b adds no IPv6 listener.
* **The installer finds the name already set.** On an official image
  `install.sh --mode=appliance` records no hostname change of its own. Its
  pre-rename collision warning therefore does not run, and uninstall does not
  restore the upstream name. The installer is unchanged in D4.1b.
* **An unwritable root filesystem** can stop the identity unit from setting the
  name. The device then keeps the upstream hostname and is reachable only by
  IPv4 address.
* **The request timeout bounds each read**, not a whole request (§9).

### Qualification status

D4.1b was delivered as source, fake-root stage tests and a static image
qualifier (commits `3913999`, `e3b0115`, `793038a`). No separate D4.1b
physical evidence seal is recorded.

The D4.1b surface has since run on real hardware as part of the frozen D4.4.2
image. That run was on a Raspberry Pi 4 under real systemd, with the image
hashes and seals in APPLIANCE_RETRY_BRIDGE.md §11. It is scoped as follows:

- **Covered.** `:8090` served the page in Firefox 155 while convergence was
  failed with Docker masked, and again after it recovered to READY. The
  evidence is the merged Q-K seal
  `bdcf66cdcacb50aef5f16428e4147d6c89e6b73c24bb89eed6d22b8bd93a3b69`.
- **Still open.** No recorded evidence covers these, so it
  has not yet been proven on hardware:
  - that the identity unit renames the device before Avahi starts;
  - how early `nodegarden.local` resolves;
  - that `:8090` answers before Docker at boot.
- **D4.6 end-to-end:** the `nodegarden.local` × raw-IPv4 matrix, Chromium and
  phone browsers.

## 14. D4.2 boundary

D4.1a reads status, and D4.1b installs the canonical reader plus the writer
library without gaining write authority. D4.2 is the only writer: it publishes
from the real convergence process.
D4.1a never writes `unknown`, `preparing`, `waiting`, `starting`, `ready` or
`failed` anywhere; it only resolves and presents. As D4.2 publishes real
records, the converge-unit derivation stops firing on its own, because rule 2
of §4 is evaluated first, with no D4.1 change.

Fresh convergence reports `preparing`, optional `waiting` while root growth is
proven pending, `preparing`, and `starting` before installer execution. After
installer success it commits the completion marker, requires the canonical
local API-health and UI-GET gates within 180 seconds, then reports `ready` and
exits 0. Later convergence reports `starting`, converges Compose, repeats the
same health gate and only then reports `ready`; the marker is not readiness.

All unclassified child failures normalize to restartable exit 1. One guarded
finalizer reports retryable `failed/service_convergence_failed` for unexpected
failures and never overwrites a finalized status. A volatile write failure
prevents the associated operation or nominal exit and produces exit 1. A
persistent-only write failure merely degrades history: the authoritative
volatile result and nominal lifecycle outcome remain valid. Same-boot retries
replace old current-boot transient/failure records; prior-boot persistent
records remain history and cannot establish readiness. The lifecycle as a
whole (completion, owners, reboot and re-entry) is defined in
APPLIANCE_FIRST_BOOT_PRESENTATION.md §7.
