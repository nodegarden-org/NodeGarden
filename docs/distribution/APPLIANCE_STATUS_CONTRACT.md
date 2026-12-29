# NodeGarden — Appliance Status Contract (D4.0)

Stand: 2026-09-17 (D4.0 contract plus ratified D4.2 convergence integration)

> **Scope.** This document is authoritative for one thing only: the appliance
> status *record* — its schema, its validation rules, and the precedence that
> turns two files plus a boot id into one effective state.
>
> A status record is a **record of observation**. This contract is not live
> health aggregation: nothing in D4.0 checks Docker, the Hub, MQTT or the
> network, and no effective state defined here says the appliance is usable
> *right now* (§4.1).
>
> It is **not** authoritative for what any state means to a product surface,
> for how a state is delivered to a browser, or for what recovery does. Those
> belong to later D4 slices and have no implementation yet.

Implementations:

| Half | File | Consumer |
|---|---|---|
| Writer, validators, schema | `scripts/appliance/status/lib.sh` | the convergence path (Bash) |
| Parser, validators, read-model | `scripts/appliance/status/status.py` | the bootstrap service (Python) |
| Conformance + contract tests | `hub/tests/test_appliance_status_contract.py` | CI |

The D4.0 reader is consumed by the read-only D4.1b bootstrap service. D4.2
installs the writer byte for byte at
`/usr/lib/nodegarden-appliance/status/lib.sh` and sources it only from the real
convergence worker. The writer has no service, timer, daemon or HTTP surface.

---

## 1. The five rules

Everything below is machinery for these.

**1. Absence is not health.**
A missing, malformed, unreadable, oversize or stale record resolves to
`unknown`. There is no code path in which the absence of a failure becomes
evidence that the appliance is fine. A dying storage medium is exactly the
thing that prevents a failure from being recorded, so "nothing on disk" is the
signature of the worst case, not the best one.

**2. READY requires positive proof.**
`ready` is reachable only from a structurally valid record that explicitly says
`STATE=ready`, carried by the volatile tier, stamped with the boot id of the
boot doing the asking. It is never defaulted, inferred or synthesised.

**3. `BOOT_ID` scopes current-boot evidence.**
A record describes the boot whose id it carries. A record from any other boot
is history, surfaced as "the previous boot ended in X" and never as current
state.

**4. Persistent state is latched negative evidence only.**
A same-boot persistent record may establish the current state **only when it is
`failed`**, and only when no valid current-boot volatile record states anything
more specific than `unknown` (decision D-3). Every other persistent state —
same-boot or prior-boot — resolves to `unknown`. See §6.

**5. A record is an observation, not live health.**
Every state is what a component observed when it published the record. A
selected `ready` is a point-in-time observation: NodeGarden was proven ready at
`UPDATED_UTC`. It is not a guarantee that NodeGarden is healthy now (decision
D-4, §4.1).

---

## 2. Canonical paths

| Tier | Path | Medium | Role |
|---|---|---|---|
| Volatile | `/run/nodegarden-appliance/status` | tmpfs | authoritative for current-boot observation |
| Persistent | `/var/lib/nodegarden-appliance/status` | root filesystem | best-effort history |

The volatile tier lives on tmpfs because that is writable when the root
filesystem is read-only — the failure this contract most needs to stay legible
through.

`/var/lib/nodegarden-appliance` is already asserted **absent from the image**
(`scripts/appliance/stages.sh`, prepared-not-installed assertions), so the
persistent record inherits "runtime-created only" for free.

Both paths are definitions. Every library entry point takes its target path as
an argument, so tests never touch the real ones.

---

## 3. Format

Flat `KEY=VALUE`, one pair per line, `#` comments and blank lines ignored. The
same shape as `APPLIANCE_PAYLOAD`, `bootstrap-complete` and
`rootfs-growth-failure`.

### Framing is exact

Ratified as decision **P-4**. A record is a sequence of lines, **each
terminated by exactly one LF (`0x0A`), the last line included**. Comment lines
are printable ASCII like everything else. This is exactly what the Bash writer
emits, and a reader accepts exactly that. It does not accept anything that
merely resembles it.

A reader refuses a record, with code `malformed_framing`, when:

* it is non-empty and its final character is not LF: a missing final newline,
  or a record cut off part-way through its last line;
* it contains any other line break: CR (so CRLF as well as a lone CR), VT, FF,
  FS, GS, RS, NEL, U+2028 or U+2029.

These are refused, never normalised. A permissive line splitter would parse a
CRLF record, or a record truncated inside its final `DETAIL`, as a valid one;
a truncated value can still be a legal value.

Framing is checked before any line is interpreted. A record truncated exactly on
a line boundary is indistinguishable from a shorter record, and is refused only
when it has lost a required key. Atomic publication (§5) is what keeps a
partial record from ever being visible under the real name.

**A record is data.** It is parsed with an explicit allow-list, never `source`d
and never `eval`d, so a status file cannot run a command no matter who wrote
it. `hub/tests/test_appliance_status_contract.py::test_no_shell_sourcing_or_eval_in_the_writer`
enforces this.

```
SCHEMA=nodegarden-appliance-status/1
STATE=failed
BOOT_ID=4f1c2a6e-9b3d-4c7a-8e15-2d6f0b9a3c71
UPDATED_UTC=2026-09-12T08:41:03Z
RETRYABLE=false
ACTION_REQUIRED=required
DATA_SAFE=true
SOURCE=converge
REASON=storage_growth_failed
DETAIL=root filesystem did not grow into its partition
```

### Schema marker

```
SCHEMA=nodegarden-appliance-status/1
```

Ratified as decision **D-2**. It follows the pattern every other appliance
record uses — `nodegarden-appliance-state/1`, `nodegarden-appliance-payload/1`,
`nodegarden-appliance-rootfs-failure/1`.

No backwards compatibility is preserved and none is owed: no consumer has
shipped. A reader that does not recognise the schema returns `unknown`.

### Fields

| Key | Required | Values |
|---|---|---|
| `SCHEMA` | yes | exactly `nodegarden-appliance-status/1`. **Supplied by the writer; a caller may not pass it.** |
| `STATE` | yes | `unknown` `preparing` `waiting` `starting` `ready` `failed` |
| `BOOT_ID` | yes | canonical lowercase dashed UUID, as `/proc/sys/kernel/random/boot_id` renders it (without its trailing newline); the whole value must match (P-5) |
| `UPDATED_UTC` | yes | `%Y-%m-%dT%H:%M:%SZ`, calendar-validated; when the observation was published |
| `RETRYABLE` | yes | `true` `false`; carries no meaning when `STATE=unknown` (D-5) |
| `ACTION_REQUIRED` | yes | `none` `optional` `required`; carries no meaning when `STATE=unknown` (D-5) |
| `DATA_SAFE` | yes | `true` `false` `unknown`; **must be `unknown` when `STATE=unknown`** (D-6) |
| `SOURCE` | yes | `converge` `installer` `bootstrap` `recovery` |
| `REASON` | no | see §4 |
| `DETAIL` | no | ≤ 200 printable **ASCII** characters; if present, non-empty |
| `SINCE_UTC` | no | same format as `UPDATED_UTC` |

`RETRYABLE` and `ACTION_REQUIRED` stay required on every record, `unknown`
included, so the schema stays flat and gains no state-dependent key rules. For
`STATE=unknown` a writer must still supply them, and a reader must not surface
them as knowledge (§6, *Fields of an `unknown` effective state*). `DATA_SAFE` is
different: for `unknown` it is not ignored but constrained, because its own
vocabulary can say `unknown` (§3 *Coherence*, D-6).

Timestamps are `%Y-%m-%dT%H:%M:%SZ`, UTC, calendar-validated, **years 0001–9999**.
Year 0000 is refused by both implementations (decision P-2): GNU `date` accepts
and round-trips it while Python's `datetime` has `MINYEAR = 1`, so without an
explicit bound the writer could emit a timestamp the reader discards.

### Every value is ASCII

**The whole record is printable ASCII.** Not an artifact of the C locale — a
ratified product rule (decision P-1).

`DETAIL` is **low-level machine diagnostic text**: something the convergence
path writes for an operator, a log, or a support bundle. It is not user-facing
copy and is never localized. Human-readable, translated text is derived by
presentation layers from `STATE` and `REASON`, which are closed vocabularies
precisely so that they *can* be translated without touching the record.

So `Größe mismatch` is refused and `Groesse mismatch` is accepted. That is
deliberate. Anything that wants an umlaut in front of a user should be adding a
`REASON` code, not smuggling prose through `DETAIL`.

Keeping the record ASCII also removes locale from the contract entirely: the
Bash writer pins `LC_ALL=C`, the Python reader checks `str.isascii()` plus
`str.isprintable()`, and the two agree by construction rather than by
coincidence. **`REASON` is not localized and must not become so.**

`DATA_SAFE` has three values deliberately. "I do not know whether your data
survived" is a distinct and honest answer, and collapsing it into `false` would
make the appliance cry wolf on every unclassified fault. A record whose `STATE`
is `unknown` can give only that answer: `unknown` does not assert data safety
in either direction (D-6).

`SOURCE` is provenance: which component asserted the record. It is what lets a
later slice require that READY be asserted by a component that actually checked,
rather than by whichever writer ran last.

### Bounds

| Limit | Value |
|---|---|
| Whole record | 4096 bytes |
| `DETAIL` | 200 characters |
| Any other value | 64 characters |

The read is bounded *before* parsing, so a reader's work is constant no matter
what is on disk, and `DETAIL` cannot become an arbitrary blob channel.

### Refusals

Every one of these is a refusal, not a warning: a missing final LF, any line
break other than LF (P-4), unknown key, duplicate key, malformed line, a comment
line that is not printable ASCII, missing required key, illegal enum value, an
incoherent combination of fields (*Coherence*, including D-6), non-calendar
timestamp, year outside 0001–9999, malformed boot id, oversize record, oversize
value, leading or trailing space, **any non-ASCII character**, and any control
character — including newline and carriage return, which are refused outright
rather than escaped.

An unknown key is refused rather than ignored for the same reason the payload
pins refuse one: a misspelled `DATA_SAFE` must not silently become a record
that claims nothing about data safety.

### Coherence

* `STATE=failed` **requires** `REASON`. A failure without a diagnosis is an
  alarm the product cannot turn into a sentence.
* `STATE=ready` **forbids** `REASON`. Every code in the vocabulary is a fault;
  a record saying the appliance was proven ready when it was published cannot
  also name one, and one that does means a writer forgot to clear a field.
* `STATE=unknown` **requires** `DATA_SAFE=unknown` (decision **D-6**). `unknown`
  asserts nothing, so it cannot assert that data is safe (`true`) or unsafe
  (`false`). `STATE=unknown` with `DATA_SAFE=true` or `DATA_SAFE=false` is
  incoherent: it is **refused — never normalised to `unknown`, and never
  passed through**.

The writer refuses an incoherent record with exit code `2` and writes nothing.
The reader refuses it with code `incoherent`, which removes that tier from
consideration like any other refusal (§6). Each implementation enforces these
rules itself, so a record that did not come from the Bash writer is held to
them all the same.

---

## 4. States and reasons

Six top-level states. `unknown` is writable — a component may legitimately
record that it has lost track — and is also what the reader synthesises when no
valid current record exists.

Every meaning below is the meaning *at `UPDATED_UTC`*, as observed by `SOURCE`.

| `STATE` | Meaning |
|---|---|
| `unknown` | nothing more specific is known; action and retry are not asserted (D-5), and data safety is `unknown` (D-6) |
| `preparing` | working on storage or payload; no user action |
| `waiting` | blocked on something external, typically a network |
| `starting` | services are coming up |
| `ready` | proven ready when the record was published; a point-in-time observation, not live health (D-4) |
| `failed` | stopped; `REASON` says what |

Reason codes are validated **separately** from the top-level state, because the
two vocabularies change at different rates and for different reasons. Not every
state carries one.

| `REASON` | Typically with |
|---|---|
| `storage_growth_failed` | `failed` |
| `storage_io_failed` | `failed` |
| `storage_readonly` | `failed` |
| `network_unavailable` | `waiting` |
| `payload_invalid` | `failed` |
| `docker_unavailable` | `starting` |
| `service_convergence_failed` | `failed` |
| `interrupted_initialization` | `preparing` |

D4.0 defines the vocabulary. D4.2 maps the real convergence lifecycle to that
unchanged vocabulary; it adds no state or reason.

### 4.1 Records are observations, not live health

Ratified as decision **D-4**.

A `ready` record means: *NodeGarden was proven ready when this record was
published.* It does **not** mean: *NodeGarden is healthy right now, for the rest
of this boot.* A worker can die, Docker can stop and the Hub can wedge after a
`ready` record was published. Nothing in D4.0 notices, and nothing in D4.0 is
meant to.

| | What it is | Owner |
|---|---|---|
| **Status-record evidence** | the record the precedence rules select: what was last observed and published, and when (`UPDATED_UTC`, `SOURCE`) | D4.0, this document |
| **Current live appliance usability** | whether a user can use NodeGarden *now* | D4.1 |

D4.0 therefore introduces no ready TTL, no liveness or health polling (Docker,
HTTP, MQTT), no status daemon, no port and no systemd integration. The Python
reader may select `ready` and `Effective.is_ready` may be true; both mean "the
selected record says `ready`", and neither is a live-health guarantee. **D4.1
must combine the selected record with live checks before telling a user that
the appliance is currently usable.**

### 4.2 Publication precondition — a LAN candidate (D4.5.1b)

This is an **additional precondition on publishing `ready`**, not a change to
what a published `ready` means. Everything in §4.1 stands unaltered: D-4 still
holds, the reader is unchanged, and a selected `ready` is still a
point-in-time observation rather than live health.

On the **later-boot path** — the one `bootstrap-complete` selects —
convergence must additionally observe **at least one valid LAN candidate**
before it may publish `ready`.

The reason is that the runtime health gates resolve through the installer's
`health_host()`, which is `127.0.0.1` whenever `HTTP_BIND_ADDR` is `0.0.0.0`.
Without this precondition a `ready` record on a later boot proved only that
the loopback stack answered, so an appliance with no network at all published
`ready` on every boot.

The fresh installer path is unchanged: when it needs to discover a HUB
address, `install.sh` waits in `await_hub_address` before reaching health
checks. Existing or explicit HUB seeds retain their existing behavior;
seed provenance and correction are outside D4.5.1b.

On later boots the initial LAN gate precedes stack convergence. Runtime
health checks are followed by a second LAN observation before publishing
`ready`. If LAN disappeared during convergence or health checks, the worker
waits and repeats health after LAN returns. This remains a point-in-time
observation; it does not monitor link loss after publication.

| Valid LAN candidates | Later-boot outcome |
| --- | --- |
| zero | `waiting`, `REASON=network_unavailable`, `DETAIL=later_boot_no_lan_candidate`; keeps waiting in the same invocation |
| one | gate passes |
| two or more | gate **also** passes |

Two or more candidates pass the LAN gate regardless of default-route
preference. They establish usable LAN candidates, not end-to-end client
connectivity. Schema v1 cannot represent that current network truth, so no
current-boot `.appliance-network` record is written. An obsolete current-boot
record is removed; a previous-boot record remains rejectable as stale.

A zero-candidate observation waits indefinitely in the same invocation.
An unevaluable probe, premature child exit, or per-probe timeout instead
produces a retryable `service_convergence_failed` failure; it never passes
the LAN gate. Invalid probe configuration is terminal. The default poll
interval is 10 seconds and each probe has a 30-second deadline (plus a
one-second kill grace); neither imposes an overall network-wait deadline.

`network_unavailable` is an existing reason code in the vocabulary; D4.5.1b
added no state and no reason, and it gave that code its first producer.

Candidates are enumerated exclusively by the D4.5.1 primitives in
`install.sh`, reached through the payload-containment-then-source discipline
the runtime health gate already uses. The convergence worker holds no
address-enumeration logic of its own, so the configured `ng-*` setup-interface
identity exclusion applies here with no setup-specific branch. Each probe
uses a single candidate snapshot, with no independent seed selection.

Internet access is never required and is never probed. Convergence remains
the sole authority for status and READY.

---

## 5. Writing

```bash
source scripts/appliance/status/lib.sh

ng_status_write  PATH                      KEY=VALUE ...
ng_status_publish VOLATILE PERSISTENT      KEY=VALUE ...
```

Exit codes are the interface:

| Code | `ng_status_write` | `ng_status_publish` |
|---|---|---|
| `0` | published | the **current-boot (volatile) record** was published; see `NG_STATUS_HISTORY` for the persistent tier |
| `2` | validation refused (including missing arguments); nothing written | validation refused (including missing arguments); nothing written anywhere |
| `3` | the filesystem refused; nothing published | the volatile write failed; nothing published anywhere |

A non-zero status is always a real failure. Under `set -e` a plain call ends the
caller on `2` or `3`, which is correct: the authoritative current-boot record
does not exist.

Publication is atomic: the record is rendered whole in memory, written to a
dot-prefixed sibling temporary, and only ever appears under its real name
through `rename(2)`. A reader sees the complete previous record or the complete
new one, never a half-written one. A temporary that cannot be completed is
removed rather than published, and its name is not one a reader looks for.

**Success means the destination path itself was replaced — or nothing was.**
The publication uses `mv -f -T` (`--no-target-directory`), and the writer
refuses a destination that is already a directory. Without both, `mv -f tmp
somedir` moves the temporary *into* the directory and exits 0, so the writer
would report success while publishing nothing and abandoning a temporary inside
(decision W-1).

The writer refuses to follow a symlinked target. A status file is a file; if
something replaced it with a link, writing through that link would let whoever
placed it choose the destination, and this writer may run as root. `-T` also
covers the race: if a symlink is planted after the check, `rename(2)` replaces
the link itself rather than writing through it.

**Not guaranteed: durability across power loss.** The temporary is `sync`ed but
the containing directory is not. The persistent tier is best-effort history by
contract, the volatile tier is tmpfs where the question does not arise, and a
directory fsync on every state transition is write amplification an SD card does
not need. If a durability guarantee is ever wanted, it belongs in this contract
before it belongs in the code.

### History failure is degraded retention, not failed publication

Ratified as decision **W-2**.

The boot that most needs a status record is the boot least able to store one
durably. A read-only `/var` must not silence `/run`. When the volatile record
was published and the persistent write is refused, **`ng_status_publish` returns
`0`**. The caller has its authoritative current-boot record and must carry on.
Losing history is degraded evidence retention, not a failure to publish.

It is reported, never swallowed, and never passed off as persisted:

| `NG_STATUS_HISTORY` | Meaning |
|---|---|
| `persisted` | both tiers written |
| `not_persisted` | volatile written, persistent refused; one `nodegarden-appliance-status: WARNING:` line is written to stderr |
| `not_requested` | `PERSISTENT` was empty |
| `not_attempted` | the volatile tier was not published (non-zero return) |

The published volatile record is never rolled back.

**Safe as a plain call under `set -euo pipefail`.** The accepted convergence
worker runs with errexit. `ng_status_publish` makes every internal write inside a
conditional and reserves non-zero returns for real failures, so a caller never
needs `|| true`. An earlier revision returned `10` for the partial success, and
under errexit that ended the caller at exactly the moment its published record
explained what was wrong.

---

## 6. Reading and precedence

```python
from status import resolve
effective = resolve(volatile_path, persistent_path, boot_id)
```

`boot_id` is injected, never read from `/proc` by the library, so a caller —
and a test — controls it. It must be exactly the canonical lowercase dashed
UUID, matched against the **whole** string with nothing stripped (decision
**P-5**): a trailing LF or CR, leading or trailing whitespace, uppercase hex or
a wrong length is a `ValueError`, not a quiet mismatch. A caller reading
`/proc/sys/kernel/random/boot_id` removes the kernel's trailing newline itself.

**Only a regular file is ever parsed.** Symlink, FIFO, directory, block device,
character device and socket are all refused, and refusal resolves to `unknown`.
The reader opens with `O_NOFOLLOW | O_NONBLOCK` and then validates the
*descriptor* with `fstat`, so it cannot be redirected by a symlink, cannot be
wedged by a FIFO with no writer, and cannot be fooled by a path swapped between
inspection and open (decision P-3). `O_NONBLOCK` is the load-bearing flag: an
ordinary `open(O_RDONLY)` on a FIFO blocks until a writer appears, which would
hang the reader forever — the one component whose job is to stay answerable
when everything else has failed.

**The reader fails closed and changes nothing.** Every refusal, whether framing,
parsing, type, size or `BOOT_ID`, removes that tier from consideration. It never
repairs, rewrites, renames or deletes a record, and it creates no file.

Precedence, in order (ratified as decisions **D-1** and **D-3**):

1. **Valid volatile record with matching `BOOT_ID`** → authoritative for
   current-boot observation, and may establish any of the six states. This is
   the only path to `ready`.
   **Except (D-3):** a current `unknown` does not hide a valid same-boot
   persistent `failed`. `unknown` is insufficient information, not a recovery,
   so the proven failure stays effective. Any *specific* current state
   (`preparing`, `waiting`, `starting`, `ready`, `failed`) still supersedes it.
2. **Valid persistent record with matching `BOOT_ID`** → establishes the
   current state **only when `STATE=failed`**, and only when rule 1 did not
   decide. Deliberately latched negative evidence.
3. **Anything else** → `unknown`, `origin=synthetic`. A valid record from a
   different boot is attached as `history` and never establishes current state
   — **not even `failed`**.

### The complete matrix

| volatile | persistent | effective | origin |
|---|---|---|---|
| current `unknown` | same-boot `failed` | **`failed`** | persistent |
| current `unknown` | anything else | `unknown` | volatile |
| current `preparing` | any | `preparing` | volatile |
| current `waiting` | any | `waiting` | volatile |
| current `starting` | any | `starting` | volatile |
| current `ready` | any | `ready` | volatile |
| current `failed` | any | `failed` | volatile |
| absent / stale / malformed | same-boot `failed` | **`failed`** | persistent |
| absent / stale / malformed | same-boot `preparing` | `unknown` | synthetic |
| absent / stale / malformed | same-boot `waiting` | `unknown` | synthetic |
| absent / stale / malformed | same-boot `starting` | `unknown` | synthetic |
| absent / stale / malformed | same-boot `ready` | `unknown` | synthetic |
| absent / stale / malformed | prior-boot **any**, incl. `failed` | `unknown` | synthetic |
| absent / stale / malformed | absent / malformed | `unknown` | synthetic |

"Malformed" includes every framing refusal (P-4) and every incoherent record
(D-6). A current `STATE=unknown` record carrying `DATA_SAFE=true` or `false` is
therefore not a "current `unknown`" row: it is refused, and the
"absent / stale / malformed" rows apply.

### Why rule 2 latches only `failed`

A matching `BOOT_ID` proves a state was true at some earlier moment of *this*
boot. It does not prove the state is still live.

`failed` is the one state where that distinction does not matter: a recorded
failure happened, and if anything had recovered since, the volatile tier would
say so with a specific state and rule 1 would have won. `unknown` is not such a
statement (D-3). `preparing`, `waiting` and `starting` are transient by nature,
so a persisted copy of one is a claim about the past presented as the present.
`ready` is barred outright: a persisted `ready` is an old observation, and
readiness is never latched (D-4).

### Fields of an `unknown` effective state

Ratified as decision **D-5**. Whenever the effective state is `unknown`, whether
synthesised or read from a current `STATE=unknown` record, the read-model
exposes `action_required` and `retryable` as **not known** (Python `None`).
`none` and `false` would be claims of knowledge. `data_safe` is **always
`unknown`** for an effective `unknown` (decision **D-6**): the reader
synthesises `unknown`, and a `STATE=unknown` record is valid only with
`DATA_SAFE=unknown`. A record claiming `true` or `false` for an `unknown` state
is refused as `incoherent` rather than normalised, so an effective `unknown`
never asserts data safety. When D-3 selects a latched `failed`, every field
comes from that `failed` record.

Every refusal and decision is reported in `notes` (`volatile:absent`,
`volatile:malformed_framing`, `volatile:incoherent`, `persistent:stale_boot_id`,
`persistent:transient_state_not_latched`,
`volatile:unknown_yields_to_latched_failure`, `volatile:symlink`, …) so a
diagnostics surface can say *why* the answer is what it is, without the product
surface having to care.

### Reboot semantics

`/run` is cleared on reboot. Early in the next boot the volatile tier is absent,
so the honest answer is `unknown` — not `ready`, not `failed`, and not the
previous verdict. A persistent record from the previous boot is surfaced only as
history, however severe it was.

---

## 7. Contract required by D4.1 (not implemented here)

The architecture pass established that systemd retains the accepted convergence
worker's `ExecMainStatus` in `/run`-backed runtime state. D4.0 deliberately does
**not** integrate with systemd. The contract D4.1 will need is recorded here so
it is not re-derived:

* Converge exit **21** may serve as current-boot fallback evidence for a
  root-growth refusal, when neither status tier carries a current record.
* That is **runtime** evidence, not persistent evidence. It does not survive a
  reboot and must never be written into the persistent tier as though it did.
* It is useful only while systemd, userspace and the bootstrap service remain
  operational.
* **A selected `ready` is not proof of current usability** (D-4). D4.1 must
  combine it with live checks before telling a user the appliance is usable.
* **A storage failure severe enough to prevent the bootstrap service from
  executing cannot be surfaced by application software at all.** If the kernel
  cannot read the root filesystem, no userspace status service exists to report
  it, and the user observes a device that does not answer. No claim in this
  document should be read as promising otherwise.

---

## 8. D4.2 convergence publication

D4.2 owns only honest publication from the existing convergence lifecycle. On
a fresh boot it publishes `preparing`; publishes `waiting` with no reason only
while root growth is proven pending; returns to `preparing`; publishes
`starting` immediately before the installer; commits the existing completion
marker after installer success; then publishes `ready` only after the local
`/api/health` response says `status=healthy` and a normal UI GET succeeds. The
two HTTP gates use the canonical sourceable `install.sh` helpers, five-second
request bounds, one 180-second deadline and three-second retries.

On a later boot a valid completion marker skips initial installation only. The
worker publishes `starting`, runs `docker compose up -d --pull never`, repeats
the same health/UI gate, then publishes `ready`. Neither the marker nor compose
success proves readiness.

Every publication uses `SOURCE=converge`, `DATA_SAFE=unknown`, a stable bounded
detail identifier, an invocation-local state-entry `SINCE_UTC`, and a fresh
`UPDATED_UTC`. `/run/nodegarden-appliance` is created `root:root 0755` before
the first publication. Existing ownership of `/var/lib/nodegarden-appliance`
by the root-growth diagnostic and completion-marker paths is unchanged.

One guarded `EXIT` finalizer covers unexpected command, function, `set -e` and
`pipefail` failures. It attempts `failed/service_convergence_failed` and exits
1, never overwrites a successfully finalized terminal record, and cannot
recurse or publish twice. Explicit exits 20–23 retain their meaning only after
their intended terminal record commits. Unclassified child failures, including
raw child statuses 20–23, normalize to restartable exit 1.

Volatile publication is authoritative. If it fails, the associated operation
does not begin or the nominal result is not finalized, and the worker exits 1.
If volatile publication succeeds but persistent history fails, the valid
volatile observation remains current, the writer logs degraded retention, and
the nominal lifecycle result continues. A same-boot retry's new specific
volatile record supersedes an older transient or failure; prior-boot persistent
history can never establish current readiness.

The completion marker keeps its existing meaning and format. Its required
ordering is installer success, atomic marker commit, runtime health proof,
`ready` publication, then exit 0. Marker creation or `ready` publication
failure therefore cannot produce successful convergence.

## 9. What D4.0 does not do

| | Owner |
|---|---|
| Writing status from the convergence path | D4.2 (implemented as described above) |
| Any systemd unit, any port, any HTTP | D4.1 |
| Proving health immediately before publishing `ready` | D4.2 |
| Combining an older selected record with live checks before calling the appliance usable; any later freshness policy | outside D4.2 |
| Recovery actions | D4.3 |
| Browser UX and product copy | D4.4 |
| Wi-Fi onboarding | D4.5 |

D4.0 adds no unit, opens no port, starts no process, polls nothing, and changes
no byte of the accepted D3.7 convergence behaviour.
