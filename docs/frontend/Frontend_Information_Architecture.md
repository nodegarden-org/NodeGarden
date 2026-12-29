# NodeGarden — Frontend Information Architecture

> Status: Living document — v0.32
> Purpose: Define *what pages exist, for whom, and why* — the map the
> screens live on. This is the layer above visual design.
> North Star (inherited): **Calm control for living systems.**
> Companion docs: `DESIGN_PRINCIPLES` (how it looks), `FRONTEND_ARCHITECTURE`
> (how it's built). This doc decides *what goes where and why*.

> This is a **dynamic** document. It changes as the product grows. Every
> non-trivial change is recorded in the Change Log (Ch. 10). When a screen
> is designed in detail, its spec deepens here; it is not re-invented ad hoc.

---

## P6.5a · Hardware Workshop candidate

[The Fleet contract](FLEET_CONTRACT.md) updates the earlier row and
silent-state descriptions in §6.3. Hardware opens the Gallery at `/nodes`.
The List shares the same links and adds technical facts. The route tabs
preserve the Workshop arrangement across `/nodes` and `/firmware`.
Firmware's technical attention count opens a server-filtered Nodes view.
The header keeps Add node and leaves USB, OTA and reinstall in Firmware.

The Gardens disclosure follows the inventory. Its expansion belongs to
one history entry. On Back, restore the selected link by Garden ID and
its viewport position after asynchronous reads. A fresh visit starts
collapsed. Draft protection covers another visit to the same route.

## P6.4 · Living Home and details

The P6.4 candidate applies the approved P5 composition and the owner decisions in
the ledger, §8.70 (private record) to the following
routes. These navigation and presentation deltas take precedence over the earlier
sidebar, top-bar, separate garden cards, absence of System Detail and default
Readings tab descriptions. The [Living Assessment contract](LIVING_ASSESSMENT.md)
and the existing limitations of P6.3 (private record)
continue to apply.

| Destination | Route and contract |
| --- | --- |
| Home | Logo and Home open `/`. Keep the setup-state gate and full-screen onboarding. Empty installations have a setup entry. Populated Home shows one garden. Both the name and illustration lead to its Garden Detail. |
| Journal | `/journal` starts global. `?entry=<item_id>` locates a manual record. `?date=<day>&event=alerts&episode=<alert_event_id>` selects a verified episode. Back restores date, filters, item, position and link focus. Require a matching registration for Node and a verified binding for Readings. Validate the parent for System (D-7). Preserve history in Journal. See [Journal §8](JOURNAL_CONTRACT.md#8-spatial-context-and-navigation). |
| Hardware | `/nodes` keeps setup continuation, search, filters and Add Node. Firmware remains at `/firmware`, including `?reinstall_node=…`. The Gardens disclosure exposes creation, direct links and order. |
| Settings | `/settings` retains its existing controls. Shell and Settings share the theme store, including the system preference. |
| Garden | `/gardens/:gardenId` shows systems separately from direct nodes. Management and rule editing stay contextual. Measurements include the complete descendant scope and direct nodes. |
| System | `/gardens/:gardenId/systems/:systemId` requires membership in the fetched parent. Overview uses up to four own channels, own nodes and its own camera. Rules and actions use the actual IDs. |
| Node | `/nodes/:nodeId` opens Overview. Measurements depend on inventory. Configuration keeps the existing technical flows. `/readings`, `/camera`, `/config` and `/node-info` remain addressable. Confirm capability against the current registration before replacing an absent tab. |
| Add Node | `/onboarding` and `/onboarding/:nodeId` stay outside the shell. Preserve optional `garden_id` and `system_id`. Assignment tiles show the saved image or default without a picker. |

Use the P5 dock below the content on narrow screens, and on the left from
850 CSS pixels. Keep the utility capsule reachable. Home advances once at six
seconds per garden, critical then warning then the other gardens in their stable
order. It returns to the first garden. Manual choice stops the pass. Pause for
hover, focus, the attention panel and a hidden document. Respect reduced motion.
A return keeps the selection. The bell opens the global, non-modal
[Attention Panel](ALERT_LIFECYCLE_CONTRACT.md#living-attention). It pauses
the showcase without selecting another garden. The existing four dock
destinations remain unchanged. Escape and explicit Close restore the bell.
Tab can leave the panel. The shared global rule dialog returns to the bell.
Alert history opens Journal with the Alerts filter and, when available,
the first episode's Hub day and ID. Evidence links open a registered
Node or a verified channel. A repeated visit restores evidence focus.

Garden and System use `?tab=readings`. Their Focus and Compare keys are
encoded node ID, a colon, and encoded measurement ID, passed through URL search
parameters. Node retains the measurement ID alone and accepts old root links
with reading parameters. Preserve quantity, action, range and custom dates.
History correlation additionally requires registration, Applied revision and
unit. Do not average channels. Navigation stores UI choices for the browser
session. Draft protection prompts before leaving edited forms.

Garden and System Detail use the pencil on the image. Selecting a form writes
its neutral image immediately. Selecting a plant is optional. Closing retains
the selection. Image-only PATCH requests are serialized per object. See
[the API](../api_endpoints.md) and [SQLite](../sqlite_files.md) for nullable
`image_id` and the additive migration. Unknown stored IDs survive unrelated
updates. The garden and system defaults are `garden.home` and
`system.ground-bed.neutral`. The arch and leaves are explicit alternatives.
Only a reported or manually confirmed known profile selects a specific board.
Art has no effect on provisioning, capabilities, measurements or rules.

## Table of Contents

1. Purpose & Scope
2. User Modes
3. Core Laws (generative rules)
4. The Two-Sided Attention Model
5. Page Inventory & Sitemap
6. Screen Specifications
7. Seams (where modes share a screen)
8. Parking Lot — deliberately deferred
9. Open Questions
10. Change Log

---

## 1. Purpose & Scope

NodeGarden's screens were built bottom-up (visual detail first) before the
top-level structure was decided. This document fixes that: it defines the
**user modes**, the **laws** that decide what belongs on a screen, and the
**page inventory** derived from those modes — not guessed.

The test this document exists to answer, for any proposed feature:

> **Does this serve a screen's one-sentence job — or does it break a law?**

If neither is clear, the feature does not go on the screen. It goes to the
Parking Lot (Ch. 8) with a reason.

**In scope:** page inventory, per-screen job, mode mapping, drill-down
structure, the laws governing placement.

**Out of scope:** visual tokens, typography, color, copy voice — those live
in `DESIGN_PRINCIPLES`. Delivery, state ownership, the WebSocket contract and
the API client live in `FRONTEND_ARCHITECTURE`. Which routes exist and how
they are reached is decided *here* (Ch. 5); that document defers to this one
on routing and navigation.

---

## 2. User Modes

NodeGarden does not have many user types. It has **one person in a few
modes**, usually the same individual at different moments. The free-tier IA
is designed around the modes that exist *now*, not future users.

### Mode A — The Grower's Glance (calm)
Morning, coffee, quick look. Job: *"Is everything okay, or do I need to do
something today?"* Answer wanted in ~3 seconds. Reads, rarely clicks.
Emotional state: seeking reassurance — or the single clear thing that needs
attention. **This is the core product feeling.**

Mode A has **two emotional registers**:
- **Reassurance** — "do I need to act?" → Overview.
- **Joy / story** — "look how it's growing / here's the story." → Journal.
These do not share a screen.

### Mode B — The Operator (dense)
Sets up a node, calibrates a sensor, flashes firmware, hunts an offline
node. Not a glance — a *session*. Wants density, control, honest system
state, technical detail. Problem-solving mode.

**Spine — the workshop in service of the garden.** If A is the garden you
stroll through, B is the shed where the tools hang and the machines that keep
the garden alive are worked on. **A only works because B did its job:** the
Overview can be calm and honest because the fleet beneath it is healthy. B is
the plumbing, A is the tap. **B is always in service of A — never an end in
itself.** The feeling B must create is not "at home" (that's A) but **"in
control"** — every machine in its place, every state known, every lever in
reach. The anxiety B must prevent is the Grafana wall: everything visible,
nothing explained, and you never know if your last command landed.

Two inversions define B against A:

- **Inversion 1 — same honesty, opposite delivery.** A and B share the value
  *honest system state*, but A protects you *from* detail to create calm; B
  *gives you all* detail plus every lever to create control. So Law 5 flips:
  on A the sin is clutter, on B the sin is *hiding state*. B is therefore
  **generous with information, strict with visual noise** (the Linear
  aesthetic: maximally informative *and* clean). Restraint still applies — it
  targets the chrome, not the data.
- **Inversion 2 — B has the return path A never had.** A is pure observation
  (read-only). B *acts on the hardware* — push config, calibrate, flash,
  assign. The moment it acts, a question arises that A never faced: *did my
  action land?* Here NodeGarden stops being a dashboard and becomes a
  **control system**, which lives or dies on honest feedback that the control
  took effect. Fire-and-forget is death. (Formalized as Law 9.)

### Mode C — The First-Installer / Evaluator
Just installed NodeGarden fresh. Zero nodes, empty system. Job: *"Convince me
in 10 minutes that this works."* Governs empty states and onboarding — and
whether someone stays past the first evening. Because NodeGarden is FOSS with
a near-zero install barrier, **most first contacts are Mode C**, and C splits
into two sub-states with different needs:
- **C0 — The Tryer.** No hardware. Ran `docker compose up` from curiosity,
  on the sofa, "let's see if this is cool for my garden." Owns nothing yet.
  Needs to *feel* the product before buying an ESP. → served by **Demo Mode**.
- **C1 — The Committed Installer.** Has (or is buying) hardware, wants to set
  up their real garden now. → served by the **Empty-State staircase** +
  **Onboarding flow**.

### Parked modes (real, but not now)
- **Remote / Mobile off-network** — Pro tier, Phase 5.
- **Fleet-at-scale across many gardens** — Pro tier.
- **Greenhouse-phone** — *not a new mode*; Mode A under constraint (small
  screen, on-site, wants current value first, not history). Design
  obligation, not a new screen: A-screens must be responsive and value-first.
- **Scientist / data export** — feature surface, not an IA change.
- **YouTuber / timelapse export** — feature surface, not an IA change.

---

## 3. Core Laws (generative rules)

These were forged deciding real screens. They are the reusable rules that
answer future "does this belong here?" questions without re-litigating.

### Law 1 — Distance = abstraction level
How physically far you'd be standing determines what a screen may show.
From the garden gate you read *shape and color*, not a thermometer.
- Overview = the gate → **garden** health.
- Garden Detail = walking the beds → **system** level.
- Node Detail = kneeling at the plant → **sensor** level.
Depth is a *walk*, not a *glance*. Detail lives one layer deeper, always.

### Law 2 — The card carries the verdict; the page carries the evidence
A summary element states *that* ("Basement Grow is amber, humidity rising").
The destination behind it states *why* and *what now* (the trend, which
node, since when, current value). A value-with-unit or a trendline on a
summary card means the door has been pre-empted. That is "going too deep."

### Law 3 — Weight scales with urgency
Health is not decorated. A wall of green "OK" badges is reassurance that
shouts; calm is the *absence* of alarm. Healthy states recede (a quiet
line); problem states step forward and take the stage. Color changing is
not enough — **presence** must change.

### Law 4 — Separation over collision
When two modes want opposite things, the first answer is not "who wins on
this screen" — it is "do they need the same screen at all?" Mode A and Mode
B mostly get separate screens. Separation does not delete the collision; it
moves it to the seams (Ch. 7), where A leads the surface and B is one layer
deeper.

### Law 5 — Restraint is the engine
Withholding detail on a summary is not thrift — it is what gives the
destination a reason to exist. If the card answers everything, no one opens
the door. The cliffhanger ("amber, humidity rising… and now?") is the force
that pulls the user in. Layers need each other; if one does the other's
job, both collapse to mush. "Feels like too little" is usually
"deliberately open."

### Law 6 — Every signal carries a reason
A traffic light without a *why* is a machine (that's SCADA/Grafana). A
status never appears as bare color; it carries plain-language cause when it
is not green. This is `DESIGN_PRINCIPLES`' "say what it means, what to do
next," applied to status.

**As a structural invariant:** `health ≠ ok ⟹ reason ≠ null`, for every node,
at every level, in every state. This is not a guideline to remember but a
property to *hold* — a card that is amber with no text ("Attention" over "All
readings in range") is the whole bug family in one frame. It nearly reappeared
when `reason` came from a JOIN (`alert_events.rule_name`) while `health` came
from the Episode's severity: deleting the Rule can null the JOIN while its
historical Episode remains. The floor is `alert_events.title` (`NOT NULL`,
frozen at trigger time), so history degrades from the grower's wording ("EC
above target") to the machine condition ("ec_1 above 2"), never to silence.
The Alert Lifecycle Contract additionally requires every OPEN Episode to close
truthfully before or atomically with Rule deletion; history remains visible,
but an OPEN orphan does not (Law 9). *(Cross-ref 6.4, 6.5.)*

### Law 7 — Honest system state (freshness)
A quiet garden can look healthy and be silent (dead) for hours. Green must
mean "healthy *and* recently checked." Freshness is not a metric; it is the
status telling the truth about what it does *not* know. Staleness past a
threshold is itself an alarm.

### Law 8 — Seams are weighted, not symmetric
"A leads, B one layer deeper" (Law 4) does not mean 50/50 on every shared
screen. Each seam has its own weighting. On Garden Detail, B is *thin* —
at the garden/system level there is little to *fix* (read-only monitoring);
B's job there is not repair but **triage-to-source**: identify the culprit
system and jump to the responsible node. The real B craft (calibrate, flash,
config) lives on Node Detail and the Fleet Console, not here. Don't force
symmetric A/B weight where the domain doesn't have it.

### Law 9 — Every action reports its true outcome
B's counterpart to Law 7. A is honest about the state of the *plant*; B is
honest about the state of *your last action*. Because B writes to physical
hardware, a pushed change is never done-until-confirmed. The UI must show the
real lifecycle — `pending` / `queued (wakes)` / `acked` / `applied` /
`failed` / `drifted` / `stuck` — never a premature "✓ done." This is not
abstract: config/calibration commands are queued hub-side (SQLite) and a
battery node accepts them only on wake (consent protocol), so a push to a
sleeping node is *structurally* pending. Saying "done" there is a lie; it must
say "queued — applies on next wake." The existing "In Sync / Config Attention"
state is the seed of this.

**Corollary — some failures are not UI-healable, and saying so is the honest
move.** A node stuck mid-flash that its own A/B rollback can't recover is a
"go plug in USB" case, not a "retry" case. Offering a retry button that does
nothing is worse than admitting remote repair is impossible.

### B structural rule — object- vs. task-centered

**B's atom is the Node** (A's was the Garden). Everything in B orbits the
device: Fleet Console is a node list, Firmware is nodes-to-flash, Node Detail
is one node, Onboarding is a new node. B is the *HR department for the workers*
that get their hands dirty outside — hire (onboard), brief (config), keep
current (firmware), sick-list (offline/attention).

B surfaces organize two ways, and the split is the design:
- **Object-centered** — "here are your nodes, pick one and work on it." The
  node's whole file in one place. → **Node Detail.** Single-node tasks live
  here: calibrate, sensor config, debug, power config.
- **Task-centered** — "what do you want to do? here are the nodes it applies
  to." Lead with the verb, the objects gather beneath. → a **dedicated batch
  surface**, earned only by a task that is a genuine multi-node action *with
  its own risk/feedback*.

Decision rule for "filter vs. own page":
- **Filtering a state** ("show offline / config-attention") → belongs *in* the
  Fleet Console. A filter is a task-centered view hiding inside an
  object-centered page; it is not a new screen.
- **A batch action with its own risk and failure handling** → earns its own
  task-centered surface. **Currently only Firmware/OTA qualifies.**
- **An authored object that exists at several scopes** (the one such object is
  the alert rule, `global | garden | system | node`) → **one editor component,
  invoked from each scope with the scope pre-filled**, never a surface per
  scope. The decision rule for "filter vs. own page" has a third branch here:
  not a filtered view, not a new screen, but *the same authoring component
  everywhere it's reached.* (Full treatment under Law 10; it is the sole
  authored exception the derived-not-authored law has to carve out.)

**You fire as a fleet, you heal as an individual.** Batch actions are
triggered task-centered (Firmware: "all to 0.1.8"), but the moment one fails,
the batch shatters into individual node states — and single-node state is
always Fleet Console territory. Three surfaces, three verbs: the **Fleet
Console diagnoses** (state), the **Firmware page acts** (batch action), the
**Node file proves** (evidence).

### Law 10 — Attention is derived, not authored
An **Alert Episode is not an authored navigation object** — it is a persisted
*annotation on a measurement* derived when a curve violates a Rule. Current
attention therefore has no top-level page of its own: it lives on the spatial
data it annotates (Overview → Garden Detail → Node Detail). The Episode itself
remains authoritative in `alert_events` and gains an orthogonal temporal
projection in Journal. Node Detail supplies local measurement evidence;
Journal supplies grow-wide time context. Neither projection creates a second
Episode authority.

Likewise, **garden-wide claims are derived, not authored.** "The greenhouse is
letting water get too hot in all systems" is not a new garden-level *rule* —
it emerges from the per-sensor thresholds that already live on Node Detail
("N of M reservoir nodes over their water-temp threshold"). No garden-rule
authoring surface; thresholds stay on the node. Derived over authored kills
whole categories of screen.

**The one authored thing — and why it does not get its own page either.**
Law 10 kills the *alert* as an object, but the **rule** that defines an alert
is genuinely authored: `alert_rules` is a CRUD table with `scope_type ∈
global | garden | system | node`, and rules **stack, they do not override**.
This is the exception the law must name explicitly, or the Config work
re-invents it. Two consequences fall out, both load-bearing:

1. **One editor, four call-sites.** Because a rule can be authored at any of
   four scopes, the naïve design gives each scope its own surface (Settings /
   garden header / system card / node Config) — which is Ch. 4's *"attention in
   four places with four meanings"* reborn one level down, moved from events to
   rules. The rule instead has **a single editor component**, invoked from four
   places with `scope_type`/`scope_id` pre-filled and nothing else different.
   Not a surface per scope.

2. **The rule *list* is one context-scoped view, not four filtered ones.** The
   dialog shows **every rule that reaches this thing** — inherited rules from
   above included, read from the same `GET /api/alerts/rules` the backend
   already sorts *global → garden → system → node*. Opened from a system card,
   from a node page, or from the garden header, it is the same list under a
   different default filter. The alternative — a scope-filtered list per surface
   — was tried and **failed a real case**: a system card reads *"EC above
   target"* (that text is `alert_events.rule_name`, from a **node**-scoped
   rule), and a system-only list under that card would be *empty*, stranding the
   very rule that produced the words on the card. A home you can only reach if
   you already know the path is not a home (Law 6). *(Cross-ref 6.4, 6.5.)*

Because the rule reaches nodes by an **exact `measurement_id` match** (a rule
for `ec_1` does not mean "every EC sensor"), "system scope" is a string filter,
not a guarantee — so the editor **proves its reach before you save it**: *"this
will watch 2 of 3 nodes here."* Authored, but shown its derived effect — the
author's-side counterpart of Law 6.

### Law 11 — Show the deviation, not the norm
The normal state gets **no representation at all** — not a quiet one, none.
This is stronger than Law 3 (weight scales with urgency): Law 3 says the calm
state is *soft*; Law 11 says it is *absent*. A permanent "in sync ✓" is noise
about a fact that is true 99% of the time, and it trains the eye to skip the
very row that will one day carry the exception.

The test is grammatical: **is this a value or a deviation?**
- A **value** informs at every level — 62% and 8% both tell you something.
  Always shown. (Battery.)
- A **deviation** is only ever news when it's true — "in sync" tells you
  nothing, "config pending" tells you everything. Shown only when true.

Arrived at independently four times, which is what makes it a law rather than
a preference:
1. **Completeness** is hidden entirely when everything reports (6.1) — there is
   no "all present" indicator.
2. **Config drift** shows only when drifted (6.5) — never "in sync".
3. **Healthy carries no reason** (Law 6) — green explains nothing.
4. **A reading's own freshness** appears only when that reading is stale by its
   own cadence (6.5) — never four identical "updated 2 min ago" strings under a
   header that already says it.

Corollary — **the deviation must be measured against the right norm.** Attempt
four first defined "lagging" as *behind the other sensors on this node*, which
is wrong: per-device intervals differ **by design** (custom mode), so a 60-min
sensor beside 5-min ones lags forever and is perfectly healthy. That definition
would have produced a permanent false alarm. The norm is the thing's **own**
expected cadence, never its neighbours'.

---

## 4. The Two-Sided Attention Model

The original UI had "attention" in four places with four meanings (health
banner, sidebar "nodes need attention," config-attention tile, alerts
badge). That was a symptom of no page *owning* the concept.

There are **two kinds of current attention, with two spatial homes** — and, per
Law 10, attention has **no dedicated list page at all**. The legacy `/alerts`
route has been removed now that its responsibilities live at their canonical
homes:

| Kind | Meaning | Mode | Home |
|------|---------|------|------|
| **Plant / setpoint attention** | A value is out of target range | A | *Now:* Overview + Garden Detail → Node Detail evidence. *History:* measurement-local on Node Detail and grow-wide on Journal. |
| **Technical attention** | Node offline/stale, config rejected, safe mode, expected readings unavailable | B | `/nodes` (Fleet) |

Current attention lives in exactly these spatial places and no third primary
Attention surface may drift in. Overview and Garden Detail carry the derived
verdict; Node Detail carries the concrete Measurement evidence. Over time, the
same authoritative Episode is shown locally at the Reading and projected onto
Journal's chronological axis. Journal is a time view, not another current
Attention surface. **Fleet is not a fourth Grower Attention surface**: technical
attention is a separate axis from Grower Attention, it is backend-owned as
`operator.needs_attention`, and Alert severity never contributes to it
([Fleet Contract](FLEET_CONTRACT.md) §12, §13). Not every visible technical
deviation is attention — an outdated firmware version is visible and
informational, not a call to act.

---

## 5. Page Inventory & Sitemap

Sidebar order communicates the mode split: **A-pages first** (daily, calm,
garden-first), then **B-pages** (operator console).

### Sidebar (top-level)

| Page | Route | Mode | One-sentence job |
|------|-------|------|------------------|
| Overview | `/` | A · reassurance | *Show each garden's health from a distance — and the one thing that needs attention, if any.* |
| Journal | `/journal` | A · joy/story | *Your growing story in a global calendar and day panel. Notes, expectations and alert episodes.* |
| Nodes (Fleet) | `/nodes` | B | *Which physical nodes does this hub manage, and which need technical attention or setup work?* |
| Firmware | `/firmware` | B | *Flash and OTA-update node firmware.* |
| Settings | `/settings` | B | *Configure the hub.* |

*(No `/alerts` route at all; the legacy page is removed and must not return —
neither to the sidebar nor as a renamed global list page. Sidebar remains
cleanly A: Overview + Journal; B: Nodes + Firmware + Settings.)*

**Individual gardens** appear as sidebar shortcuts (quick links to
`/gardens/:id`) — an A-convenience, not a separate section.

### Not in the sidebar (reached by drill-down)

| Page | Route | Mode | Reached from |
|------|-------|------|--------------|
| Garden Detail | `/gardens/:id` | A→B seam | Garden Card, sidebar shortcut |
| Node Detail | `/nodes/:id` | A→B seam | Fleet Console, Garden Detail |
| Onboarding | `/onboarding`, `/onboarding/:id` | B + C | `+ Add Node` |

### Key IA decision
**Overview *is* the gardens index.** There is no separate `/gardens` list
page — a flat list of gardens would duplicate the Overview's job. Gardens
are reached via the Overview cards or sidebar shortcuts.

---

## 6. Screen Specifications

The page inventory is **complete** — every screen below is specified. Specs
deepen here when built, not ad hoc elsewhere.

### 6.1 Overview (`/`) — Mode A, reassurance

**Feeling:** opening the gate to your own garden. Everything in view, still
far away, but you can see from a distance if something is "on fire." You
feel *at home* — because nothing is calling for you.

Composed of two elements only:

**A) The Steward (der Knecht)** — a single global greeting.
- Speaks for the **whole property**: worst-of rollup across all gardens
  (one red garden ⇒ property reads red). Honest rollup, no sugar-coating.
- Three states (green / amber / red), and **carries its reason** when not
  green (Law 6): not "amber" but "Grow Tent Climate — humidity rising."
- **Presence scales with urgency** (Law 3): green recedes to a quiet line;
  amber steps forward; red takes the stage. Not the same box recolored.

**B) Garden Cards** — "I can see all my beds from here."
Each card carries exactly (Law 2 — verdict, not evidence):
1. **Name** — location ("that's my Basement Grow").
2. **One verdict** — a single traffic light for the whole garden
   (worst-of rollup, one level below the Steward).
3. **The reason — only when not green.** Plain text ("humidity rising in
   Grow Tent"). No value, no graph. Green carries no reason.
4. **Freshness** — small "last update X min ago." Whispers when fresh;
   becomes the *reason* when stale past threshold ("no contact for 6h").
5. **The card is the door** — click → Garden Detail (where evidence lives).

**Explicitly not on Overview:** sensor sparklines, system breakdown, node
counts, "7/10 online," a permanent alert banner. The healthy state is
designed as *the face of calm*, not "the alarm banner in a quiet color."

**Discipline:** the space freed by removing node counts is **not**
backfilled. The emptiness *is* the at-home feeling.

**Stale / offline honesty — two-axis model (Law 7 in action).** Silence starts
at a **node** and surfaces at the **system** — a whole garden going dark is the
rare edge; the common case is one system falling quiet while the rest of the
garden still reports. So the Overview separates **two axes**:
- **Health** — computed from the *reporting* parts (ok < warning < danger).
- **Completeness** — what isn't reporting. **Hidden entirely when all report**
  (no noise about "everything present" — that's just healthy).

Rendering: a partially-silent garden shows its **health pill from the reporting
parts** (honest — green if the rest is fine) *plus* a grey row "*Climate* system
not reporting" (struck-WiFi); freshness keeps whispering ("Updated 2 min ago")
because the garden is *partially* live. A **fully dark** garden (rare) gets the
grey "No contact" card (the verdict *is* the incompleteness). Silence is named
at **system level** (claim); which node → Garden/Node Detail (evidence).

Steward: **health leads** (ok<warning<danger — an actionable known problem is
the headline). A **fully dark garden** is headline-worthy ("Greenhouse has gone
quiet — can't confirm it's okay"). **Partial silence** is a quiet grey sub-line
that does *not* hijack the calm headline ("Climate in Greenhouse isn't checking
in — the rest looks fine"), and every gap surfaces in the counts ("… · 1 system
offline"). Threshold per OQ1 (2×interval+grace, binary). Fixing *why* a node is
offline is Fleet Console's job; the Overview only tells the honest health truth.

**Naming (data correction):** a garden is a *place* ("Greenhouse"), a system is
a *method* ("NFT", "Climate"). Never fuse them ("Greenhouse NFT") — same class
of bug as the seeder names.

### 6.2 Journal (`/journal`) — Mode A (the product's time axis)

> **Frozen Alpha — see [Journal Contract](JOURNAL_CONTRACT.md) (v0.26).** The
> implemented surface is **Calendar + Day Panel**, carrying manual entries,
> **Expectations** (the authored future), and the read-only Alert Episode
> projection. Timeline is **not** an Alpha requirement and its absence is not a
> gap; a second temporal view needs a new product decision naming the
> information problem it solves. Reminders, task lifecycles, media projection
> and typed Grow lifecycle remain out of Alpha. The prose below records the
> reasoning that produced the surface; where it describes something not in the
> contract, the contract wins.

**Job:** *the story of your growing — past, present, and planned — in one
place, told through events, notes, and timelapse.*

**The organizing insight — a second axis.** Law 1 (distance = abstraction
level) is a *spatial* axis: gate → bed → plant. The Journal is a *temporal*
axis, **orthogonal** to it. Every other surface asks "*where* in the garden?"
(Overview, Garden Detail, Node Detail — all spatial). The Journal asks
"*when* in my growing life?" It is the counterpart to the Overview: **Overview
= now; Journal = past ↔ future.**

**Time is global, space is garden-scoped.** This is why the Journal is
**global/top-level, not garden-scoped** (correcting an earlier instinct):
climate belongs to a garden, but a grower keeps *one* grow-book, not one per
garden. Your day-old NFT and your two-month-old Dutch Bucket share no *spatial*
history but sit on the same *timeline of your life as a grower*. `/snapshots`
is **replaced by** `/journal`; timelapse becomes an *element within* it, not a
separate gallery — which makes the free-hook stronger, not diluted. (Resolves
old naming OQ.)

**Two entry origins (derived vs. authored, Law 10 on the time axis):**
- **Automatic events (derived)** — alerts fired, node came online, firmware
  flashed, calibration done, timelapse milestones. The system already knows
  these; the automatic track *alone* is a complete, valuable journal that
  needs zero user discipline. The grower *finds* a journal rather than having
  to keep one.
- **Manual entries (authored)** — "sowed seeds," "changed nutrient solution,"
  "repotted." **In Alpha, not deferred** — the retention argument: if the
  software can't hold manual notes, the grower keeps an external log, and then
  our journal is pointless. A split journal is worse than none; it must be the
  *one* place. The origin split stays *architectural* (derived vs. authored in
  code/behavior), not a phase boundary.

**Manual entries are not all free text — at least one type is structured.**
This surfaced from a Garden Detail question ("what sits beside the system
name?"), and it constrains the Journal: a **planting** is not a note, it is a
typed event carrying `crop` + `date` + `system` scope. Free-text notes cannot be
derived from — "Lettuce, week 3" is impossible if "sowed seeds" is just prose.
Consequences to design deliberately when the Journal is built:
- **Planting needs a counterpart: harvest** (or another end event). Otherwise a
  crop summary grows forever — the card would read "week 47" for lettuce eaten
  in week 5. Same lifecycle trap as reminders: anything that persists needs an
  end state. Ending a grow is a natural journal moment, so this is a feature
  *pair*, not a field.
- A planting event pairs naturally with the **user-set future** (stage 1): the
  expected harvest date turns "week 3" into "week 3 of ~13", and later makes
  deviation visible.
- Free-text notes stay free text. The typing applies to the events that other
  surfaces **derive from**, not to the grow-book prose.

**Reminders — the first thing in the A-world that *fires*.** Everything else
records what *was*; a reminder reaches into the future and nudges you. That
makes it behaviorally closer to an alert, and it inherits Law 9: **a reminder
that doesn't reliably fire is worse than none** (you relied on it). Therefore:
- **Hub-side scheduled, over the existing notification delivery** (Telegram),
  **never a browser-side timer** (which dies when the tab closes). Mechanically
  near-identical to an alert — same delivery path, trigger is "time reached"
  instead of "value crossed threshold." Reuses existing infra (Chrony time,
  SQLite queue, Telegram).
- **Two-channel, like the rest of the product:** *push* (Telegram — leaves the
  system, pulls you back) + *presence* (logged in the Journal on its day + a
  neutral bell/dot on the sidebar — waits for your return).
- **Neutral indicator color, never green/traffic-light** — a due reminder is
  not plant health; that would overload the traffic-light language.
- **The only Journal content with a lifecycle** (a trace of Law 9 in the
  A-world): planned → due → done. **Alpha = maximally simple:** fires once,
  appears in the Journal, done. No snooze, no acknowledge. **Recurring
  reminders parked** (would be a cron scheduler in a garden app).

**Reminders are not in Alpha.** The two-channel, hub-scheduled reminder below
was designed but deliberately **not** built: the future that Alpha ships is the
*recorded* future (an Expectation), not a *firing* one. Law 9 is why — a
reminder that does not reliably fire is worse than none, so it earns its own
pass or none at all. Recorded here as a decision, not a backlog item.

**Views — calendar + timeline, one distinct job each** (this is Mode A's
two-register split, a third time — structured/working vs. lean-back/story):
- **Calendar** (Alpha) — "what happened / happens on this day": discrete
  events, human-familiar with zero onboarding, and **the authoring surface**
  (click a day, write a note/reminder). The *working* mode → the default.
- **Timeline** (**not an Alpha requirement — v0.26**) — "how it unfolded over
  weeks": duration, continuity, growth as a flow, timelapse-native. The
  Calendar + Day Panel pair is the frozen Alpha presentation; a second view is
  not "missing", and reopening it requires naming the temporal question the
  Calendar answers badly (the Journal Contract says so normatively). Its
  strongest motivation — timelapse — has no Journal projection yet, so the
  story view would precede its own material.

**Filter is Alpha-core, not nice-to-have** — it is the solution to this page's
defining problem (density is to the Journal what calm is to the Overview).
Three gardens × (alerts + sowings + timelapses + notes) on one global timeline
is a data pile; without filtering the page is unusable for a serious grower.
Filter by garden / system / event type. **Filter state is shared across views**
(calendar ↔ timeline), never re-entered per view. Per-garden color variation
is the *visual* side of the same concern.

**Future in three honest stages** (honest-system-state applied to the future):
1. **User-set** — **implemented (v0.26) as the `expectation` subtype.** The
   grower writes "expected germination" on a future day (often off the seed
   packet). It is the *only* subtype allowed ahead of the hub clock, and it has
   **no lifecycle**: it never becomes due, missed or fulfilled. What actually
   happened is a separate record on its own day, which is exactly what makes
   "expected day 7, happened day 11" readable. Everything about a firing,
   acknowledging, completing future stays out (that was the reminder idea
   below, which Alpha does not implement).
2. **Catalog reference overlay** (Free, after auto+manual) — pick "Tomato —
   balcony" → typical growth/harvest durations imported from a database as an
   overlay. Not the user guessing, not AI — *genus knowledge*. Makes deviation
   visible without the user setting the expectation.
3. **AI prediction** (Pro moonshot) — estimate from *your* timelapse/data. The
   real differentiator, above the catalog.

**Law 10 stays intact:** the Journal is a *view* over derived events, not an
Alert Episode store. `alert_events` remains the Episode authority. The same
Episode is projected two ways: spatially onto Node evidence ("where") and
temporally onto Journal ("when"). No fourth current Attention surface sneaks
back in.

**Alarm-aware:** a joyful timelapse frame must never sit beside a red garden as
if nothing's wrong.

**Backend fact — timelapse rendering is user-triggered, not automatic.**
Snapshots are the automatic/scheduled primary data; a *timelapse* is a
user-requested background render (`POST .../camera/timelapse`; a generated
asset, auto-deletable under disk pressure). This is *why* "notify when the
render is done" belongs (the user kicked off a minutes-long job and walked
away) — via the same two-channel path as reminders (Telegram + hub indicator).
The WebSocket event is `timelapse_render_finished` (not `_completed`): it
carries **success and failure**, so the indicator needs an honest "render
failed" face, not only "video ready" (Law 9). Timelapses are per-node in
Phase 1; the Journal aggregates them onto the one global timeline
(garden/system-scoped multi-camera timelapse is schema-supported, later).

### 6.3 Nodes — Fleet (`/nodes`) — Mode B (the operator surface)

> **Frozen Alpha — see [Fleet Contract](FLEET_CONTRACT.md) (v0.27).** The
> contract owns the Fleet read model, the Setup/Operational split, the
> Operator Verdict and its reason taxonomy, the query-cost invariant, and the
> implemented `GET /api/fleet` Production surface (**Frozen Alpha implementation
> complete**). The prose below records the reasoning that produced the surface;
> where it describes something the contract decides differently, the contract
> wins. The surface is named **Fleet**; "Fleet Console" is the historical name.

**Job:** *which physical nodes does this hub manage, and which need technical
attention or setup work.*

- **This is the triage surface — state, not action.** Object-centered in
  layout (node list), state-driven in purpose. You come here to *diagnose*
  and then jump into the individual node file to *act*. It is not a "table
  with buttons"; it is the fleet's technical state at a glance, filterable
  by state.
- **This is a fleet view, not a second grower-glance.** A flat list of all
  nodes across all gardens is B, not A — the grower thinks in gardens, not
  devices, and reaches nodes via drill-down, never via a flat index.
- **The node is the Fleet atom** — not a device, a measurement, a sensor or a
  firmware artifact.
- **Two semantic sections: Setup and Operational.** *Setup Nodes* are active
  registrations still being discovered or onboarded; their seam is the
  Onboarding wizard, and the section disappears entirely when it is empty.
  *Your Nodes* are provisioned registrations; their seam is Node Detail. A
  node that is offline, stale, config-rejected or unassessable is still
  operational — technical deviation never moves it between sections.
- **Format: structured rich rows**, not a card grid and not a spreadsheet.
  Four semantic zones — *who/where · technical context · deviation/reason ·
  detail seam* — aligned across rows so a fact has the same address on every
  row. Column headings were tested and rejected: a heading promises content,
  and a `STATUS` heading over a column empty on most rows makes silence look
  like missing data.
- **Law 11 governs the row: normal state is silent.** No `Operational`, no
  `Healthy`, no `In sync`. A quiet node simply leaves the deviation zone
  empty. *(This supersedes the earlier heartbeat-sparkline column, the
  permanent battery column with its `—` for wired nodes, and the reboot
  flag — a value that is fabricated when absent is worse than no column, and
  reboot counters are Node Detail diagnostics.)*
- **Verdict here, evidence one layer deeper.** Fleet states *that* a node
  deviates and gives one concise reason; Node Detail proves *why*. The
  backend owns the verdict, the reason ranking and the needs-attention
  predicate — the frontend ranks nothing.
- Owns **technical attention** (Ch. 4). **Filtering state lives here** —
  filters, not separate screens (B structural rule). `Needs attention` is
  backend-owned; search and garden/system scoping may be presentation
  filters.
- **Firmware deviation is summarised, never managed.** Fleet may say a node's
  firmware differs from the hub artifact (informational, not attention);
  artifacts, uploads, flash and OTA remain the Firmware page's job.
- **Receives failed batch actions — once an OTA lifecycle exists.** When a
  firmware rollout can partially fail, the broken nodes surface here and link
  to Node Detail for the *why*. Fleet shows the state and links to the fix; it
  does not run the fix itself. Alpha has no executable OTA, so no
  `updating` / `failed — rolled back` / `stuck` state may be invented for it
  yet.
- **Multi-select → batch actions (parked, layout detail):** selecting several
  nodes reveals batch actions (batch assign, batch config-push) — batch
  capability without a dedicated page per task. Deferred.

### 6.3b Firmware (`/firmware`) — Mode B (the one batch-action surface)

> **P6.5b candidate · Living Firmware**. The accepted P4.2/P5 refinements
> supersede the earlier layout and speculative rollout examples below.
> Hardware links to `/nodes` and `/firmware` through stable route tabs.
> Firmware search and direct upload precede the selected file, library,
> available release text, technical information and section actions.
> Device groups show ready, updating and other nodes. Selection is in memory
> for a single page load and bound to one SHA. The Hub supplies
> [file and node readiness](../OTA_HUB_PRODUCT_INTEGRATION.md#411-hardware-workshop-library-p65b-candidate).
>
> Upload uses `/firmware/upload`. A single node from Device and a selection of
> 1–64 nodes both pass through `/firmware/review`. Only explicit confirmation
> creates a request. A response lost in transit allows manual replay of the
> same payload and key. A conflict requires fresh review. `/firmware/update`
> identifies operations by ID. `/firmware/node/:nodeId` shows the individual
> update and available recovery actions. Only `succeeded` confirms an update.
> A reconnect intent still needs a new eligible node report.
>
> `/firmware/usb` keeps HubDirectFlash and WebSerialFlash. The existing
> `/firmware?reinstall_node=…` entry uses the identity-checked Hub path.
> A running or unresolved operation prevents reinstallation.

**Job:** *update firmware across the fleet — a mass action with its own risk.*

- The **only** task-centered batch surface that currently earns its own page:
  OTA across many nodes is a genuine mass action with rollout waves and
  mid-flight failure risk that a table filter cannot carry.
- **Honest transition states (Law 9), not "version in red":** a half-flashed
  node is the most dangerous, most *ambiguous* state in the system — still on
  0.1.7 (never arrived, harmless), `pending` on 0.1.8 (queued, waits for
  wake, harmless), or died *between* (A/B partition half-written, emergency).
  Three urgencies behind one red number. Name the transition honestly:
  `updating…`, `update pending (wakes)`, `failed — rolled back to 0.1.7`,
  `stuck`. Red draws the eye; the word carries the truth.
- **Lifecycle spans two surfaces:** rollout *starts* here; a *failure*
  shatters into individual node states shown in the Fleet Console; the
  *retry/restart* returns here (actions live where actions live).
- **Stuck ≠ retry** (Law 9 corollary): a node whose A/B rollback can't recover
  is a "go plug in USB" case. The UI must say remote repair is impossible
  rather than loop the user on a dead retry.

### 6.4 Garden Detail (`/gardens/:id`) — Mode A→B seam (A-dominant)

**Feeling:** walking *through* the greenhouse door. You stand inside. You
see the systems (your NFT table, your tomato Kratky, your flood-and-drain),
you see the plants and how they're doing — but you do **not** have a finger
in the water taking the temperature. Reading the actual EC value / the 24h
curve is the *Node Detail* action (kneeling at the plant). Here you stand
upright: you *see* system state and form the hypothesis ("tip-burn in the
NFT… maybe EC too high"), you do not confirm it here.

**What a "System" is:** a **physical growing method** (NFT, Kratky,
flood-and-drain), defined by the spatial/functional belonging of its nodes.
One NFT groups its reservoir node (EC/pH/level) + a camera node (films the
grow) + maybe a climate node — several nodes that systematically belong
together. This emerges organically and is the correct model.

> **Data correction:** the current frontend's system names (*Reservoir &
> Dosing*, *Grow Tent Climate*, *Passive Bed West*) are a **SQL-seeder
> artifact** — the seeder grouped one system per *function* where the model
> wants one per *growing method*. When building Garden Detail, follow the
> NFT/Kratky/flood model, not the seeder output. The screenshot lies about
> your own model.

**Why the door earns itself (Law 5): decompression.** The Garden Card gave
the worst-of rollup — the single worst state of the whole garden. Garden
Detail unpacks it: *every* system, each with its own verdict, reason, and
source node. You go from "this garden is amber" to "concretely: the Grow
Tent climate node reports humidity over target — and by the way, the NFT is
green but its EC has been drifting up since yesterday." The worst-of rollup
*necessarily hides* everything but the worst; this is where the hidden
becomes visible again. That is the evidence the card refused.

**What it is, at heart:** the place where **the grower's eyes meet the
system's sensors.** You see the tip-burn; NodeGarden doesn't (plant-vision
is a Pro moonshot). The human brings the symptom, the system brings "EC in
the NFT: warning." They meet here and close the loop.

Per system, Garden Detail shows:
1. **System verdict** — one traffic light for the growing method.
2. **Reason when not green** (Law 6) + **source node** reference.
3. **Current camera frame** (a *sight*, not a metric — see 6.6), when the
   system has a camera. This is where "I see the plants" becomes literal UI.
4. **Triage-to-source** (Law 8): click the warning → the responsible Node
   Detail. B is a pass-through here, not a fix-in-place.

**Does NOT show:** individual sensor nodes spread out, or per-sensor curves.
Those are one click deeper (Node Detail). Garden Detail is system verdicts,
not node inventory.

**Two tiers on the page:**
1. **Systems** (top) — the growing methods, where the plants are. The stars.
2. **Garden-wide nodes** (below, quiet) — nodes scoped to the *garden* itself,
   not a system (e.g. one climate node for a greenhouse serving many systems;
   or a node whose system was deleted but the node lives on). A node MUST
   belong to a garden (SQL constraint) and MAY belong to a system.

   Rendered as a **flat, sleek table**, placed low (Law 3 — infrastructure is
   context, not harvest; it whispers until needed). Each row carries **A
   insights, not B telemetry**: name, its one verdict, maybe the current key
   value, freshness. *Not* firmware/sync/reboots — that is the evidence Node
   Detail carries and the telemetry the Fleet Console owns. Click a row →
   Node Detail (the proof). Same pattern as the Fleet Console, garden-scoped
   and A-toned.

   - **Equal weight in the rollup** (decided): a garden-wide node counts as
     heavily as a system in the garden verdict. Rationale — **scope follows
     user intent, not hierarchy convenience.** Placing a garden-wide node is
     a deliberate act meaning "this measurement matters for the whole garden";
     under-weighting it would betray that intent. It is first-class because
     the user made it so.
   - **Alarm travels up, position stays down** (Law 3 before layout): the
     table lives low and calm, but a *critical* garden-wide node must surface
     into the garden verdict feeding the card and the Steward. The rollup MUST
     include garden-wide nodes or it lies. The table stays put; the alarm
     travels.

**Garden-wide correlation claims (derived, Law 10).** Correlation is
garden-scoped — systems in one greenhouse share a climate, so "water is too
hot across all systems" is a meaningful garden-level claim. It is **derived,
not authored**: it emerges from the per-sensor thresholds on Node Detail
("N of M reservoir nodes over their water-temp threshold"), not from a
garden-rule authoring surface. Three things, kept separate:
1. **The claim** → shown on Garden Detail as a derived verdict.
2. **The evidence — a member list, not a graph** (Law 1: proof at the garden's
   abstraction level). "Water temp over target — NFT 24°C, Kratky 25°C, Flood
   24°C, all over 22°C." Each entry links down to the full Node Detail curve.
   The member list is cheap and enough for Free; no multi-node overlay needed
   to back an honest claim.
3. **Deep investigation (multi-node overlay on one time axis)** → *parked*,
   this is analysis, not evidence — the same fleet-size/sophistication
   gradient as cross-node history; Pro/later. Nothing lost: the per-node curves
   are the raw material; the overlay is a later query over them. When it comes,
   it is **garden-scoped** (reached from the garden claim), not a Node Detail
   add-on (which would break Node Detail's "one node, one instrument" atom).

#### Identity actions — the header, and the objects with no header (v0.21)

v0.19 gave the Node header its second job (identify the object → act on it as an
entity). This retrofits that to Garden Detail and closes the generalisation.

**An object with a page carries its actions in that page's header; an object
without a page carries them in the card menu on its *parent's* page.** The
garden has a page, so its header owns rename · edit description · new system ·
delete — and, one tier down, a **system** has no page (the separate system
route was deliberately never built), so its actions live in a `⋯` menu on the
system card *here*. This is the same rule read at two levels, and it is what
tells you the Overview's Garden Card gets **no** menu: the garden's actions are
in the garden's own header, not smuggled onto the card that merely links to it.

The action sets are contract-shaped, not guessed, and the differences are
ontological rather than cosmetic:

- **Garden** (`PATCH /api/gardens/{id}` takes `name` **and** `description`;
  `POST .../systems`; `DELETE`): rename · edit description · new system · delete.
  No `find` — a garden has no LED; only nodes do. The description field is real
  here and absent on the system — so it is offered here and not there, rather
  than invented for symmetry.
- **System** (`PATCH .../systems/{id}` takes `name` **only**; `DELETE` sets
  member `system_id = NULL`): rename · alert rules… · delete. No description
  (the field does not exist — the earlier "unblocked" note was mis-filed; it
  belongs to the garden). No `find`, no move (systems are garden-scoped).

**Delete is a precondition, not a confirmation — because the contract says so.**
`DELETE /api/gardens/{id}` **409s while any node is assigned** (`ON DELETE
RESTRICT`); there is no "no garden" (garden_id is `NOT NULL`). So the common
branch of the delete dialog is not "are you sure" but "move these N nodes
somewhere first" — with a target picker over the *other* gardens, because the
only way out of a garden is into another one. Only an already-empty garden shows
a real red confirm. The two branches say two different true things instead of
one convenient false one. (System delete is the lighter case, consistent with
the ontology: a system lets go of its nodes — `SET NULL` — a garden does not.)
This is also the answer to the v0.19 blocked question ("homeless or cascade?"):
**neither — it's refused**, and the refusal is the UI.

**Lifecycle invariant despite the polymorphic schema:** `alert_rules.scope_id`
is plain `TEXT` with no FK across Garden/System/Node scopes. Topology deletion
must therefore explicitly reconcile direct Rules and their OPEN Episodes. A
deleted scope may not leave an orphan Rule or stranded OPEN Episode; historical
Episodes remain attributable and carry a truthful administrative/topology
closure reason. The frontend must not infer lifecycle meaning from an absent
scope JOIN. Storage and response-shape details belong to Alert Lifecycle 2B.

### 6.5 Node Detail (`/nodes/:id`) — Mode A→B seam (the real seam)

**Feeling:** kneeling at the plant, finger in the water. This is where you
*read the actual value*. The node is interrogated as an instrument. It is the
**destination**, not a waypoint — and at the destination, withholding is
friction, not restraint.

#### The header carries the preconditions

A phone permanently shows time, battery, signal, wifi. Not because they matter
most, but because they are the **conditions everything else runs under**. Same
here: the tabs show values, **the header says whether you can trust them.**
This is Law 7 one level down — the page admitting what might be wrong with
*itself*.

The test for header membership: **does its failure mode invalidate everything
below?**
- **Freshness** — 6h of silence makes every number below a fossil.
- **Power** — at 4% there's an invisible "…and this stops soon" under it all.
- **Signal** — explains gaps in the data before you blame the sensor.
- **Config drift** — a node still running the old interval measures something
  other than what you think it measures.

Anything without that property belongs in a tab.
**Power is always shown (a value); config only when drifted (a deviation)** —
Law 11.

**Signal is bars, never dBm.** A phone doesn't show you RSSI either; −67 dBm
says nothing to a grower. RSSI history → the Device tab.

**The pill is the worst of BOTH axes — readings *and* device.** Deriving it
from readings alone let the header contradict its own chips: healthy readings
beside an 8% battery rendered "Healthy" next to a red chip. Two claims, one
header, one of them a lie.

#### The header's second job: acting on the object

The header **identifies** the object — so it is also where you act on the
object **as an entity**. That is a different category from the preconditions,
which is why it *feels* right even though the precondition test says no. Named
here for the first time; it yields a clean three-way split:

- **Header → identity:** rename · move · find · remove. *Which thing is this,
  and does it exist?*
- **Config → properties:** sensors, thresholds, intervals, power mode. *How does
  it work?*
- **Device → maintenance:** reboot, reflash, factory reset. *Make the hardware
  do something.*

Renaming doesn't change how the node works; deleting isn't a configuration —
nothing can be configured into non-existence.

**The API already encoded this and we hadn't looked:** `PATCH /api/nodes/{id}`
edits exactly `name` · `garden_id` · `system_id` — nothing else, and
`provisioning_state` explicitly not. The identity category existed before we
named it.

**It also handed us an action we'd never have invented:**
`POST /api/nodes/{id}/commands/find` — *blink the onboard LED*. That is identity
in the physical world (*"which of these five grey boxes is it?"*), so by our own
rule it belongs in the header. Law 9 applies: it returns `202 pending`, so the
UI says **"sending → blinking"**, never "✓". And on a sleeping battery node it
can only report **"queued — it will blink when it wakes, which won't help you
find it right now."** Honest beats helpful. *(The find outcome is a command
result, not a precondition — it must not join the chip row.)*

**"Remove from Hub", never "Delete Node"** — prescribed by `api_endpoints.md`,
and it is the mental model, not the wording:
- **The measurements stay.** SQLite is wiped (config history, calibrations,
  events, snapshots); **InfluxDB keeps everything** under the same `node_id` tag
  and expires it via retention.
- **`node_id` is derived from the chip's MAC**, so a re-provisioned device emits
  points with the *same tag* — old and new **merge seamlessly**. The gap is
  visible in the graphs, and that continuity is desirable.
- **The device is untouched** — firmware, WiFi and NVS remain; if it's still
  powered on it is simply **rediscovered**.

So "Delete" would be false in both halves: nothing is deleted, and it *is*
reversible — the thing comes back on its own. The hub merely forgets it.

**This closes the parked "there is no editing surface" gap**, and generically:
**an object's page header carries the actions on that object.** The same applies
to Garden Detail — but the *action set is object-specific*, and so is the
honest label:

| | Node | Garden | System |
|---|---|---|---|
| rename | ✓ | ✓ | ✓ |
| move | ✓ (garden/system) | ✗ — a garden lives in nothing | ✓? |
| find | ✓ (it has an LED) | ✗ — an idea can't blink | ✗ |
| remove | ✓ **soft** | **hard?** | **hard?** |

**The label follows the ontology, not a house style.** A node is *a thing in the
world* the hub merely tracks — you can only make the hub forget it. A garden is
*pure hub-side metadata*; deleting it is a genuine delete, so **"Delete garden"**
would be the honest word there, not "Remove". Copying the node's label onto the
garden would be consistency-as-reflex instead of honesty-as-rule.
**Open before building it:** what happens to the nodes of a deleted garden — do
they go homeless, does it cascade? An API question; without it the confirmation
is fiction.

#### Power: solar is not a power mode

The node measures **`usb_present` — an actual voltage reading, not a flag** —
plus the battery trend. A solar panel, a power bank, a USB brick, a laptop:
**physically identical to the node.** It cannot tell them apart and never will.

So the source isn't modelled. We report what's measurable — "Battery 84% ·
charging" — and the user knows what they plugged in. A "Solar" label would be
an authored field that can verify nothing (the `System.method` trap, third
instance). The charge cycle a solar user actually wants — *"is the panel
keeping up?"* — is in the **battery curve**, not a label. Derived, not claimed.

*Consequence for the firmware backlog: no fourth power mode is needed.* Solar
is battery mode with external voltage sometimes present — `usb_present`
(exists) plus a trend (derivable from history).

The honest state space (mode × measured voltage × measured charge):

| | shows |
|---|---|
| wired | plug · "Wired" |
| battery, no external | Battery 84%, falling |
| battery, external | Battery 84% · **charging** ← solar/power bank/brick, indistinguishable |
| backup, external | plug · backup ready 100% |
| **backup, external lost** | **"On backup — 84%"** ← *this* is the news |

The last row is why the slot must be permanent: **it earns its place through
what it can become**, not through completeness.

#### Tabs derive from config, not from data

**Readings** (if sensors are configured) · **Camera** (if a camera is) ·
**Config** · **Device**. Default = the first that exists.

From *config*, not "images have arrived" — otherwise the tab pops into being
when the first frame lands, and a freshly flashed camera node has no camera tab
at all. Derived from config it shows *"waiting for the first frame"* instead —
the Stage-3 pattern from the empty-state staircase, reused unplanned.

**Camera gets its own tab — this overturns 6.6's "the camera is a sensor like
any other here."** A camera has no number, no range, no threshold, no strip: it
shares **not one column** with a reading row. A separate tab is honest, not
evasive. A camera-only node then simply has no Readings tab.

**Firmware is merged into Device.** `node_events` already carries categories
*lifecycle · connectivity · command · **firmware** · sensor · camera · system*
— firmware events live in the same stream as reboots and dropouts. The split
existed only in the tab proposal, never in the data. *(Open: "Device" with a
flash button is linguistically off — diagnosis is reading, flashing is acting.)*

#### The Camera tab

**Feeling: the one surface where the software stops judging.** Every other
surface derives a verdict — traffic light, threshold, reason, rollup. **A
picture judges nothing.** So: no chrome, no annotation, no verdict — *the frame
is the content*. (Pro AI would later add a judgement on top; Free is pure
seeing.) It is also why a camera cannot be a reading row: no value, no range,
no threshold, no strip — nothing to measure it against.

**One home, two views.** Timelapses are **node-scoped in the API**
(`POST/GET /api/nodes/{id}/camera/timelapse`) — they belong to the node and
never lived in the Journal. So the **Camera tab is the library** (this node's
assets, ordered here — and the order was given here), and the **Journal is the
narrative** (it *shows* the same assets at their moment on the time axis). Law
10: the Journal is a view over derived events, not an object store. Same shape
as Overview → Garden Detail: **the place owns, the view shows.** No Media tab,
no split, no double filing.

**The split of verbs:** Journal = automatic, anchored to a planting event, pure
enjoyment. Camera tab = custom, deliberate, work. The A-register split
(reassurance vs joy) applied to images.

**The frame is the same slot, always: the most recent view available.**
Wired + online → live. Otherwise → the last snapshot with its age. **No error
state, no apology, no empty box.** A battery camera can *never* stream
(`409: "live stream not available for battery-powered nodes"`) — that is
physics, not a fault, and physics needs no apology.

**The scrubber: click to look, drag to select.** The range is chosen **in the
material**, not typed into two date fields. It is the instrument counterpart of
the timelapse: same data, two verbs — *watching* (Journal) vs *examining* (here).

**Pruned frames show an honest gap.** Retention deletes the file but the backend
deliberately keeps the record (`fetch_status → 'pruned'`, *"metadata preserved
for timeline continuity"*). So the scrubber says *"this frame is gone — the hub
still remembers it was taken at X"* instead of silently folding time. **Law 7 on
the time axis, inherited rather than invented.**

**Full screen + arrow keys.** Arrows step through frames anywhere in the tab
(guarded: never while typing). A timelapse **plays its own snapshots** — the
honest rendering, since a timelapse *is* its snapshots sped up.

**The library is a way, not a dead end.** A finished timelapse must look
playable: label · frames · size · *watch*, hover, magnify. A finished render
that ends in a line of text strands the product's own free-hook.

**Law 9, three times:** render is disabled while one runs (`409` — one per
node); `rendering` and `failed` are equal outcomes in the library; the dialog
says up front that it can't be cancelled. **And failed offers a retry — where
the stuck node forbade one.** Same law, opposite result, because the physics
differ: re-rendering is cheap and the cause may be gone; a bricked node can't
be fixed by clicking again.

**Storage** shows count · size · daily rate · retention, with a **real link** to
Settings (gateway pattern — the control stays home, the signpost travels).
*Written as prose it was a dead end; a signpost that only describes the way
isn't one.* **The "SD card full in X days" projection is deliberately absent:**
`estimated_daily_bytes` gives the rate, but the endpoint doesn't know free disk
space — without it the projection is fiction.

#### The auto-growing timelapse (a Journal decision, recorded here)

A user notes *"sowed strawberries in System A on day X"*; the system has a
camera; from then on the hub **grows a timelapse from that day**, longer each
day. The user just opens the Journal and watches what became of them.
**Automatic enjoyment** — the user never *orders* a timelapse; they record a
fact and the film falls out. Derived, not configured.

It lands on an object we already decided: the **typed planting event** (v0.17,
`crop` + `date` + `system`). The same event labels the SystemCard *and* anchors
the film — two unrelated needs on one object, which is usually the sign the
object is right.

**It must be appended, never re-rendered — for correctness, not performance.**
Snapshots are removed by `snapshot_retention_days`. A 90-day grow with 60-day
retention: re-render on day 90 and you get days 30–90. **The germination — the
whole reason anyone looks — no longer exists.** A film that grew incrementally
still has it: it was written while the images were there. **The timelapse is the
only thing that survives retention.** (The compute saving is real but secondary.)

**Third instance of the lifecycle trap** (after reminders and "week 3"): it
would grow forever — the strawberries are long eaten and the film runs on.
**The harvest ends it** — and it is the *same* harvest event that stops "week
47", which confirms planting+harvest is a **pair**, not a field.

**Backend work this UI idea implies** (none of it exists): an **anchor** to the
planting event; a **lifecycle** (growing / closed at harvest); and **append**
semantics — the API today only knows *"render from snapshots in a range"*, a
fresh render per call.

*Open:* whether the Journal also places *custom* clips on the timeline is a
Journal decision, not a Camera one. Multiple cameras in one system are **not** a
problem — two angles on one grow are two films; nobody expects them spliced.

#### The Readings tab: rows, not a grid

The structure is **Garden Detail's garden-wide node table, one level down** —
full-width rows, ~system-card height, expanding downward. The user already
knows the gesture.

```
[●] name │ value │ deviation │ min/max │ strip │ ›
    expand ↓  chart ⇄ heatmap  ·  "Watched by"  ·  history
```

**Why this isn't the "boring rows" first rejected:** those *stretched* the
width (a value left, a desert, a pill right). These **fill** it — five aligned
columns, and the alignment across rows is the feature: you scan the value
column and the strip column straight down.

- **Rows use dots; cards use pills.** That's the convention of the pattern
  being borrowed. (Cards elsewhere keep the pill top-right — a page-wide
  convention beats local convenience.)
- **The middle column carries the deviation only** (Law 11): the alert reason
  when bad, the reading's own freshness when *it* is stale, otherwise **empty**.
- **Critical rises to the top and arrives already open** — Law 3 applied to
  **order and disclosure**, not just size. *(Cost: positional memory. Note the
  Overview does **not** sort its garden cards by urgency — if this is right,
  that is wrong. One decision for both, still open.)*

**There is no view toggle, and that is the finding.** Four rounds were spent
arguing which element belongs in a card — chart? strip? gauge? — and a toggle
was invented to escape the choice. The argument was an **artefact of the
structure**: the card had to be the whole story, so one element had to win.
Split row from expansion and every element gets its own home; there is nothing
left to choose. The toggle dissolved because the problem that created it did.
*(Same mechanism as the strip earlier: an element invented to solve a
self-inflicted problem.)*

**The toggle's honest home is inside the expansion** — graph ⇄ heatmap. By
expanding you already chose depth; the question is now *which question am I
asking of the history*, not *what is my card*.

#### Every question has exactly one home

| | question | home |
|---|---|---|
| Q1 | What is it now? | row, the big number |
| Q2 | Is that okay? | row, strip + dot |
| Q3 | What has it been doing? | chart |
| Q4 | When did it break, how long, did it recover? | chart + history |
| Q5 | How stable is it? | row, min/max |
| Q6 | Is there a rhythm? | heatmap |
| Q7 | Why *these* bounds? | "Watched by" |

No question has two homes. Anything added later must bring a **new question** —
otherwise it's duplication. This killed: `avg` (twice), the last-three-raw-values
(the tooltip does it better), the coverage line (Law 5 — the expand shows it
more precisely), and per-row freshness in the normal case (Law 11).

#### The scale is derived — and range-independent

**There is no `domain` field in the backend.** The scale = **rule thresholds ∪
actual values, plus padding.** It must contain the thresholds (else the bands
are invisible) *and* the values (else the marker sits outside its own strip).

**It must never depend on the selected range.** Computing it from the selected
window made the marker move while the value stood still — the same reading at
72% and 79% depending on a time button. Take the **widest window available**:
the sensor's whole known world, not what you're currently looking at. *The
range is a question asked of the data; it is not a property of the sensor.*

Bonus: this fixes a chart lie. A 24h curve rescaled to its own span turns noise
into drama. A fixed axis shows honestly that not much happened today.

#### Bands, rules, and the cascade's home

- **Rules stack across scopes** (`global | garden | system | node`) and do
  **not** override. They render as **nested zones** for free: paint warning
  first, critical on top → amber 2.0–2.6, red above 2.6. What looked like a
  problem is what a grower expects.
- **Severity maps 4 → 3.** `info` → blue **reference line, not a band** (a
  notice, never an alarm, and it never colours the verdict — "tell me when the
  reservoir drops below 50%, not because it's bad"). `warning` → amber.
  `error` + `critical` → both red: there is no grower difference between "act
  now" and "act now". **The UI authors three, renders four** — `error` can
  arrive via API and is rendered honestly, but is never offered, because you
  must not offer a distinction you cannot show.
- **"Watched by" is the cascade's first home** — and it closes a Law 6 breach:
  *the bands were signals without reasons.* Where do 2.0 and 2.6 come from? From
  the page: nowhere. It never looked mysterious to the person who wrote the
  numbers.
  ```
  > 2.0   attention   everywhere
  > 2.6   critical    this node ✎
  ```
  You see **everything that watches this reading**; the pencil appears only on
  what this node may edit. Inherited rules link to their source.
- **The curve colours itself by the zone it is in**, with hard stops at the
  thresholds — not by the sensor's current state. Painting the whole week red
  because EC is critical *now* smears a present-tense fact across the past.
- **Thin lines on the thresholds**: the band shows the zone, the line shows
  where it starts — and ties the chart to the rail beside it.
- **A dot on the last point** ties the curve back to the row's big number.
  These three are the only chart ink allowed: each adds information. An area
  gradient would be pretty and say nothing.

#### The toolbar is the query

`24h · 7d · 30d · All · [free window]` — the presets are **our guesses** about
what you want to know; **"All" is an actual statement** (my whole grow); the
free window is the honest escape hatch. *Caveat: "All" is retention-bounded
(`retention_days_raw` / `_downsampled`), and the API caps raw at 10k points, so
long windows must go downsampled.*

**Export lives here because the toolbar *is* the query** — this node, this
window — and the export is that query materialised. Per-reading export would be
four clicks for one answer. *(Format, scope and backend support: open.)*

#### The two-axis model applies here too (v0.14, one level down)

A stale sensor is **incomplete, not unhealthy** — its value might still be fine;
we just can't confirm it. So: **grey, never amber**; it makes no health claim,
which is exactly why a "Healthy" pill beside it is honest rather than a lie —
the same shape as a garden card reading Healthy above "Climate system not
reporting". Health derives from the **reporting** sensors; the header gains a
grey chip *"N sensors not reporting"*, hidden when all report.

**Stale = `now > last_seen + 2 × its own interval + grace`** (OQ1), never
"behind its neighbours" — see the Law 11 corollary.

#### The Config tab — two states, a risk gate, one embedded editor (v0.22)

Config is not a form; it is a **two-state system** made honest. There is
`desired_config` (what the node *should* run) and `applied_version` (what it
*does*), with `sync_status ∈ in_sync | pending_delivery | pending_ack |
rejected | unknown`. A sync header carries this at the top of the tab — it is
the spine, and every section is a lie without it. Saving never shows a bare
"✓": it shows the true path — *Sent* (`pending_ack`) → *In sync*, or *Rejected*
with the reason; on a sleeping battery node, *queued (wakes)* (Law 9, the same
rule the whole tab is built on).

**Sensor config is read-only by default; "Edit" arms it.** Unlike every
hub-side action so far (rename a garden, delete a rule), sensor config writes
**real hardware** — a wrong `pin` or `type` makes a node measure nothing, and an
offline node can't be re-configured remotely (not-UI-healable). But you change a
sensor once at onboarding and never again: **99% of visits are reading, not
writing.** So the resting room is display; a deliberate "Edit" is the operating
room. The risk note stays *calm* — informational, not amber-alarm — because the
real warning is precise and local: each configured device is checked against
`discovered_hardware` (what the node physically found on I²C / 1-Wire / analog),
and a mismatch is flagged *there* ("GPIO99 not an analog pin"), before push. The
tab informs continuously; the sensor row alarms only when wrong. Shouting stays
reserved for "it's on fire."

**Thresholds = the Package-A rule editor, embedded with `scope=node`.** This is
the fourth call-site that proves "one editor, four call-sites" (Law 10): not a
new component, the same one, scope pre-filled. The list shows this node's own
rules (editable) *and* inherited rules from higher scopes (read-only, with a
link to where they live) — the cascade made local, the pencil appearing only on
what this node may edit. The device→measurement seam matters here: the editor
watches **measurements**, config edits **devices**, and one device is 1-to-many
(`bme280` → `air_temp_1`, `humidity_1`, `pressure_1`), so the editor derives its
measurement list from `type.emits`, never confusing a `device_id` for a
`measurement_id`.

**Power is read-mostly.** The mode shows (wired/battery); battery settings
(voltage divider, sleep-between-measurements) are honestly marked *"arrive with
the FireBeetle firmware — not editable yet"* rather than shown as empty fields.

**Calibration is a separate wizard, not a field** — because the contract makes
it a session, not a value. Reached from Config's "Calibrate" on the only
calibratable classes (`analog_ph`, `analog_ec`). The state machine is the
contract's: `awaiting_stream → streaming → stable → [point 1] → … → [point 2] →
save → pending_apply → active | invalid`. Three things make it honest:

- **The live raw value is the one real-time surface in the product** — big,
  central, and it *breathes* while drifting (the token motion "life" job), then
  settles green when stable. A reference point can be confirmed **only** while
  stable (`drift < 0.5%`), and point 2 must differ from point 1 (two points at
  one value can't define a line). The user types only the *known* solution value
  (buffer chips 4.01 / 7.01 offered, free entry allowed); raw ADC, mean, and
  stddev are captured by the hub, never typed.
- **Save is `pending_apply`, and the old calibration stays active until the node
  acks** — then atomic swap, old → history; on reject → the new one is `invalid`
  and *the node keeps its previous calibration, so nothing is broken*. Law 9,
  again: the wizard reports what actually happened, never a premature "done".
- **The review speaks grower language, not raw ADC** — "in your first solution
  (pH 4.01), the old calibration would have shown 6.11; the new one reads 4.01,
  on target." (Old-vs-new preview vs. save-direct was an A/B; **A/B still open**.)
  The `slope`/`offset` shown are computed for real (linear 2-point), verified by
  the property that `apply(raw)` returns each reference value exactly.

*Open, recorded not resolved:* a sensor has no display name — `ph_1` **is** the
`measurement_id` (shared with InfluxDB tags, MQTT topics, alert rules), so a
friendly label can't replace it, only sit beside it, and would have to appear
**everywhere** (Readings, Rules, Calibration, node rows) — an app-wide decision,
not a Config detail. Deferred deliberately.

#### Still true from before

- **The node-detail level exists for every node** — do not couple its existence
  to a Pro feature.
- **Single-node B tasks live here** (object-centred): **calibrate** (a physical
  act on one probe; batch calibration is meaningless), **sensor config**,
  **debug**, **power config**. Each reports its true outcome (Law 9): a push to
  a sleeping battery node shows `queued (wakes)`, never "✓ done".
  *Calibration is state here, action in Config — it's a standing property, not
  an event.*
- **Free vs. Pro is richness, not existence.** Pro adds derived AI readings on
  a page that already exists.
- **Alerts are self-resolving — no ack/snooze.** *Backend note:*
  `alert_events.resolution_source` supports `'user'`; Alpha doesn't surface it.

### 6.6 Camera model (final)

> **⚠️ Partially superseded by 6.5 (v0.18).** The claim *"the camera is a sensor
> like any other on Node Detail"* is overturned: a camera has no number, no
> range, no threshold, no strip — it shares **not one column** with a reading
> row. It gets its **own tab**, derived from config. The three *read-distances*
> below still stand; only its placement inside Node Detail changed.

The same camera feeds **three surfaces answering three different questions**
— not the same image in three places, but three *time-distances* to the
same camera (Law 1):

| Surface | Question | Form | Register |
|---------|----------|------|----------|
| **System** (Garden Detail) | "How does my NFT look?" | current frame | sight / context |
| **Node Detail** | "What does this camera measure & derive?" | frames-over-time (+ AI in Pro) | instrument / diagnosis |
| **`/journal`** | "Show me how it's growing." | timelapse | joy / contextless |

The current frame is a *glance-now* → belongs in context (system, node). The
timelapse is time-compressed history, the opposite of "now" → belongs on the
joy surface. This dissolves the redundancy worry: it is one camera at three
time-distances, each in its right place.

**Edge case — single-plant camera** (films one plant, not the system):
correctly *not* its own concept. Data-model-wise it is still a node in a
system, just aimed more precisely; the system frame then shows the one plant
instead of the channel. Special cases the model already carries need no new
structure. Parked as a non-problem.

### 6.7 First-Run & Empty States (`/`) — Mode C

An empty state is **not "the page but blank"** — it is a screen with its own
job. The populated Overview's job is reassurance. The empty Overview's job is
**make the first step so easy it gets taken.** One CTA, not three; a door,
not a lobby. Core principle: **absence of data is a starting state, not an
error state** — tone is invitation, never warning.

**The Steward when it guards nothing:** becomes a **greeter, not a watchman.**
- ❌ green "all good" — a lie; nothing exists (breaks Law 7 at the very first
  screen).
- ❌ red/amber "no nodes!" — alarms a perfectly normal state (breaks Law 3).
- ✅ "Welcome. Nothing here yet — let's set up your first node." Warm, one
  clear next step.

**"Empty" is a staircase, not one state:**
| Stage | State | Next step |
|-------|-------|-----------|
| **0** | Tryer, no hardware (C0) | → **Demo Mode** (6.8) |
| **1** | Nothing: no garden, no node (C1) | "Create your first garden" / "Add your first node" |
| **2** | Garden exists, no node | "Your garden is waiting. Add a node to bring it to life." |
| **3** | Node added, no data yet | **honest waiting** — "Node created, waiting for first heartbeat" (Law 7), resolving into a visible **"🎉 first reading received"** reward |

**Stage 3 is the most-botched and most important.** NodeGarden's provisioning
(USB flash, BLE fallback after 5 min) has a real gap between "node set up" and
"first data." A blank graph there reads as *broken*. Stage 3 must honestly
mirror the provisioning state — and then the first real value arriving is the
**"it's alive!" moment** that decides retention. It is the climax of
onboarding, currently an unused blank. This is the single biggest missed
opportunity in the flow. Render as three phases: **waiting** (honest, breathing
pulse — motion=life) → **reward** (held long enough to read: "first reading
received — your garden is live") → **settled** (the normal healthy garden card).
The Steward flips from greeter to the calm "all calm" state *the moment* data
arrives, in sync with the card.

**Greeter scope — whole-system, not per-garden (correctness rule).** The
Steward-as-greeter and the staircase apply only when the *whole system* is at
that stage (no other active gardens). A single dormant/empty garden created
*within an otherwise-populated system* (e.g. a 3-year user adds an empty garden
beside five running ones) does **not** trigger the greeter takeover — it renders
as just a dormant card in the normal Overview, and the Steward stays in its
normal health-rollup role over the active gardens. First-run tone is for the
first run, not for every empty garden.

### 6.8 Demo Mode — Mode C0 (the conversion funnel)

**First-run fork:** on very first launch, the user chooses **"Explore the
demo"** or **"Set up my garden."** Demo serves C0 (no hardware), Onboarding
serves C1.

**The central tension: a demo is by construction a lie, and the product's
core value is "honest system state."** Resolution — **immersive in behavior,
honest in label:**
- Data may *feel* real (live, breathing, believable simulated nodes).
- The screen wears a permanent, non-dismissable **DEMO** marker.
- This is not a compromise — software that won't even lie in its own demo
  sends exactly the trust signal the FOSS audience wants. The honesty *is*
  the pitch.

**Non-negotiables:**
- **No haunted house.** Demo data must be isolated and wiped **without
  residue** on transition to real. (This bug exists *today*: seeded demo
  gardens sit in the sidebar next to the real Test Garden.) Demo → Real leaves
  zero trace.
- **The exit ramp is the real design object.** "Let the user roam" must not
  mean "abandon them." An always-present, gentle **"Ready to set up your real
  garden?"** (a) wipes the demo and (b) drops them into Onboarding step 1. A
  demo without an exit is a playground no one leaves. The funnel is the point.
- **Manage the overpromise.** A glorious 90-day timelapse + buttery live data
  sets an expectation that real day-1 (one node, waiting for first heartbeat)
  then disappoints. Demo must frame honestly ("this is your garden after a few
  weeks") and mind the gap to reality.

**Two demos, two jobs** (same split as Mode A's two registers):
- **Guided tour** — *teaches* the mental model (Overview → Garden → System →
  Node → Timelapse). Linear, narrated. Also the place to teach the
  Garden-vs-System vocabulary painlessly.
- **Free-roam sandbox** — *convinces*. No rails, live-simulated, feel it
  breathe.

**Build split (roadmap):** the **simulator** (fake nodes publishing
measurements through the real MQTT→InfluxDB pipeline) is *cheap* and doubles
as a **development test-fixture** for the whole A-axis (freshness thresholds,
the flickering node, Stage-3 reward) — build it as an **Alpha dev tool**,
decoupled from the demo. The **tour framework** is the expensive part and pure
**Beta** polish (matters only when strangers arrive). Simulator ≠ tour;
different phases.

### 6.9 Onboarding flow — Mode C1 (+ B)

**Principle: flat entry, fast reward.** Never gate the first success behind
Settings (no "set an MQTT password" / "when should we prune data?" up front —
that's Mode B, sane defaults now, configure later). Current flow, with the
laws applied:

1. **Discover & select** a node offering itself for provisioning.
2. **Name it** — number → name.
3. **Assign to garden** (create if none — the teachable moment for
   Garden-vs-System) / **system** (optional).
   - Teach vocabulary **by doing, not explaining**: no definition modal. "Name
     your garden" + a one-line hint ("a garden is a place — your greenhouse,
     balcony, basement") teaches in context. *App-wide generalization:* teach
     technical terms via **contextual definitions** (hover/glossary on "EC",
     "pH", etc.), never a beginner-translation mode (OQ10). Teaches the real
     term; expert ignores it; no parallel vocabulary.
4. **Choose sensors** — the best instinct in the flow: lead with **"What do
   you want to measure?"** → show matching sensors, not "which driver?" This
   is the 90/10 rule and the intent→implementation inversion that separates
   consumer from maker tools. Driver/pin detail is progressive disclosure
   *beneath*, for Mode B (Law: A leads, B one layer deeper).
5. **Intervals**, then optional **battery / camera** config.
6. **Summary → push.**
7. **Land on the node's Garden page, waiting.** → **This IS Empty-State Stage
   3** (6.7): not a dead wait but the climax — honest "waiting for first
   heartbeat" resolving into the "it's alive!" reward.

### 6.10 Settings (`/settings`) — Mode B (atom = the hub, not the node)

> **P6.8 candidate.** The P5 reference incorporates O10a–d and OE1.
> [The Settings contract](SETTINGS_CONTRACT.md) records the runtime behaviour.
> Earlier Pass 2 acceptance remains historical.

**The exception to B's atom.** Every other B surface orbits the node; Settings
configures the **hub itself**. It configures the workshop, not the workers.

**It is a grouped form, not a table.** The former "stacked table values" was a
category error: a table is for *unknown-many like objects* (nodes, snapshots).
Settings are a **fixed, known, heterogeneous set** — "seeded on first boot,
users change values but cannot create or delete" (backend contract). You never
*add* a setting. Wrong primitive → looks like chaos. Fix: structured sections,
not rows.

**What is NOT a setting (triage first):** per-node config (pins/drivers/
intervals) → Node Detail; context-scoped Alert Rules → the shared Rule editor
invoked from Garden/System/Node (Settings also exposes the same editor for the
global scope); WiFi password → Flashing; user accounts → not Phase 1. Settings
owns notification delivery channels, not Episode history. A naive Settings
dump drags unrelated controls in and buries the page. They stay out.

**Category overview.** Open `/settings` first on every width. Advanced starts
collapsed. Keep the Settings dock entry current on descendants. Each category
opens one workspace and offers a way back to the overview. At 58rem and above
the list remains beside the workspace. Direct links and browser history address
the same screens. Unknown destinations offer a return to Settings.

1. **Appearance** at `/settings/appearance` shares Light, Dark and Match system
   with the Capsule. The preference lives in this browser.
2. **Gardens & Systems** at `/settings/gardens-systems` links to the existing
   garden and `/gardens/:gardenId/systems/:systemId` pages using confirmed
   parentage. Garden creation uses `/onboarding?path=garden`.
3. **Data & Storage** at `/settings/data-storage` groups logical camera media
   totals and the two retention controls.
4. **Notifications** at `/settings/notifications` owns the global delivery
   switch and channels. Child paths are `add`, `:id` and `:id/replace`.
   The bell and Notifications both open the shared global Rule editor.
   Delivery settings in the panel leads here.
5. **Timelapse** at `/settings/timelapse` controls frame rate and resolution
   for future renders.

*Advanced at `/settings/advanced` (collapsed on entry)*
- **A. Node connectivity** — `multiplier` and `offline_grace_seconds`, in
  product language, never as raw key names.
- **B. Calibration** — `calibration_timeout_seconds`.
- **C. Network & Security** — MQTT broker credential **status only**.

Full detail: **docs/frontend/SETTINGS_CONTRACT.md** (the living authority for
the Settings surface; Pass 2 implements it).

**Alpha decisions recorded (Pass 1) — these correct earlier drafts of this
section:**

- **Raw/downsampled sensor retention is OMITTED from the Alpha user surface.**
  `retention_days_raw` and `retention_days_downsampled` are seeded but no
  runtime consumer reads them — InfluxDB retention policies are fixed at setup.
  They are not rendered and `PATCH` refuses them. The old draft placed them in
  Data & Storage as *the* dangerous setting; that was the one setting there
  which deletes nothing.
- **NTP controls are OMITTED.** `ntp_sync_interval_wired/battery` do not reach
  node behavior — the firmware's SNTP daemon owns its own cadence — so there is
  no honest control to expose. Group 5's "node-behavior tuning" loses them and
  keeps only the two liveness parameters and the calibration timeout.
- **Broker is status only.** No Rotate action ships in Alpha. `node_shared`
  rotation has a fleet-wide delayed consequence and no guided recovery journey,
  and the running broker does not honour the change until it restarts. The
  backend capability and its tests remain.
- **Maintenance is OMITTED.** Group 6 was a candidate resting on
  `POST /api/diagnostics/sqlite-check`, which **does not exist**. No
  sqlite-check, backup, restore, log-download or disk-pressure UI in Alpha.
- **A hub-wide Camera media summary is the storage overview**
  (`GET /api/settings/media-storage`): snapshot and timelapse counts and byte
  sums only. The earlier "disk overview" is not shippable — nothing measures
  free space, so no capacity, percentage or days-to-full is shown. Consistent
  with the Camera tab's deliberate absence of a "full in X days" projection
  (v0.20): the endpoint doesn't know free space, so the page doesn't claim to.
- **No Alpha Danger Zone.** With rotation unshipped, no *discrete destructive
  infrastructure action* is exposed — and an empty Danger Zone is worse than
  none. Retention shortening stays where it belongs: a destructive
  **side-effect** confirmed at commit time inside Data & Storage.
- **Node connectivity** explains the longest applicable reporting window.
  Contact becomes stale after one window and offline at three. Settings
  §19 covers power policies, Safe Mode, grace and unknown cadence.

**Two orthogonal axes — never conflate them:**
- **Complexity** (obscure ↔ plain) → governs *visibility* (Standard/Advanced).
- **Danger** (harmless ↔ irreversible) → governs *weight/confirmation*.
Proof they're independent: shortening retention is *simple but dangerous*
(everyone gets "30 vs 90 days," but it deletes data); `ntp_sync_interval` is
*complex but harmless*; broker rotation is *complex AND dangerous*. One axis
would either hide dangerous-but-simple settings or false-alarm
harmless-but-complex ones. Two axes, two mechanisms.

**Danger has two shapes (Law 3 on Settings):**
- **Destructive action** (broker `node_shared` rotation — breaks every node,
  all must be re-flashed) → a discrete button, GitHub-style **Danger Zone**:
  the user recognizes a weapon by its housing.
- **Destructive side-effect of a value change** (shortening
  `snapshot_retention_days` / `timelapse_retention_days` → stored media becomes
  eligible for irreversible deletion at the next daily cleanup pass) → lives in
  its normal group (you can also *lengthen* it harmlessly), but the *shortening*
  fires a confirmation dialog at commit time. Not wall-off;
  confirm-at-the-dangerous-moment. *(Pass 1 correction: the original example
  named `retention_days_raw`, which deletes nothing. The real destructive pair
  is the media retention settings, and the deletion is not immediate — it
  happens at the next pruner pass, so the copy must not claim otherwise.)*

**Secrets are write-only — honest state (Law 7/9) at the settings edge.** A
Telegram token can be set and *tested* but never read back. The field must
say "configured ✓" + Test + Replace, not show an empty box (reads as "not
configured"). The field tells the truth about what it *cannot* show. *(Pass 1:
Replace is now backed by a real API — replacing credentials preserves the
channel's identity instead of requiring delete-and-recreate. And "configured ✓"
now means the stored credential is actually usable: a legacy row holding empty
strings reports **not** configured, because a channel that cannot deliver has
to say so.)*

**Timelapse settings.** P4.5b-OE1 supersedes the Pass 2 gateway.
P6.7 removes the Journal link. Render controls remain directly accessible
at `/settings/timelapse`. The former `/settings#timelapse` link resolves there.
See [Settings §23](SETTINGS_CONTRACT.md#23-journal-gateway).

**Sane defaults → Settings is optional, never a gate.** You *can* go, you
never *must* (consistent with onboarding: first success is never gated behind
Settings).

### 6.11 Others
`/alerts` is **REMOVED**. Current attention, history, Rule management, and
notification management are all available at their canonical homes — Overview,
Garden Detail, Node Detail, Journal, the shared Rule editor, and Settings — so
the transitional route was deleted rather than renamed. The satisfied removal
gate is recorded in [Alert Lifecycle Contract](ALERT_LIFECYCLE_CONTRACT.md)
§17. `/firmware` is specified in 6.3b and `/settings` in 6.10. **Page
inventory is complete.**

---

## 7. Seams (where modes share a screen)

Separation (Law 4) leaves seams where A and B *must* share a screen. Rule
at every seam: **A leads the surface; B is always exactly one layer deeper**
(`DESIGN_PRINCIPLES`: "garden first, hardware second" + "standard path
first, power path available").

- **Garden Detail (`/gardens/:id`)** — the door the Garden Card opens.
  **A-dominant seam** (Law 8): system-level verdicts + evidence the card
  withheld; B is triage-to-source (jump to the culprit node), not
  fix-in-place. Full spec in 6.4.
- **Node Detail (`/nodes/:id`)** — the real seam. Sub-tabs: default tab = A
  (current value large + history); firmware/config/pins = B, one level
  deeper. The A-tab must be the unambiguous default. Camera-as-instrument
  lives here. Full spec in 6.5.
- **Journal page** — viewing and authoring (A). Timelapse render settings
  remain in Settings (B).

---

## 8. Parking Lot — deliberately deferred

Nothing here is forgotten. Each item is parked *with a reason*. This is the
antidote to bloat: the fear "did we miss a feature?" is answered by this
list, not by adding a screen.

| Idea | Why parked |
|------|-----------|
| **Widget / configurable-dashboard system** | The most expensive avoidance move. Pushes the decision onto the user, triples build/maintenance cost. Maybe Phase 4 with real power users; never as a substitute for deciding what belongs. |
| **"Latest Alerts" card on Overview** | *Rejected.* Duplicates status the Steward + Garden Cards already show; re-creates the four-attention mess. And an alert is an annotation, not an object (Law 10) — no alert list exists at all. |
| **Cross-node / garden-scoped alert history (aggregated)** | Real, distinct job ("which sensor is the nuisance? does humidity spike at 3am in both tents?") but value scales with fleet size — painful only past ~a handful of nodes. Per-node logs (6.5) are the raw material; aggregation is a later query, nothing lost. Pro/later, garden-scoped. |
| **Multi-node measurement overlay ("compare with", one time axis)** | Analysis, not evidence. Garden claims are backed by a member list (6.4), not an overlay. Pro/later; when built, garden-scoped (reached from the garden claim), not a Node Detail add-on (would break the "one node, one instrument" atom). |
| **"Latest Snapshots" frame on Overview** | Moved to its own `/journal` destination. Not clutter (it adds an emotional/temporal axis, not duplicated status), but earns a stage rather than a cramped Overview corner. |
| **Remote / mobile off-network access** | Pro tier, Phase 5. |
| **Fleet management across many gardens (scale)** | Pro tier. |
| **Data export (scientist/student use)** | Feature surface, not an IA change. Later. |
| **Timelapse export (YouTuber edge)** | Feature surface. Later. |
| **Camera/timelapse: own surface vs. embedded** | *Resolved (6.6):* both — three time-distances. Current frame embedded (system + node), timelapse on `/journal`. Not either/or; two jobs. |
| **Journal timeline view** | *Not an Alpha requirement (v0.26).* Calendar + Day Panel is the frozen Alpha temporal presentation. A second view returns only with a product decision naming the temporal question it answers better — not because the word "timeline" exists. |
| **Journal reminders** | Parked with the mechanism designed but unbuilt (6.2). Alpha's future is the *recorded* Expectation, not a firing one; a reminder inherits Law 9 (delivery, failure faces, hub scheduling) and earns its own pass. |
| **Journal catalog-reference overlay** | Free, after auto+manual land. "Tomato — balcony" → typical growth/harvest durations from a database as an overlay (genus knowledge, makes deviation visible). Stage 2 of the future axis. |
| **Journal AI growth prediction** | Pro moonshot. Estimate harvest/growth from *your* timelapse/data. Stage 3 of the future axis; the real differentiator. |
| **Recurring reminders** | Parked — Alpha reminders fire once. Recurrence ("every Monday check EC") would be a cron scheduler in a garden app; own can of worms. |
| **Wall-display / ambient mode** | A TV on the shed wall at 3–5 m read-distance — a *fourth read-distance* (phone 0.3 m → laptop 0.5 m → … → wall 4 m), not a wide monitor. Read-only, no interaction model, its own much-larger type scale, *curated* (not reflowed) content — garden traffic-lights + a key metric or two, huge. A `/wall` kiosk route on the hub Pi's HDMI out (near-free once the data layer exists). The purest form of "see from afar if it's on fire." Post-Alpha; strong Phase-3 marketing photo. |
| **Mini SPI/I²C displays** (0.96" OLED, 2.4" ST7789) | **Not a browser target** — driven directly by firmware/LVGL, share zero frontend code. A separate "physical mini-display output" feature, deliberately *outside* the web frontend. Dividing line for all display questions: *"does it run in a browser?"*, not screen size. |
| **Accessibility strand** (keyboard nav, screen-reader semantics, WCAG-AA contrast) | Cross-cutting value commitment (FOSS = everyone can use it). Touch targets + reduced-motion already in `tokens.css`; the three pillars are an explicit work strand, surfaced in the Phase-3 README, never as an in-app banner. (Detail in DESIGN_TOKENS.md.) |
| **Actuation / control (flow rate, dosing, pump switching)** | System level (would live on Garden Detail). Phase 5+. This is a *write* path to physical hardware — safety-critical, over MQTT command topics, with lost/duplicate/offline-command failure handling. A separate architecture layer with its own failure model, **not** "a few more buttons." Respect the gap between showing a value and opening a valve. |
| **Demo tour framework (guided/narrated)** | Beta. Closed alpha is friends & family — explained in person. Matters when strangers install. |
| **Demo simulator (fake nodes → real pipeline)** | *Pulled out of the demo bundle — build in Alpha as a dev test-fixture* for the A-axis (freshness, flickering node, Stage-3 reward). Doubles as the demo's data engine later. Cheap; high dev ROI. |
| **Batch assign / batch config-push** | Real but not yet: handled via multi-select in the Fleet Console (batch capability without a page per task), not a dedicated surface. Layout detail, deferred. |
| **Per-step onboarding URLs** | `FRONTEND_ARCHITECTURE` scope call; future enhancement. |
| **Garden illustration (signature feature)** | Deferred per `FRONTEND_ARCHITECTURE`; long-term vision, not required for functional alpha. |

---

## 9. Open Questions

Undecided cuts, recorded so they are not silently defaulted:

1. **Freshness threshold — resolved: 2× interval + grace, binary for Alpha.**
   A node is offline when `now > last_seen + 2×expected_interval +
   offline_grace_seconds`. Rationale: one missed ping is noise (dropped MQTT
   packet, WiFi jitter); two missed pings are signal — 1× would false-alarm on
   every packet loss (the flickering node). `offline_grace_seconds` (Advanced
   setting) is the jitter buffer. **Binary online/offline for Alpha;** a graded
   fresh→stale→offline model is a later refinement (parked).
2. **Per-garden freshness timestamp — resolved: newest node.** "Updated X min
   ago" uses the most-recent node (human, friendly). Honesty is carried
   *separately* by the freshness threshold flipping the garden verdict (OQ1),
   not by the timestamp — a dead node surfaces via the verdict, not by aging
   the "updated at."
3. **`/journal` naming — resolved.** `/snapshots` → `/journal` (the product's
   time axis; timelapse is an element within). Old "snapshots undersells it"
   concern dissolved by promoting the whole surface.
4. **Journal/sidebar indicator — resolved: two natures, distinguished.**
   *Timelapse-ready* (joy — reward, pulls you to enjoy) and *reminder-due*
   (action — demands something) are different registers and get **distinct
   glyphs** (video-type vs. bell-type), not one collapsed indicator. Both
   neutral color (non-traffic-light). Backend fact: timelapse rendering is a
   *user-triggered* job (`POST .../camera/timelapse`, background render), and
   the WebSocket event is `timelapse_render_finished` — deliberately not
   `_completed` because it **carries success *and* failure**. So the indicator
   needs an honest failure face ("render failed"), not only "video ready"
   (Law 9). Exact glyphs come from the design system's icon set (not emoji) —
   layout-time detail.
5. **Steward vs. Garden Card green presence — resolved at the anchor (by
   looking).** Green-presence **variant A**: the healthy card keeps *full
   presence* (not receded to muted/line — receding too far reads as
   *inactive*, a lie; a calm garden ≠ a dead one). Healthy carries a **soft,
   low-saturation green status pill** — decided against "no marker" (felt
   empty/dead) and against a desaturated check (got lost on large cards,
   near-invisible in dark mode → a marker you can't see is worse than none,
   honest-system-state). The Steward's presence scales with urgency (calm =
   gentle line, critical = takes the stage). Healthy and problem pills share
   size; hierarchy is carried by color semantics. *A11y follow-up:* verify
   dark-mode status-pill contrast in the accessibility pass.
6. **Demo → reality expectation gap — resolved.** Framed *early* in the
   guided tour ("this is a garden after ~12 weeks with X nodes") so the
   glorious timelapse reads as an *outlook*, not a promise — the expectation
   must be set *before* the wow, not after (you can't un-ring the bell). The
   sandbox carries the permanent DEMO label as backup.
7. **`/alerts` — superseded by v0.25: removed.** The earlier product decision
   that Alert is not a primary Attention page still holds, and the transitional
   route is now gone. Current evidence lives spatially on Overview/Garden/Node
   and Alert history projects onto Journal's time axis. The
   responsibility-migration acceptance in `ALERT_LIFECYCLE_CONTRACT.md` §17 was
   proven before deletion.
8. **Stuck-node UX — resolved.** An honest, human sentence that names the one
   remaining action — not a robot message, and not a dead retry button. E.g.
   "Likely a write error during the update. This node probably needs a manual
   USB re-flash." Honest *and* actionable (Law 9): the sentence replaces the
   retry, it doesn't sit beside it.
9. **`/settings` spec** — *resolved (6.10), and re-grounded against backend
   truth in Settings Pass 1.* Grouped form, two axes, danger shapes,
   Standard/Advanced, secrets write-only, gateway link — plus the Alpha scope
   decisions recorded in 6.10: sensor-history retention and NTP omitted (no
   runtime consumer), broker status-only, Maintenance omitted (the diagnostics
   endpoint does not exist), a logical Camera media summary instead of a disk
   overview, and no Alpha Danger Zone. The living authority for the surface is
   `SETTINGS_CONTRACT.md`; the remaining work is Pass-2 implementation, not
   product scope.
10. **Beginner terminology — resolved.** **Contextual definitions**
    (tooltip/glossary — "EC → electrical conductivity, a proxy for nutrient
    concentration") teach the real term without a parallel vocabulary and
    without lying to experts. This is "vocabulary by doing" (6.9) generalized
    app-wide. **Rejected:** a terminology-*translation mode* — doubles copy
    maintenance forever, fights the core audience (who know EC), lossy (EC ≠
    "nutrient content"). Standard/Advanced for *settings visibility* (6.10) is
    a separate, accepted thing; only the term-translation mode is rejected.
11. **Backup/restore** — implied by failure docs ("that's what backups are
    for") but no endpoint exists yet. Maintenance concern; needs backend
    before it can be a Settings surface.

---

## 10. Change Log

| Version | Date | Change |
|---------|------|--------|
| v0.1 | 2026-07-11 | Initial IA established: three user modes, seven core laws, two-sided attention model, page inventory derived from modes. Overview spec (Steward + Garden Cards). `/nodes` fixed as B Fleet Console. `/snapshots` added as A-joy destination. Parking lot seeded. |
| v0.2 | 2026-07-11 | Added Law 8 (seams are weighted, not symmetric). Full Garden Detail spec (6.4): System = physical growing method; worst-of decompression; grower's-eyes-meet-sensors; triage-to-source; seeder-name data correction. Full Node Detail spec (6.5): always exists per node; camera-as-instrument; Free-vs-Pro is richness not existence. Camera model (6.6): three time-distances (system=sight, node=instrument, `/snapshots`=joy); single-plant camera parked as non-problem. Parking lot: added actuation/control (write-path, Phase 5+); resolved camera-embedding question. |
| v0.3 | 2026-07-11 | A-axis closed. Mode C split into C0 (Tryer, no hardware) / C1 (Committed installer). First-Run & Empty States (6.7): staircase 0→3, Steward-as-greeter, Stage-3 "it's alive!" reward. Demo Mode (6.8): immersive-but-honestly-labeled, no-haunted-house wipe, exit-ramp funnel, overpromise warning, tour-vs-sandbox split, simulator pulled to Alpha dev tool. Onboarding flow (6.9): intent-not-driver, reward-first, vocabulary-by-doing, endpoint = Stage-3 reward. Garden Detail (6.4): garden-wide nodes tier, equal rollup weight (scope follows user intent), alarm-travels-up. Open questions: demo expectation gap, `/alerts` spec (required before Phase 3). |
| v0.4 | 2026-07-11 | B-axis defined. Mode B spine: workshop in service of the garden, "in control," two inversions (hiding-state is the B sin; B acts on hardware → needs the return path). Law 9 (every action reports its true outcome) + not-UI-healable corollary. B structural rule: atom = Node; object-centered (Node Detail = the file) vs. task-centered (batch action with own risk = own surface); filter-a-state → Fleet Console, batch-action → own page; only Firmware qualifies; fire-as-fleet-heal-as-individual. Fleet Console (6.3) resharpened as triage surface (state, not action) + receives failed batches + multi-select parked. Firmware (6.3b) specced: honest transition states, two-surface lifecycle, stuck≠retry. Node Detail (6.5): single-node B-task inventory (calibrate/config/debug/power). Open questions: stuck-node UX, `/settings` spec. |
| v0.5 | 2026-07-11 | Settings specced (6.10): atom = the hub (exception to B); grouped form not table (seeded/fixed = wrong primitive); 6 concern-groups; **two orthogonal axes** (complexity→visibility, danger→confirmation); two danger shapes (Danger Zone action vs. confirm-at-commit side-effect); Standard/Advanced visibility (collapse not hide); secrets write-only ("configured ✓"); gateway-link pattern (control home, signpost travels — from `/snapshots`); sane-defaults = optional never a gate. Grounded in real backend contract (retention/timelapse/NTP/grace/calib settings, notification channels, broker credentials). Open questions: beginner terminology (recommend contextual definitions, reject translation-mode — pending ratification), backup/restore (backend gap). Page inventory now complete except `/alerts`. |
| v0.6 | 2026-07-11 | Terminology resolved: contextual definitions (tooltip/glossary), not a translation mode — "vocabulary by doing" generalized app-wide (OQ10, 6.9). |
| v0.7 | 2026-07-11 | **`/alerts` deleted — page inventory complete.** Law 10 (attention is derived, not authored): an alert is an annotation on a measurement, not an object; garden-wide claims are derived from per-sensor thresholds, not authored rules. Attention model (Ch. 4) reduced to two homes, no list page. Plant-attention *history* moved to Node Detail (6.5): graph threshold bands + per-node log + threshold definition per sensor + self-resolving (no ack/snooze). Garden-wide correlation claims (6.4): derived verdict + member-list evidence (not a graph), multi-node overlay parked. Sidebar now cleanly A (Overview + Snapshots) / B (Nodes + Firmware + Settings). Parked: cross-node alert history (Pro, garden-scoped), multi-node overlay (Pro, garden-scoped, not a Node Detail add-on). |
| v0.8 | 2026-07-11 | **`/snapshots` → `/journal` — promoted to the product's time axis.** Journal = temporal axis orthogonal to Law 1's spatial one; counterpart to Overview (now ↔ past/future); **global, not garden-scoped** (time belongs to the grower, not the garden); timelapse becomes an element within. Origins: automatic (derived) + manual (authored) **both Alpha-core** (retention argument — a split journal is worse than none). Reminders: hub-side scheduled over existing Telegram delivery, two-channel (push + presence), neutral indicator, fire-once in Alpha (recurring parked), the one A-world content with a lifecycle. Views: Calendar (Alpha, authoring/default) + Timeline (post-Alpha, story). Filter = Alpha-core (density is the Journal's defining problem), shared across views. Future in 3 stages: user-set (Alpha) → catalog overlay (Free later) → AI prediction (Pro). Resolved OQ1 (freshness = 2×interval+grace, binary), OQ2 (newest timestamp), OQ3 (naming). Law 10 preserved (Journal is a view, not an object store). |
| v0.9 | 2026-07-11 | Resolved OQ4 (Journal indicator: two distinct glyphs for timelapse-ready/joy vs. reminder-due/action; render event carries success+failure → honest failure face, Law 9; glyphs from design system not emoji), OQ6 (demo framed early in tour, before the wow), OQ8 (stuck-node: honest human sentence naming the one action, replaces retry). Grounded in real backend: timelapse rendering is user-triggered (`timelapse_render_finished` carries success+failure); alert backend supports user-resolve but Alpha surfaces auto-only. Remaining open: OQ5 (green presence — layout-time), OQ7 done, OQ11 (backup — backend gap). |
| v0.10 | 2026-07-13 | **Layout phase started — token foundation frozen** (see `tokens.css` + `DESIGN_TOKENS.md`). Audit found DESIGN_PRINCIPLES v0.1 complete on color/type, silent on the entire *spatial* layer. Froze spacing (base-4/8), radii (12px card + nested rule), elevation (borders-for-structure/shadows-for-transience), motion (continuity+life only, reduced-motion), layout (two contexts, 960px sidebar boundary, reflow/adapt/limit, prose vs. dashboard max-width, 44px touch targets). Method: anchor-first (Overview next) after a spacing-first foundation pass. Parked here: wall-display ambient mode (4th read-distance, `/wall` route), mini SPI/OLED displays (non-browser firmware path), accessibility strand (keyboard/screen-reader/contrast). |
| v0.11 | 2026-07-13 | **Overview anchor built** (`Overview.jsx`) — real components on the locked tokens. Resolved OQ5 (green-presence A + soft healthy pill; Steward presence scales with urgency). Component set now extract-ready: AppShell (Sidebar+Topbar), Steward (signature, 3 states), GardenCard (the door), StatusPill, Freshness. Health decoration removed then re-added as a *soft* pill after looking (health isn't decorated, but a marker you can't see is worse than none). Next passes: empty-state staircase, stale/offline honesty, mobile/greenhouse-phone. |
| v0.12 | 2026-07-13 | **Empty-state staircase built & frozen** (`OverviewEmptyStates.jsx`). Four stages: 0 first-run fork (no shell, centered, demo emphasized as C0 hook, live-preview pulse for "it's alive"), 1 nothing (greeter + one CTA), 2 dormant garden (dashed card, keep Add Node), 3 waking (waiting → reward held ~3.8s → settled normal card; Steward flips greeter→calm in sync with first reading). Added correctness rule (6.7): greeter/staircase is whole-system-scoped, never triggered by a single empty garden beside active ones. Reuses AppShell + Steward-as-greeter. Onboarding flow *between* stages and real event wiring are later passes. |
| v0.13 | 2026-07-13 | **Overview stale/offline frozen** (`OverviewStale.jsx`). Honest-system-state at pixels: silent garden = grey/unknown (No-contact pill + struck-WiFi, freshness→reason, precise last-seen, grey wash), never green. Steward gains a 4th state ("gone quiet — can't confirm it's okay"). Rollup ranking confirmed: ok<warning<stale<danger. Overview now done except cross-cutting (loading/error/responsive → L5). |
| v0.14 | 2026-07-13 | **Stale model corrected → two axes** (`OverviewCompleteness.jsx`, supersedes v0.13). Silence starts at node, surfaces at *system*; full-garden-dark is the rare edge, not the model. Axis 1 health (reporting parts, ok<warning<danger); axis 2 completeness (hidden when all report). Partial garden: health pill from reporting + grey "system not reporting" row + freshness still whispers. Steward: health leads; full-dark headline-worthy; partial silence = quiet grey sub-line, doesn't hijack, surfaces in counts. Naming fix: garden=place, system=method (Greenhouse / NFT), never fused. |
| v0.15 | 2026-07-13 | **Garden Detail first pass** (`GardenDetail.jsx`). The A→B seam: system verdicts (decompression of the card's rollup), triage-to-source link + "N nodes" inline expand (no separate system route), garden-wide nodes tier below. Camera = small subordinate thumb (Law 2), not a banner — the big-banner layout broke with camera/camera-less mismatch; small content-driven camera means nothing reserved to "fill" (killed the sparkline temptation). Responsive 1→2 col system grid (small thumbs → uniform-ish height, so grid works now); method inline with name. Stale system = grey "No contact". Same calm as Overview + the drill-in functionality. Remaining: correlation claim, hard states (L5). |
| v0.16 | 2026-07-15 | **L1 component extraction executed** (external agent, against `L1_EXTRACTION_BRIEF.md` A1–A16). Components deduplicated into the real Vite repo; tokens added **additively** to the existing `index.css` (repo palette wins for now — reconciliation is its own pass); typed view models + fixtures, no derivation logic yet; new pages under `/preview/*` so working screens stay untouched. **`System.method` dropped** (resolved): the user names their own system, so the name already carries the meaning; a schema field for that is ballast — beginner vocabulary stays with contextual definitions (OQ10). Key architecture finding surfaced: `api_endpoints.md` freezes *"staleness not server-side"* and `/api/data/sensors/latest` returns no verdict — so `health`/`reason`/`silent`/`dark`/`updated` are **all frontend-derived or formatted**. That derivation layer doesn't exist yet and is its own task; rule set for it: **verdicts derive from `alert_events`, never from re-implementing threshold logic** (else UI and Telegram drift). Also found: the artifacts break their own token rules (off-grid 5/6/7/9px, off-role type sizes, un-tokenised ambient `1.8s`) — recorded, not fixed. Pending: maintainer visual sign-off (build/lint/200 ≠ looks right). |
| v0.17 | 2026-07-15 | **Journal: manual entries are not all free text.** Surfaced sideways, from a Garden Detail layout question ("what sits beside the system name once `method` is gone?"). The best candidate — a crop summary, "Lettuce, week 3" — is *derivable*, but only from a **typed planting event** (`crop` + `date` + system scope); free-text prose can't be derived from. Consequences recorded in 6.2: planting needs a **harvest counterpart** (else the card reads "week 47" for lettuce eaten in week 5 — the same lifecycle trap as reminders), and it pairs naturally with the user-set future (turning "week 3" into "week 3 of ~13"). Free-text notes stay prose; typing applies only to events other surfaces derive from. **The Garden Detail question itself stays unresolved and the title line ships bare** — the two viable sources (crop for growing systems, free text for infrastructure) are *complementary*, one slot with two sources meaning "what is this, in a grower's terms", and both depend on things that don't exist yet (typed entries; an editing surface). Coverage was rejected by Law 5: the expand already shows it, more precisely. |
| v0.18 | 2026-07-16 | **Node Detail built and frozen** (`NodeDetailV6.jsx`) — the whole page, not just a tab. **New Law 11 — show the deviation, not the norm** (arrived at independently four times: hidden completeness, config-only-when-drifted, green carries no reason, per-reading freshness only when stale; corollary: measure deviation against the thing's *own* norm, never its neighbours'). **Header = the preconditions** (Law 7 one level down): freshness · power · signal · config-drift-when-drifted — the test is "does its failure invalidate everything below?"; pill = worst of *both* axes (readings AND device). **Solar is not a power mode** — the node measures `usb_present` (a voltage, not a flag); solar/power bank/USB brick are physically identical to it, so the source isn't modelled → *no fourth firmware power mode needed*. **Tabs derive from config, not data** (Readings if sensors · Camera if camera · Config · Device; default = first that exists; camera-configured-but-no-frames reuses the Stage-3 pattern). **Camera gets its own tab** — overturns 6.6: it shares no column with a reading row. **Firmware merged into Device** — `node_events` already carries a firmware category; the split existed only in the tab proposal, not in the data. **Readings = rows, not a grid** (Garden Detail's garden-wide table one level down; width filled, not stretched; rows use dots, cards use pills; critical rises and arrives open = Law 3 on order+disclosure). **The view toggle dissolved** — it was an artefact of the structure (the card had to be the whole story, so one element had to win); splitting row from expansion left nothing to choose. Its honest home is *inside* the expansion (graph ⇄ heatmap). **Q-matrix: every question has exactly one home** (Q1 value, Q2 strip, Q3 chart, Q4 chart+history, Q5 min/max, Q6 heatmap, Q7 "Watched by") — additions must bring a new question. **The scale is derived (no `domain` field exists) and range-independent** — range-dependent made the marker move while the value stood still; also fixes the chart lie of rescaling 24h to its own span. **Rules stack → nested zones for free**; severity 4→3 (`info` = blue reference *line*, never colours the verdict; `error`+`critical` both red; UI authors three, renders four). **"Watched by" = the cascade's first home** and closes a Law 6 breach — the bands were signals without reasons. **Curve colours itself by zone** (hard stops), not by current state. **Toolbar = the query** (24h/7d/30d are guesses, "All" is a statement, free window is the escape hatch) → export lives there, materialising that query. **Two-axis model applies at node level** (v0.14 one level down): a stale sensor is incomplete, not unhealthy → grey, own axis, grey header chip, pill stays honest. Open: sort-by-urgency conflicts with the Overview (which doesn't); export format/scope; "Device" naming. |
| v0.19 | 2026-07-16 | **Node header identity actions frozen.** Names the header's *second* job: it identifies the object, so it is where you act on the object **as an entity** — a different category from the preconditions, which is why it feels right although the precondition test says no. Three-way split: **header = identity** (rename · move · find · remove) · **Config = properties** · **Device = maintenance**. The API had already encoded it: `PATCH /api/nodes/{id}` edits exactly `name`/`garden_id`/`system_id`. It also supplied an action we'd never have invented — `commands/find` (blink the LED) = identity in the physical world; Law 9 makes it "sending → blinking", and on a sleeping node only "queued — which won't help you find it right now". **"Remove from Hub", never "Delete Node"** (prescribed by `api_endpoints.md`): measurements stay in InfluxDB, `node_id` comes from the chip MAC so re-provisioned data merges seamlessly, the device is untouched and gets rediscovered. "Delete" would be false in both halves. **Closes the parked "no editing surface" gap**, generically: an object's page header carries that object's actions. But the action set *and the honest label* are object-specific — **the label follows the ontology**: a node is a thing in the world (the hub can only forget it), a garden is pure hub metadata (deleting it is a real delete → "Delete garden"). Deliberately **not** retrofitted to Garden Detail yet: the cascade semantics of deleting a garden are an unanswered API question, and copying the node's label would be consistency-as-reflex instead of honesty-as-rule. |
| v0.20 | 2026-07-16 | **Camera tab built and frozen.** *The one surface where the software stops judging* — every other surface derives a verdict; a picture judges nothing → no chrome, no annotation, the frame **is** the content. **One home, two views:** timelapses are node-scoped in the API, so the Camera tab is the **library** and the Journal is the **narrative** (Law 10: a view, not a store) — same shape as Overview → Garden Detail: the place owns, the view shows. No Media tab. **The frame is one slot, always**: live when wired+online, else the last snapshot with its age — a battery camera can never stream (`409`), and physics needs no apology. **Scrubber = click to look, drag to select** — the range is picked *in the material*; it's the instrument counterpart of the timelapse (same data, two verbs). **Pruned frames show an honest gap** — the backend keeps `fetch_status='pruned'` "for timeline continuity", i.e. Law 7 on the time axis, inherited not invented. Full screen + arrow keys; a timelapse **plays its own snapshots** (the honest rendering). **The library must look playable** — a finished render ending in a line of text strands the free-hook. Law 9 ×3, incl. **failed offers a retry where the stuck node forbade one** — same law, opposite result, because the physics differ. Storage links to Settings (gateway, as a link not prose); the "full in X days" projection is **deliberately absent** — the endpoint doesn't know free space. **Also recorded: the auto-growing timelapse** (a Journal decision) — anchored to the typed planting event (v0.17), *appended never re-rendered* because retention would eat the germination, and **ended by the harvest** (third instance of the lifecycle trap; confirms planting+harvest is a pair). Implies three things the backend lacks: anchor, lifecycle, append. |
| v0.21 | 2026-07-18 | **Rule authoring + garden identity actions built** (`SystemActionsRules.jsx`, Packages A+B). Extends **Law 10** with the one authored exception it must name: an *alert* is derived, but the **rule** is authored (`alert_rules`, four scopes, stacking not overriding) — and the design that falls out is **one editor, four call-sites** (scope pre-filled, nothing else different) + **one context-scoped list showing every rule that reaches this thing** (inherited included, from the backend's own global→garden→system→node sort). The scope-filtered-list alternative was tried and failed a real case: a system card reads "EC above target" from a *node*-scoped rule, so a system-only list under it is empty — stranding the rule that wrote the card's words (Law 6). Because reach is an **exact `measurement_id` match**, "system scope" is a string filter not a guarantee → the editor **proves its reach before save** ("watches 2 of 3 nodes"), the author-side of Law 6. Extends **Law 6** with the structural invariant `health ≠ ok ⟹ reason ≠ null` (held across 36 node×scenario combinations): the amber-card-with-no-text bug nearly returned when `reason` was a JOIN (`rule_name`) and `health` an event — deleting a firing rule nulls the JOIN while the event stays open; the floor is `alert_events.title` (`NOT NULL`, frozen at trigger), so reason degrades from grower wording to machine condition, never to silence, and the orphaned rule is marked not hidden (Law 9). **6.4 gains identity actions** (generalises v0.19): object-with-a-page → header; object-without → `⋯` on the parent's card (so the Overview Garden Card gets no menu — the garden acts from its own header). Action sets contract-shaped: garden has `description` (PATCH takes name+description) and no `find` (no LED); system has neither (PATCH takes name only — the "unblocked description" note was mis-filed, it's the garden's field). **Delete garden is a precondition, not a confirmation**: `DELETE` 409s while nodes are assigned (`ON DELETE RESTRICT`, garden_id `NOT NULL`), so the dialog's common branch is "move these N nodes to [other garden]" — the only exit from a garden is into another; only an empty garden gets a real confirm. This answers v0.19's blocked "homeless or cascade?" → **neither, refused**. Recorded not resolved: `alert_rules.scope_id` is FK-less polymorphic TEXT → deleting a system **orphans its rules**; UI shows the truth (counted in delete dialog, listed under "Deleted system" + orphaned tag) but the fix is backend — clean up on delete, or add a `scope_exists` flag so the frontend stops *inferring* orphanhood from an unresolvable id (the "meaning from absence" the architecture forbids). Menu-label vs. ontology tension noted (System `⋯ → Alert rules…` opens something hub-global — findable but slightly mislabelled). Visual reconciliation still deferred (own commit): new surfaces on-grid, inherited card CSS keeps its off-grid values so regressions stay attributable. |
| v0.22 | 2026-07-18 | **Config tab + Calibration wizard built** (`ConfigTab.jsx`, `CalibrationWizard.jsx`), plus the deferred **token reconciliation** applied. New **6.5 subsection "The Config tab"**: config is a two-state system (`desired_config` vs `applied_version`, `sync_status` five-way), a sync header as spine, saves showing the true path never a bare "✓" (Law 9). Sensor config is **read-only by default, "Edit" arms it** — the one surface that writes real hardware (wrong pin/type → node measures nothing, offline node not-UI-healable), 99% of visits are reading; risk note kept calm/informational because the real warning is local: each device checked against `discovered_hardware`, mismatch flagged at the row before push. Thresholds = **the Package-A rule editor embedded with scope=node** — the fourth call-site proving "one editor, four call-sites" (Law 10); shows own rules (editable) + inherited (read-only, linked); derives measurements from `type.emits` (device→measurement is 1:n, never confuse `device_id` with `measurement_id`). Power read-mostly (FireBeetle fw pending, honestly marked). **Calibration is a wizard, not a field** — the contract's session state machine (`awaiting_stream→streaming→stable→point1→…→point2→save→pending_apply→active\|invalid`); the live raw value is the product's one real-time surface (breathes while drifting, settles green; confirm only when `drift<0.5%`; point 2 ≠ point 1; user types only the known solution value, hub captures ADC/mean/stddev); save is `pending_apply` with the OLD calibration staying active until ack, reject keeps the old one (nothing breaks); review speaks grower language not raw ADC; slope/offset computed for real (linear 2-point, verified `apply(raw)` returns each reference exactly). Old-vs-new-preview vs save-direct is an **open A/B**. **Recorded not resolved:** a sensor has no display name — `ph_1` **is** the `measurement_id` (shared with InfluxDB/MQTT/alert-rules), so a friendly label can only sit beside it and must appear app-wide (Readings, Rules, Calibration, node rows) — deferred as an app-wide decision. **Token reconciliation** (detail in `DESIGN_TOKENS.md` v0.2): the enforcement rule finally applied across the two live artifacts — off-role font sizes mapped to the six roles *by role not nearest pixel* (content→14/15/18, meta→12; 11→12), off-grid spacing → base-4 (hairlines 1/2/3 exempt), status tints → `color-mix` from tokens so they follow the theme (fixes the dark-ground "attention rendered as fine" bug); one deliberate off-scale exception documented (the calibration live value, 44px, larger than `--metric` because it IS the focus). Scripted + re-audited to zero off-grid; all model checks still pass. |
| v0.23 | 2026-08-12 | **Alert Lifecycle Alpha contract frozen.** Current attention remains spatial (Overview → Garden Detail → Node Detail); `alert_events` remains Episode authority and Journal provides the orthogonal time projection without copying Events into `journal_entries`. `/alerts` is now explicitly transitional, stays out of primary navigation, and is removed only after responsibility migration. Rules remain in the shared contextual editor; normal Alpha resolution is automatic; acknowledgement and normal Manual Resolve UX are excluded. Rule/topology changes must close affected OPEN Episodes truthfully and may not leave stranded Episodes. See `ALERT_LIFECYCLE_CONTRACT.md`. |
| v0.24 | 2026-08-13 | **Alert Lifecycle 2D implemented in Journal Calendar.** The existing Calendar and day panel now project one read-only item per `alert_events` Episode, anchored to `triggered_at`, with OPEN/ongoing state, truthful closure reason, severity, Rule/measurement identity, supported lifecycle-snapshot context, and Node Detail navigation. Event filters now include All, Manual, and Alerts while retaining manual subtype and Garden/System/Node filters. The existing complete date-range Journal read model performs the backend projection; source status keeps manual entries usable when Alert projection is unavailable. Multi-day Episodes remain anchored to their start day and expose their end in detail; Calendar does not paint a cross-day span. Timeline remains post-Alpha, and `/alerts` remains transitional for the dedicated 2E removal pass. |
| v0.26 | 2026-08-13 | **Journal frozen as Alpha** (`JOURNAL_CONTRACT.md`). The mature pre-integrated surface was completed, not redesigned: Calendar + Day Panel remain the whole temporal presentation and **Timeline is explicitly not an Alpha requirement**. The future axis stage 1 ships as the **`expectation` subtype** — the one manual subtype allowed ahead of the hub clock, with *no* due/overdue/done lifecycle and no automatic fulfilment; a past expectation stays truthful evidence of what was expected, and what happened is a separate record. Reminders stay unbuilt by decision (Law 9: a reminder that doesn't reliably fire is worse than none). **The hub timezone now owns today/past/future** — the browser's date was a second, silently disagreeing authority. Completion pass closed the probe's real gaps: future calendar days lead into the Expectation flow instead of a post-submit 422; **first run** ("your growing story starts here") is distinguished from an empty month using hub data, where an Alert Episode counts as history; the fake month-picker chevron is gone and **Today survives narrow viewports**; an active filter stays visible and in force in a month with no matches; manual entries reach their canonical evidence (node → Node Detail, garden *and system* → Garden Detail — a system still has no page, so no System Detail was invented); month changes keep the calendar mounted instead of blanking the workspace; the day quick-add became a real button (it was a `<span>` inside a `<button>`); the composer became a proper dialog reusing the existing trap model, and delete uses the product's dialog rather than `window.confirm`. Same-day ordering was contradictory between backend and frontend and is now **one** canonical order (timed items on the clock, undated after them). Journal read models now refresh when a garden/system/node is renamed or removed. |
| v0.25 | 2026-08-13 | **Alert Lifecycle 2E: legacy `/alerts` removed.** The transitional route, `AlertsPage.tsx`, and `AlertsPage.css` are deleted, and the page inventory now contains no global Alert list surface under any name. The frozen §17 removal gate was proven against the runtime first: current attention stays spatial through the backend `garden-health` verdict on Overview/Garden Detail plus per-Reading Episode evidence on Node Detail; global Alert history stays temporal in the 2D Journal projection; Rules stay in the shared `RuleScopeDialog` reachable from Settings, Garden, System, and Node; notifications stay in Settings with the global gate, Telegram channels, and send-test. The page's notification-gate summary was already duplicated by Settings, and its Episode fields are superseded by Node Detail's live value, threshold context, and graph. The frontend manual-resolve wrapper and mutation hook are gone with the page, leaving Alpha with no Manual Resolve UX; the backend `POST /api/alerts/events/{id}/resolve` endpoint remains for compatibility and debugging per contract §9. UI routing and the API namespace stay distinct — `/api/alerts/**` is untouched and still serves Node Detail, Journal, the Rule editor, and Settings. |
| v0.27 | 2026-08-14 | **Fleet read model / Operator Verdict contract frozen** (`FLEET_CONTRACT.md`; contract frozen, runtime implementation pending). `/nodes` is named **Fleet** and is confirmed as the B-usecase operator surface, answering *which physical nodes does this hub manage, and which need technical attention or setup work*. **The node is the Fleet atom**; registration generation stays a backend integrity boundary. The page has **two semantic sections** — Setup (active registrations in `discovered`/`onboarding`, seam = Onboarding, section vanishes when empty) and Operational (`provisioned`, seam = Node Detail) — and **technical deviation never moves a node between them**; the backend owns the classification and exactly one of `setup`/`operator` is non-null per item. Setup is a *derived* projection over `provisioning_state` + config `sync_status` + garden placement (six stages, `config_rejected` = warning, everything else info), and **Setup nodes expose no maintained `connectivity_status`** because liveness is only maintained for provisioned nodes. **The Operator Verdict is backend-owned** — `needs_attention` / `primary_reason` / `secondary_reasons[]` — and the frontend derives no attention, ranking, severity or count from raw fields. **Law 11 at fleet scale: `primary_reason = null` means assessed-and-quiet, never not-assessed**, so a normal node needs no `Operational`/`Healthy`/`In sync` copy at all. Fleet gets its **own operator severity** (`info | warning | error`, no `critical`, severity only on a Reason); Alert severity never contributes. Product decisions closed: firmware outdated **visible, info, not attention** (OTA is not executable, so one artifact upload must not flag the whole fleet); contact stale **warning + attention** and never collapsed into offline; assessment unavailable **warning + attention**, worded as *NodeGarden's* assessment being degraded; awaiting first readings **info, not attention** so a fresh node does not look broken. Ranking is severity band → fixed priority → code, with one **narrow freshness exception**: an offline node reports `no_contact` as primary and demotes retained `safe_mode` to secondary, because contact loss is the current truth while retained runtime observations may be stale; `no_contact` likewise outranks `config_rejected` (a corrected config cannot be delivered). Fleet **never emits generic `Trust degraded` / `Completeness partial`** — it emits the concrete technical reason and leaves Trust/Completeness as Node Detail evidence abstractions. **`battery_percent` is a value, not a verdict**: the shape is future-ready, current firmware produces nothing, so it renders only when present and there is no `battery_low` reason until backend-owned thresholds exist. `unassigned` is banned from the Fleet vocabulary (`system` / `garden_wide` / `unplaced`; unplaced is Setup-only). The runtime target is a **dedicated `GET /api/fleet`** — `/api/nodes` must not be extended, because it is a cheap shared inventory endpoint and must keep its cost/failure profile — with **one `items` array**, backend-owned counts, `?attention=true`, stable name-ascending sorting (status changes never move a row), an **O(1)-in-node-count query invariant** (batched SQLite + one batched Influx query + one manifest read), and **HTTP 200 with SQLite-derived facts preserved when Influx fails**. Recorded runtime gaps: the current page subscribes to no `nodes` events at all, and firmware artifact upload emits no event that could invalidate fleet-wide drift. The visual direction is the **structured four-zone row** from the design prototypes (who/where · technical context · deviation/reason · seam), with column headings tested and rejected — a heading over a mostly-empty column makes silence look like missing data. |
| v0.28 | 2026-08-14 | **Fleet Frozen Alpha implementation completed and qualified.** Production `/nodes` now consumes the dedicated `GET /api/fleet` read model through the canonical Fleet query-key family, uses backend `?attention=true` authority, and subscribes only to the low-volume global `nodes` channel while the shared `gardens` channel supplies topology reconciliation. The surface implements the Setup/Operational split, structured four-zone rows, silent normal state, backend Reason severity, relative contact presentation, Search and Garden presentation filters, honest loading/error/first-run/setup-only/filter-empty states, and canonical Onboarding/Node Detail seams. Desktop 1440×900, constrained 1024×900 and mobile 390×844 browser acceptance passed, including keyboard activation, focus, 44px touch controls, API retry, and event-driven REST refetch for connectivity, runtime, firmware-artifact and topology changes. The legacy KPI/card/table/donut Fleet scaffold and its board-image helper were removed. `evidence_tab` remains future-compatible data; the whole row intentionally opens the Node Detail base route rather than introducing new Fleet routing semantics. |
| v0.30 | 2026-08-19 | **Settings Pass 2: the product surface, and Settings is now FROZEN ALPHA.** 6.10's frozen hierarchy is built: Data & Storage / Notifications / Timelapse, then a collapsed Advanced holding Node connectivity / Calibration / Network & Security. The stacked setting rows are gone — settings are a fixed heterogeneous set, so cards group by concern and related controls share a card. **The page renders a curated inventory, not the API's row list** (`settingsInventory.ts`): the four retired keys come back in every `GET /api/settings` and reach no control, and a future backend key needs a product decision before it can appear. **Per-setting writes, no page Save** — the save lifecycle is a reducer that returns the write it wants rather than performing one, so "cancelling a retention reduction issues no PATCH" is provable. Retention reduction confirms *before* the write through the shared `ModalDialog`, names both values and the daily cleanup schedule, and cancels back to stored truth. **Curated presets never rewrite a stored value**: 7 fps is offered as itself and a `Custom…` path keeps the API's wider range reachable. **Two switches, never one** — the global mute and each channel's gate are separate named switches, and Send test still bypasses both, as the copy says. Telegram Replace preserves channel identity, requires a complete credential pair, prefills nothing and resets its mutation so the token does not outlive the form. Broker stays status-only with MQTT role names one disclosure deeper. Journal's gateway link ships. Qualified in the browser at 1440/1024/390 in both themes (79-check product E2E against the live hub, 27-check injected-state and keyboard pass) — which is what caught the disclosure that announced `aria-expanded="false"` while staying on screen, because an author `display` outranks the UA's `[hidden]` rule. Authority: `SETTINGS_CONTRACT.md`. **No Settings Pass 3**; later visual standardisation belongs to Global Alpha QA. |
| v0.29 | 2026-08-19 | **Settings Pass 1: truth, scope and product contract.** 6.10 re-grounded against executable backend truth rather than the seeded key list. **Four keys retired from the user surface** because nothing consumes them: `retention_days_raw` / `retention_days_downsampled` (InfluxDB policies are fixed at setup — and this was the "single most dangerous setting", which in fact deletes nothing) and `ntp_sync_interval_wired` / `_battery` (the hub injects only the wired value, for every node, and the firmware never reads it — SNTP owns its cadence). All four stay readable and refuse `PATCH`. **The real destructive pair is media retention**, and its deletion is *not* immediate: the `RetentionPruner` runs daily, so the confirmation copy names the next cleanup cycle. `timelapse_retention_days` had **no validator at all** (0, negatives, `true`, arbitrary strings all stored) while driving irreversible file deletion — the Pass-1 P0. `timelapse_resolution` accepted any WIDTHxHEIGHT while the renderer supports exactly three and silently substituted — API and renderer are now the same set. **Maintenance omitted** (`POST /api/diagnostics/sqlite-check` does not exist; disk-pressure shedding is unimplemented design). **Broker status-only** — rotation stays backend/operator capability, unshipped in the UI, so **no Alpha Danger Zone** (an empty one is worse than none) and retention stays a confirm-at-commit side-effect inside Data & Storage. **A hub-wide logical Camera media summary** replaces the "disk overview" — counts and bytes only, no free space or days-to-full, matching the Camera tab's v0.20 refusal to project. **Telegram Replace is real** (channel identity preserved, credentials replaced atomically) and "configured ✓" now means *usable*, not merely *present*. `multiplier` is exposed in Advanced in product language. **Frozen IA:** Standard = Data & Storage / Notifications / Timelapse; Advanced = Node connectivity / Calibration / Network & Security. Authority: `SETTINGS_CONTRACT.md`. Pass 2 implements this hierarchy and must not rediscover scope. |
| v0.31 | 2026-12-24 | P6.5a candidate updates Hardware navigation, status, layout and return behaviour. See the route note above and Fleet §§9–10, 25, 29–30 and 34–36. |
| v0.32 | 2026-12-25 | P6.9 candidate connects the bell to episode evidence, filtered history, delivery and global rules. |
