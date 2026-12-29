# NodeGarden — Journal Contract

> [P6.4 route and presentation changes](Frontend_Information_Architecture.md#p64--living-home-and-details) apply to this contract. Earlier layout and route descriptions remain here for context.

> Status: **Frozen Alpha**
>
> Scope: what the Journal surface is responsible for, what it shows, what a
> grower may author, how time is decided, and what is deliberately excluded.
>
> This document is the canonical product contract for Journal work. The
> [Frontend Information Architecture](Frontend_Information_Architecture.md)
> remains authoritative for routing and navigation, and the
> [Alert Lifecycle Contract](ALERT_LIFECYCLE_CONTRACT.md) remains
> authoritative for Alert Rules and Episodes, including their Journal
> projection.

## 1. Normative language

`must`, `must not`, and `remains` are normative. Descriptions of the current
runtime are not permission to preserve behaviour that conflicts with this
contract.

## 2. Responsibility

```text
Journal = NodeGarden's temporal axis
```

Every other primary surface is spatial: Overview asks *which garden*, Garden
Detail *which system*, Node Detail *which measurement*. Journal is orthogonal
to all of them and answers, for the whole property at once:

```text
what happened
what was noticed
what is expected
and when
```

Overview answers **now**. Journal answers **when**. Garden, System and Node are
context and filters on this surface; they are never its organising axis.

Journal is global and top-level. It is not garden-scoped: a grower keeps one
grow-book, not one per garden.

## 3. Alpha presentation

```text
Journal
├── Calendar    — which days hold what, and the authoring surface
└── Day Panel   — the chronology and the evidence for one day
```

This pairing is the **whole** temporal presentation for Alpha. There is no
Timeline, activity feed, continuous history scroll, or second chronological
view, and their absence is not a gap.

A second temporal representation requires a new product decision naming the
information problem it solves. It must not arrive as a side effect of other
work.

## 4. Data classes

Alpha shows exactly three:

| Class | Origin | Authority | Editable |
| --- | --- | --- | --- |
| Manual entry | authored | `journal_entries` | yes |
| Expectation | authored | `journal_entries` (a manual subtype) | yes |
| Alert Episode | derived | `alert_events` | no |

Alert Episodes must never be copied into `journal_entries`. Journal projects
the authoritative Episode onto the time axis; `alert_events` remains the single
Episode store, and the same Episode keeps its spatial projection on Node
Detail. No duplicated persistence, no second lifecycle authority.

Manual subtypes are `note`, `observation`, `care`, `planting`,
`nutrient_change`, `repotting`, `other`, and `expectation`.

## 5. Future semantics

An **Expectation** is what the grower expects to happen around a date:
*expected germination*, *expected first flowers*, *expected first harvest*.

```text
note | observation | care | planting | nutrient_change | repotting | other
  → effective date/time must not be after the hub's now

expectation
  → may be past, present, or future
```

An Expectation is an ordinary authored record. It is created, edited and
deleted like any other entry and has **no lifecycle**:

```text
NO due · overdue · done · dismissed · snoozed · completed
NO reminder, task, deadline, or scheduled notification
```

It must not transition when its date arrives, must not be marked fulfilled, and
must not be converted automatically into an observation. A past Expectation
remains truthful evidence of what the grower expected at the time; whatever
actually happened is a separate record on its own day.

Changing an entry's subtype must not strand a date the resulting subtype may
not hold. Turning a future Expectation into any other subtype must be refused
unless its date moves to the present or past in the same edit.

## 6. Time authority

```text
The hub timezone owns today, the past, and the future.
```

The hub decides which day is today, which days are future, and whether an
effective date is in the future. A browser in another timezone must not decide
any of these, and no second time authority may be introduced. The calendar's
today marker, the future-entry rules, and Episode anchoring all follow the same
hub day.

Each entry keeps the hub timezone that was in effect when it was written.
The calendar, counts, filter options and incoming links project a timed
entry's instant into the current hub zone. A date without a time stays
on its written day. The editor reads the original detail, including the
original zone. A text-only update leaves the instant and scope untouched.
A new draft for today may take one initial minute from the hub clock.
A late clock response must respect earlier edits, including a cleared time.

## 7. Authored versus derived

The surface must make plain, without becoming two products:

- what the grower wrote and may change — manual entries and Expectations carry
  edit and delete;
- what NodeGarden observed — Alert Episodes are read-only and carry no edit,
  delete, resolve, acknowledge, dismiss, or snooze affordance.

An Expectation must be distinguishable from a record of something that
happened. The distinction stays restrained: an icon, a label, and a quiet
outline — never alarm styling, a checkbox, or a badge.

## 8. Spatial context and navigation

Every item states where it happened. Where a canonical destination exists, it
is reachable:

```text
node context   → Node Detail
garden context → Garden Detail
system context → /gardens/:gardenId/systems/:systemId
global         → no destination
```

D-7 supersedes the original garden-only destination for systems. Verify
the parent and child together. A node link requires the recorded registration
to match the current provisioned node. Keep historical labels when a target
cannot be verified. Never rebind on the basis of a name or reused public ID.

A receipt at the originating object links to `/journal?entry=<item_id>`.
An episode opens via `/journal?date=<day>&event=alerts&episode=<alert_event_id>`
only on a matching day and source. Back restores the originating visit,
including filter, day, open card, position and link focus. A fresh dock
visit opens the global Journal. Manual list text may end at 240 characters.
Only the complete detail with the same ID and revision may supply the
editor. Show entry absence only on a definitive negative lookup.

## 9. Historical honesty

Journal context is captured as a snapshot when the record is written:

- snapshot names survive rename and deletion and are never rewritten;
- the current name may be shown *beside* the snapshot when it differs;
- an entity that no longer exists is named as such.

An entry is never silently re-parented by later topology changes, and a rename
elsewhere in the product must not leave the Journal asserting a stale current
name.

## 10. Empty and first-run states

```text
first run    — the Journal has never held anything
empty month  — the Journal has history, this month has none
filtered     — the filters exclude everything in this range
```

First run is a fact about the whole Journal, decided from hub data and not from
the visible month or from browser state. An Alert Episode is Journal history:
a grower with zero written entries but recorded Episodes is not on first run.

First run introduces the surface once — *your growing story starts here* — and
must not reappear afterwards. The original `has_any_items` describes
current contents. P6.7 requests `state?include_clock=true` and requires
`has_history=false`, no current items and two available sources for first
run. A formerly populated Journal stays used after the last deletion.
An empty pre-024 database with unknown history gets the ordinary empty
state. An unavailable source must be identified separately.

## 11. Reading and ranges

Reads are bounded date ranges over both sources, at most 93 days, with the
visible calendar requesting its own six-week window. The two sources are
isolated: an unavailable Alert projection must leave manual entries fully
usable and say so, and must never turn the Journal into a total error state.

Within a day, items are ordered on the clock; items recorded without a time
carry no position within the day and follow them in a deterministic order. The
backend read model and the rendered order are the same order.

Moving between months keeps the workspace present. A month that is still being
read must not present the previous month's records as its own.

## 12. Filters

```text
event type: All | Manual | Alerts
manual subtype (including Expectation)
garden · system · node
```

Expectation is a manual subtype and lives under Manual. It must not become its
own event type, tab, or planning page.

An active filter remains visible and in force when the visible range holds
nothing that matches; the empty state explains the result. Filters are never
cleared as a side effect of moving through time.

### 12.1 Shared authoring and recovery (P6.7)

Journal, Garden, System and Node share one editor and one navigation guard.
An embedded draft stays pinned to its starting context across removal and
requires explicit reassignment to a valid target. Both Save actions share
one pending operation. Preserve input through navigation cancellation and
revision conflicts. PATCH sends changed fields against the loaded revision.
DELETE sends the revision seen at confirmation. A conflict needs a new
decision. A subsequent 404 cannot establish who deleted a record.

One in-progress draft and its recovery state live in the current tab's
session storage until completion or explicit discard. Closing the tab or
clearing storage can lose that state. A failed recovery write blocks
submission. Keep text out of URLs and diagnostics. On uncertain creation,
check the request ID before an explicit retry of that same intent. A retired
request ID must never recreate the entry. See the [Hub API](../api_endpoints.md)
for legacy clients and upgrade limits.

## 13. Alpha exclusions

P4.5b-OE1 supersedes the former Timelapse gateway. Open render settings
directly via `/settings#timelapse` outside Journal.

Out of scope, and not gaps:

```text
Timeline or any second temporal view
reminders, tasks, due/overdue/done states
automatic expectation fulfilment
notification delivery from Journal
timelapse, snapshot, or other media projection
calibration, connectivity, firmware, or other system-event projection
typed Grow lifecycle (crop catalog, harvest pairing, grow entity)
enterprise activity log or audit history
Health calculation of any kind
```

Notification configuration remains in Settings. Health remains backend-owned
and is never computed here.

## 14. Frozen invariants

The Journal is not contract-complete unless all of these hold:

1. Calendar and Day Panel are the whole Alpha temporal presentation;
2. manual entries support create, read, update and delete with idempotent
   creation and optimistic concurrency;
3. only Expectations may be dated ahead of the hub clock, and the surface says
   so before a save rather than after a rejection;
4. an Expectation has no task or reminder lifecycle;
5. Alert Episodes are projected read-only and never duplicated into
   `journal_entries`;
6. the hub timezone alone decides today, past and future;
7. first run is distinguished from an empty month using hub data;
8. historical snapshots survive rename and deletion and are never rewritten;
9. an active filter stays true across months;
10. every item can answer *where did this happen*, and reaches its canonical
    evidence surface where one exists.
