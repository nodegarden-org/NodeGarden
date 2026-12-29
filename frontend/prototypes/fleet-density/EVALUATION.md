# Fleet density prototypes — A / B / C

Product-design experiment for the future NodeGarden Fleet / Nodes surface.
Not production. No backend contract, no routing, no changes to
`src/features/nodes/NodeInventoryPage.tsx`.

## Run

```bash
cd frontend && npm run dev
# http://localhost:5173/prototypes/fleet-density/
```

Gallery params: `?variant=A|B|C|D`, `?view=page|compare`, `?theme=light|dark`,
`?frame=bare` (renders one variant with no review chrome).
D-only: `?headings=1`, `?fleet=calm`, `?setup=0`.

## Files

| File | What it is |
| --- | --- |
| `FleetPrototypeA_Minimal.jsx` | Variant A — lowest useful density |
| `FleetPrototypeB_Balanced.jsx` | Variant B — power + contact context |
| `FleetPrototypeC_Dense.jsx` | Variant C — upper reasonable bound |
| `FleetPrototypeD_Structured.jsx` | Variant D — B's density in a four-zone grid |
| `PrototypeGallery.jsx` / `main.jsx` / `index.html` | Local review wrapper |
| `screenshots/` | 1440×900 desktop, 390×844 mobile, stacked row comparison, dark mode |

Each prototype file carries its own demo data, its own inline SVG icons and its
own styles. They depend on nothing but React. When the app stylesheet is loaded
they use the real NodeGarden tokens; standalone they fall back to the token
values from `DESIGN_PRINCIPLES v0.1`. The dataset is duplicated per file on
purpose so each stays copy/paste-able.

Shared across all four, so only the row varies: page header, search,
`All` / `Needs attention` filter, garden selector, and the Setup section.

A/B/C are frozen. D is the only variant that takes experiment props
(`showColumnHeadings`, `fleet`, `showSetup`), which the gallery drives.

---

# Prototype A — Minimal

**Preserves.** Node name (with mono fallback ID where a node has no name),
`Garden · System`, the semantic exception, one line explaining that exception,
and the Node Detail affordance. The explanatory line pulls in exactly the one
fact that makes the exception legible — `Last seen 24 min ago` for no-contact,
`12% remaining` for battery low — and nothing else.

**Hides.** Power model, battery, capability, firmware, and last contact on every
normal node.

**Where it feels too sparse.**

- A normal row gives **no freshness signal at all**. `Reservoir Controller /
  Test Garden · Nutrient System` looks identical whether the Hub heard from it
  two seconds ago or nineteen minutes ago. Silence-as-normal only works if you
  fully trust the backend threshold; the operator gets no way to sanity-check
  it, which sits awkwardly against "honest system state".
- **Power model disappears.** Battery nodes and wired nodes look the same.
  For a fleet where battery nodes need physical visits, that is the most useful
  everyday fact on the page and A removes it.
- **Uneven rhythm.** Normal rows are ~67px, abnormal ~88px. The list visibly
  steps as you scan it, which costs some of the calm A is buying.
- It is genuinely the calmest of the three, and the exception column is the most
  legible precisely because nothing else in the row competes.

# Prototype B — Balanced

**Preserves.** Everything A has, plus one restrained context line on every row:
power model, battery where it exists, last contact. Capability is deliberately
omitted (it is C's job).

**Does the context line stay calm?** Yes. It is 12px muted, one line, and it
never wraps at 1440 or 1024. In the stacked comparison it reads as metadata
sitting under the identity, not as content competing with it.

**Do exceptions dominate appropriately?** Yes. The exception is the only
coloured thing in the row, it holds a fixed right-hand position, and danger rows
carry a 3px seam accent plus a 4% tint. Warning rows rely on the toned label
alone and still read clearly at a glance.

**The one weak point.** Merging the reason into the meta line is the weakest
link in B. `Wired · Expected continuous connection · last seen 24 min ago` puts
the *why* in the same grammar as the facts around it; scanning at speed you read
it as one more fact. Bumping it to secondary colour at 500 weight helps, but
only just. In A and C, where the reason owns its own line, it lands faster.

**Unexpected win.** Because normal rows also get a context line, **every row in B
is the same height (87px) and the same shape**. It has the best positional
memory of the three by a clear margin.

# Prototype C — Dense

**Extra value gained.**

- Capability tells you what a node *is*, not just where it is. `Wired · 3
  sensors · FW 0.8.0` answers "is this the one with the three probes?" without a
  click.
- Firmware on normal rows makes fleet-wide version drift visible by scanning,
  which is otherwise a Firmware-page trip.

**Visual noise that appears.**

- Abnormal rows go to four lines (106px). The operational list is ~18% taller
  than A's for no additional decision-relevant information in the abnormal case.
- **Ragged fields.** Capability exists for only 3 of the 8 nodes in this
  dataset, so the facts line is a different shape on nearly every row
  (`Wired · FW 0.8.0` vs `Battery · 78% · 2 sensors · FW 0.8.0`). Nothing lines
  up and the eye cannot build a template. C's value is hostage to field coverage
  the product does not currently have.
- **It needed a suppression rule.** When firmware *is* the exception, `FW 0.7.1`
  has to be removed from the facts line or it duplicates the reason. That is the
  first sign of this surface turning into device-management software: dense rows
  start needing per-field logic.
- The facts line and the reason line are both 12px and differ only in colour, so
  the intended "facts vs why" split is softer than it should be.

---

# Cross-comparison

**Scan speed.** B ≈ A > C. A has the least to read, but B's uniform row height
means the eye lands in the same place every time. C's variable-length facts line
breaks the sweep.

**Exception visibility.** Effectively identical in all three. This is the most
useful result of the experiment: the exception rides a separate channel (right-
hand label + tone + seam accent) from the context line, so **adding context
density did not cost exception visibility**. Density and exception treatment can
be decided independently.

**Positional memory.** B best (identical height and shape on every row), A
second, C worst.

**Technical usefulness.** C > B >> A. A cannot answer "which nodes run on
battery" or "when did I last hear from this one" without a click. B answers
both. C also answers "what is on it" and "what is it running".

**Visual calm.** A > B > C. The A→B gap is one 12px muted line and is small;
the B→C gap is a whole extra line plus a ragged one, and is large.

**Mobile (390×844).** All three work, none needs horizontal scrolling, rows
become card-like with the exception dropping under the name. The real finding is
not about rows: the header, toolbar and Setup section consume the entire first
mobile screen in **all three** variants, so `Your Nodes` starts below the fold
regardless of density. That is a chrome problem, not a row problem. C's four-line
rows wrap to five or six lines at 390px, which is where dense stops paying.

**Setup vs Operational.** Holds up in all three, unchanged. The soft-surface
Setup card with its inline action button reads as different material from the
white operational list. `Discovered` stays neutral and `Config rejected` is
amber rather than red, so setup reads as work rather than damage.

**Drilling into Node Detail.** Whole-row button, right chevron that shifts on
hover, real focus ring. No per-row "Open details" button is needed, and problem
rows did **not** need a stronger `Inspect` affordance — the seam accent already
makes them the obvious targets.

## Two caveats before deciding

1. **The dataset is a stress test, not a fleet.** 6 of 8 nodes are abnormal. A
   real steady-state fleet is closer to 1 in 8. On calm data, A's page becomes
   near-empty and B's context line becomes the only content on the page — which
   is exactly the condition where "is silence too silent" gets answered. Re-run
   this comparison against a calm dataset before committing.
2. **The density choice matters less than the chrome above it.** After header,
   toolbar and Setup, the first 1440×900 screen shows ~5 operational rows in A
   and ~4 in C. One row. Most of the scanning budget is spent before the list
   starts.

## What the evidence supports

B, on the strength of uniform row geometry (best positional memory), the
recovery of the two facts an operator actually uses daily (power model and last
contact), and a context line that measurably stays quiet. Its one fixable defect
is the inline reason — giving the reason its own line, as A and C do, would
close the gap without adding a permanent line to normal rows.

C is worth keeping alive only if capability and firmware coverage becomes near
universal; on today's field coverage it buys raggedness.

FLEET DENSITY PROTOTYPES READY FOR PRODUCT REVIEW

---

# Prototype D — Structured Balanced

Same density as B. The experiment is where the facts live, not which facts.
Four semantic zones on a real grid (`grid-template-areas`), two text lines,
identical geometry in the Setup section.

Measured row heights, 1440px viewport / 1116px content column:

| | normal row | exception row | 8-row list |
| --- | --- | --- | --- |
| B | 87px | 87px | 703px |
| D | 68px | 68px | 551px |

## B vs D

**Horizontal space use.** D is the answer to the gap B left. B spends the
middle of a 1116px row on nothing and pushes the exception to the far right;
D fills that middle with the technical context and lands the exception at a
predictable 62% mark. The row is no longer "content, void, status".

**Scan speed.** D is faster, and for a structural reason: in B the three facts
share one sentence, so reading power means parsing a line; in D power is a
column you sweep. Reading "which nodes are on battery" in B means reading eight
sentences. In D it is one vertical pass.

**Technical context.** Same content, materially better legibility. Splitting
power onto line 1 and contact onto line 2 also recovered a small honesty win:
"Last seen 24 min ago" for the no-contact node versus "Seen 7 min ago" for a
node still checking in. In B's run-on line that distinction was invisible.

**Exceptions.** Better in D. The deviation gets a zone rather than a slot at
the end of a sentence, so the reason is finally a peer of the label instead of
one more `·`-separated fragment. This closes the single defect flagged against
B in the first round.

**Visual calm.** A tie, with different failure modes. B is calm because rows are
plain; D is calm because everything lines up. D's cost is the empty right third
on normal rows, which is very visible on the calm fleet — though it reads as
"nothing wrong here" rather than as a hole, because no heading promises content
there (see D1 vs D2 below).

**Enterprise-table feeling.** D1 does not cross the line: no rules, no zebra, no
header, borders only between rows, radius and tint unchanged from A/B/C. It
reads as an aligned list, not a spreadsheet. D2 does cross it (below).

**Row-height consistency.** D's best result. B achieved uniform rows by giving
normal nodes a third line they did not need. D achieves it by construction —
normal and exception rows are both 68px because the deviation lives *beside*
the context, not under it. That is 22% less vertical space than B for the same
eight nodes, and roughly 6 rows above the fold at 1440×900 versus B's 4–5.

**Positional memory.** D wins outright. B gives you a stable row height; D gives
you a stable *address* for every fact — name top-left, contact under power,
deviation at the same x on every row.

### One real fragility, found and fixed

At ~764px content width (a 1024px laptop with the sidebar showing), the longest
label, `2 expected measurements unavailable`, wraps. In the first build that
stretched grid row 1 and pushed the identity and context second lines out of the
list's shared rhythm — one wrapping cell visibly broke the whole row.

Fixed by pinning line 1 (`grid-template-rows: var(--fp-line-1) auto`) and making
the deviation zone a single cell spanning both rows. A long label now grows the
zone downwards; every other column stays on the shared baseline. See
`screenshots/D_narrow764.png`. Worth knowing that D's alignment promise needs
this care — it is not free.

### Root Zone Sensor duplication — tested

`Battery · 12%` in the technical zone plus `12% remaining` in the deviation zone
was compared against dropping the percentage from the technical zone.

**Keep the percentage.** Suppressing it makes the one battery node you actually
care about the only row missing its number, and the technical column stops being
scannable exactly where it matters. The duplication reads as confirmation, not
stutter: the two instances sit ~270px apart in different type treatments and
different roles (routine reading vs explanation). If it still bothers reviewers,
the better fix is changing the *reason* copy — B's `Replace or recharge soon`
works — rather than removing a fact from a column.

## D1 (no headings) vs D2 (headings)

**D1.** The recurring geometry teaches the structure within two or three rows.
Nothing promises that a zone will be filled, so the empty deviation zone on a
normal node reads as absence of news.

**D2.** `NODE · TECHNICAL · STATUS` is legible and does make the first read
slightly faster — but it changes what the page *is*. Two specific problems:

1. A column heading is a promise of content. `STATUS` over a column that is
   empty on most rows makes silence look like missing data — which is precisely
   the reading the silent-normal rule exists to prevent. On the calm fleet, D2
   shows a `STATUS` header above six blank cells.
2. Headings plus a tinted header band is the exact visual signature of fleet
   management software, and it invites the next requests: sort by status, add a
   column, make it resizable.

**D1 fits NodeGarden.** D2's gain is small and only on the first visit; its cost
is permanent and points the surface at the aesthetic the brief rules out.

## Stress fleet vs calm fleet

Yes — the technical context column still justifies itself, and it is the reason
D survives a normal day where A would not.

On the calm fleet (`fleet=calm`, 2 of 8 nodes deviating) the deviation column is
empty on six rows, and the two exceptions are *more* visible than on the stress
fleet, not less: they are the only marks in an otherwise blank third. The middle
column carries the page — `Wired / Battery · 64% / Backup / Battery · 78%` plus
last contact is genuinely the everyday operator answer, and it stays scannable
whether or not anything is wrong.

The honest cost: on a calm fleet roughly 30% of the row width is unused on most
rows. It looks intentional rather than broken, but it is the strongest argument
anyone will make against D.

## Setup vs no Setup

The Setup section costs **233px of first screen** — the fleet list starts at
y≈487 with Setup shown and y≈254 without. That is about 3.4 D rows.

With no Setup on a 1440×900 screen, the entire eight-node fleet fits above the
fold with room left over (`screenshots/D_calm_nosetup.png`). This is the mature-
installation view and it is the strongest D looks: header, toolbar, one list,
done. It also retires the finding from round one that the chrome above the list
dominates the first screen — that was true with Setup present, and D plus an
empty Setup section removes it entirely.

## Mobile

The semantic grid collapses cleanly. Rows become identity → location → one
merged context line (`Battery · 78% · Seen 4 min ago`) → deviation only if
present. No horizontal scrolling, no empty vertical holes where the deviation
column was, chevron still vertically centred. Normal rows are three lines,
exception rows five.

The Setup row collapses through the same mechanism (`display: contents` on wide
layouts, flex when narrow), so hardware and last-seen merge onto one line and the
action drops below the state.

**D collapses on a container query, not a media query, and that matters.** The
grid's constraint is the width of the content column, and in the real app the
sidebar takes 260px of the viewport away — a 1024px laptop leaves ~700px of
content, a 1440px desktop leaves ~1116px. A viewport-keyed breakpoint answers
the wrong question at both ends. `container-type: inline-size` on the prototype
root plus `@container fpd (max-width: 660px)` makes D collapse when the row
actually runs out of room, in the gallery and in the app alike. (A/B/C keep
their original media queries; they are frozen and their rows are not
width-sensitive in the same way.)

The consequence at laptop width: at ~700px of content the grid stays, and only
the longest label wraps — the row-spanning fix above keeps every other column on
the shared baseline (`screenshots/D_narrow764.png`). That is a better outcome
than dropping a laptop to phone cards. It does mean one row in eight is ~105px
instead of 68px on a 1024px laptop; shortening
`2 expected measurements unavailable` would remove even that.

FLEET STRUCTURED ROW PROTOTYPE READY FOR REVIEW
