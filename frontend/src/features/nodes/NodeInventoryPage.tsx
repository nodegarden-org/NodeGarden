import { MediaRemovalNotice } from "./MediaRemovalNotice";
import { useEffect, useMemo, useRef, useState } from "react";
import { useLocation } from "react-router-dom";
import { flushSync } from "react-dom";
import { ChevronRight, LayoutGrid, List, ListFilter, Plug, Plus, X } from "lucide-react";
import { Button, ButtonLink } from "../../design-system/primitives/Button";
import { Checkbox } from "../../design-system/primitives/Choice";
import { SelectField } from "../../design-system/primitives/Field";
import { StateNotice } from "../../design-system/primitives/StateNotice";
import { HardwareCard, type HardwareCardLayout } from "../../design-system/product/HardwareCard";
import { HardwareStatusAnchor } from "../../design-system/product/HardwareStatus";
import { SchematicArt } from "../../design-system/product/SchematicArt";
import { useDsEnvironment } from "../../design-system/context";
import type { FleetResponse } from "../../api/fleet";
import { entryId, useEntryState } from "../../hooks/useEntryState";
import { useFleet } from "../../hooks/useFleet";
import { useChannel } from "../../providers/useWebSocket";
import { GardenManagement } from "../gardens/GardenManagement";
import { BoardIllustration } from "../illustrations/Illustration";
import { useWorkshopScope } from "./useWorkshopScope";
import { fleetGardenOptions } from "./fleetPresentation";
import { HardwareHeader, HardwareToolbar } from "./HardwareHeader";
import {
  GROUP_OPTIONS, SORT_OPTIONS, arrange, continuationCopy, plural, technicalSnapshot,
  type GroupBy, type SetupKind, type SortBy, type TechnicalGroup, type WorkshopCard,
} from "./workshopModel";

const LAYOUT_KEY = "nodegarden.hardware.layout";
const LAYOUT_TRANSITION_MS = 280;
let unsavedLayout: HardwareCardLayout | undefined;

function readLayout(): HardwareCardLayout {
  if (unsavedLayout) return unsavedLayout;
  try {
    return localStorage.getItem(LAYOUT_KEY) === "list" ? "list" : "gallery";
  } catch { return "gallery"; }
}

function writeLayout(layout: HardwareCardLayout) {
  try {
    localStorage.setItem(LAYOUT_KEY, layout);
    unsavedLayout = undefined;
  } catch { unsavedLayout = layout; }
}

// Remember only positions for Back, never a copy of the Fleet response.
const positions = new Map<string, Map<string, TechnicalGroup>>();

function useTechnicalGroups(entry: string, groupBy: GroupBy, response?: FleetResponse) {
  const [held, setHeld] = useState(() => positions.get(entry) ?? new Map<string, TechnicalGroup>());
  const current = useMemo(() => technicalSnapshot(response?.items ?? []), [response]);
  // Newly arrived nodes also stay where they first appeared. A filtered
  // response can temporarily omit any number of previously grouped nodes.
  if (groupBy === "technical" && [...current.keys()].some(id => !held.has(id))) {
    setHeld(new Map([...current, ...held]));
  }
  useEffect(() => {
    if (groupBy !== "technical") {
      positions.delete(entry);
      return;
    }
    positions.set(entry, held);
    if (positions.size > 20) positions.delete(positions.keys().next().value!);
  }, [entry, held, groupBy]);
  return { held, regroup: () => setHeld(current) };
}

export default function NodeInventoryPage() {
  const location = useLocation();
  const scope = useWorkshopScope();
  const initialAttention = new URLSearchParams(location.search).get("attention") === "true"
    || location.state?.workshopAttention === true;
  return <Workshop key={entryId(location)} entry={scope} initialAttention={initialAttention} />;
}

function Workshop({ entry, initialAttention }: { entry: string; initialAttention: boolean }) {
  const { reducedMotion } = useDsEnvironment();
  const rootRef = useRef<HTMLDivElement>(null);
  const filterButton = useRef<HTMLButtonElement>(null);
  const [layout, setLayoutState] = useState(readLayout);
  const [filtersOpen, setFiltersOpen] = useEntryState<boolean>("filtersOpen", false);
  const [attention, setAttention] = useEntryState("attention", initialAttention, entry);
  const [search, setSearch] = useEntryState<string>("search", "", entry);
  const [gardenId, setGarden] = useEntryState<string>("garden", "all", entry);
  const [groupBy, setGroup] = useEntryState<GroupBy>("group", "none", entry);
  const [sortBy, setSort] = useEntryState<SortBy>("sort", "name", entry);
  const fleet = useFleet(attention ? { attention: true } : undefined);
  useChannel("nodes");
  const { data: response, counts, historical, unavailable } = fleet;
  const { held, regroup } = useTechnicalGroups(entry, groupBy, response);
  const arrangement = useMemo(() => response && arrange(response.items,
    { search, gardenId, groupBy, sortBy },
    { generatedAt: response.generated_at, historical }, held),
  [response, search, gardenId, groupBy, sortBy, historical, held]);
  const gardens = useMemo(() => fleetGardenOptions(response?.items ?? []), [response]);
  const gardenName = gardens.find(([id]) => id === gardenId)?.[1];
  const gardenOptions = [{ value: "all", label: "All gardens" },
    ...gardens.map(([value, label]) => ({ value, label }))];
  if (gardenId !== "all" && !gardenName) gardenOptions.push({ value: gardenId, label: "Selected garden" });

  function chooseGroup(next: GroupBy) {
    if (next === "technical") regroup();
    setGroup(next);
  }
  function clearFilters() {
    setAttention(false);
    setSearch("");
    setGarden("all");
    filterButton.current?.focus();
  }

  /** Gallery ⇄ List: same cards, same order; a short shared-element transition where motion is welcome. */
  const switchLayout = (next: HardwareCardLayout) => {
    if (next === layout) return;
    writeLayout(next);
    const root = rootRef.current;
    const anchor = root ? scrollAnchor(root) : null;
    const apply = () => {
      flushSync(() => setLayoutState(next));
      if (!root || !anchor) return;
      const el = anchor.element;
      if (root.contains(el)) window.scrollBy(0, el.getBoundingClientRect().top - anchor.top);
    };
    if (!root || reducedMotion || !("startViewTransition" in document)) {
      apply();
      return;
    }
    // Bounded: only cards on screen take part, never the whole fleet.
    const named = new Set<HTMLElement>();
    const name = () => visibleCards(root).forEach((el) => {
      el.style.setProperty("view-transition-name", CSS.escape(`hw-${el.dataset.node}`));
      named.add(el);
    });
    name();
    const transition = document.startViewTransition(() => { apply(); name(); });
    // The pseudo-elements live on the document root, outside [data-ngds],
    // so the timing is set on their animations rather than in a stylesheet.
    const easing = getComputedStyle(root).getPropertyValue("--ease-out").trim() || "ease-out";
    transition.ready.then(() => {
      for (const animation of document.getAnimations()) {
        const effect = animation.effect as KeyframeEffect | null;
        if (effect?.pseudoElement?.startsWith("::view-transition")) effect.updateTiming({ duration: LAYOUT_TRANSITION_MS, easing });
      }
    }, () => undefined);
    transition.finished.finally(() => {
      named.forEach((el) => el.style.removeProperty("view-transition-name"));
    });
  };

  const emptyHub = response?.counts.setup === 0 && response.counts.operational === 0;
  const searching = search.trim() !== "" || gardenId !== "all";
  const showTools = (counts && !emptyHub) || attention || searching;
  const groupLabel = GROUP_OPTIONS.find((o) => o.value === groupBy)?.label;
  const chips: Array<{ id: string; label: string; clear: () => void }> = [];
  if (attention) chips.push({ id: "attention", label: "Needs attention", clear: () => setAttention(false) });
  if (gardenId !== "all") chips.push({ id: "garden", label: gardenName ?? "Selected garden", clear: () => setGarden("all") });
  if (groupBy !== "none" && groupLabel) chips.push({ id: "group", label: `Grouped by ${groupLabel.toLowerCase()}`, clear: () => setGroup("none") });
  if (sortBy !== "name") chips.push({ id: "sort", label: "Sorted by placement", clear: () => setSort("name") });

  return (
    <div
      className="hw-workspace hw-workshop"
      aria-busy={fleet.isFetching || undefined}
      data-workshop={!response ? "no-answer" : emptyHub ? "empty" : "list"}
      data-layout={layout}
      data-historical={historical || undefined}
      ref={rootRef}
    >
      <HardwareHeader counts={counts} historical={fleet.countsHistorical}
        attention={{ view: "nodes", pressed: attention, onToggle: () => setAttention(!attention) }} />
      <MediaRemovalNotice />
      <Notices response={response} historical={historical} unavailable={unavailable}
        onRetry={() => void fleet.refetch()} />
      {showTools && <HardwareToolbar
        label="Find nodes"
        placeholder="Find a node"
        search={{ value: search, onChange: (e) => setSearch(e.target.value) }}
        action={(
          <button
            type="button"
            className="hw-filter"
            ref={filterButton}
            aria-expanded={filtersOpen}
            aria-controls="hw-filters"
            data-active={chips.length > 0 || undefined}
            onClick={() => setFiltersOpen(!filtersOpen)}
          >
            <ListFilter aria-hidden="true" />
            <span className="ngds-sr-only">Filter and arrange{chips.length > 0 ? `, ${chips.length} active` : ""}</span>
            {chips.length > 0 && <span className="hw-filter__badge" aria-hidden="true">{chips.length}</span>}
          </button>
        )}
      >
        {filtersOpen && (
          <div id="hw-filters" className="hw-filters" role="group" aria-label="Filter and arrange">
            <SelectField label="Group" value={groupBy} onChange={(e) => chooseGroup(e.target.value as GroupBy)} options={GROUP_OPTIONS} />
            <SelectField label="Sort" value={sortBy} onChange={(e) => setSort(e.target.value as SortBy)} options={SORT_OPTIONS} />
            <SelectField label="Garden" value={gardenId} options={gardenOptions} onChange={e => setGarden(e.target.value)} />
            <Checkbox
              label={`Only nodes that need technical attention${counts?.needs_attention ? ` (${counts.needs_attention})` : ""}`}
              checked={attention}
              onChange={(e) => setAttention(e.target.checked)}
            />
            <div className="hw-filters__actions">
              {(chips.length > 0 || searching) && <Button onClick={() => { clearFilters(); setGroup("none"); setSort("name"); }}>Reset</Button>}
              <Button variant="secondary" onClick={() => { setFiltersOpen(false); filterButton.current?.focus(); }}>Done</Button>
            </div>
          </div>
        )}
        {chips.length > 0 && (
          <ul className="hw-chips" aria-label="Active filters">
            {chips.map((c) => (
              <li key={c.id}>
                <button type="button" className="hw-chip" data-chip={c.id} onClick={() => { c.clear(); filterButton.current?.focus(); }} aria-label={`Remove: ${c.label}`}>
                  {c.label}<X aria-hidden="true" />
                </button>
              </li>
            ))}
          </ul>
        )}
      </HardwareToolbar>}

      {!response && !unavailable && <LoadingCards layout={layout} />}
      {response && emptyHub && !historical && (
        <section className="hw-workshop__invite" aria-labelledby="hw-invite-title" data-empty-hub>
          <div className="hw-workshop__invite-art"><SchematicArt art="node" decorative /></div>
          <h2 id="hw-invite-title" className="hw-section__title">Add your first node</h2>
          <p className="ngds-helper">A node is a small board that measures your Garden. NodeGarden helps you pick it, wire it and set it up.</p>
          <AddNode />
        </section>
      )}
      {response && arrangement && !emptyHub && (
        <Results arrangement={arrangement} counts={response.counts} historical={historical} layout={layout}
          searching={searching} attention={attention} clearFilters={clearFilters} regroup={regroup} switchLayout={switchLayout} />
      )}
      <GardenManagement />
    </div>
  );
}

function AddNode({ secondary = false }: { secondary?: boolean }) {
  return <ButtonLink variant={secondary ? "secondary" : "primary"} href="/onboarding"><Plus aria-hidden="true" /><span>Add node</span></ButtonLink>;
}

function Results({ arrangement, counts, historical, layout, searching, attention, clearFilters, regroup, switchLayout }: {
  arrangement: ReturnType<typeof arrange>;
  counts: FleetResponse["counts"];
  historical: boolean;
  layout: HardwareCardLayout;
  searching: boolean;
  attention: boolean;
  clearFilters: () => void;
  regroup: () => void;
  switchLayout: (next: HardwareCardLayout) => void;
}) {
  const heading = useRef<HTMLHeadingElement>(null);
  const { setup: setupCards, moved, groups, shown } = arrangement;
  const shownOperational = shown - setupCards.length;
  return (
    <>
      {searching && shown === 0 && (
        <StateNotice kind="empty" title="No nodes match these filters" live={false} action={<Button onClick={clearFilters}>Clear filters</Button>}>
          Search looks at node names, Gardens and Systems.
        </StateNotice>
      )}

      {setupCards.length > 0 && <SetupContinuation cards={setupCards} historical={historical} />}

      <section className="hw-section hw-workshop__section" aria-labelledby="hw-nodes-title" data-section="operational">
        <div className="hw-workshop__nodeshead">
          <h2 ref={heading} tabIndex={-1} id="hw-nodes-title" className="hw-section__title">Your nodes</h2>
          {counts.operational > 0 && (
            <div className="hw-viewswitch" role="group" aria-label="Layout">
              <button type="button" aria-pressed={layout === "gallery"} aria-label="Gallery view" data-layout-choice="gallery" onClick={() => switchLayout("gallery")}><LayoutGrid aria-hidden="true" /></button>
              <button type="button" aria-pressed={layout === "list"} aria-label="List view" data-layout-choice="list" onClick={() => switchLayout("list")}><List aria-hidden="true" /></button>
            </div>
          )}
        </div>
        {moved.length > 0 && (
          <StateNotice kind="info" title={`${plural(moved.length, "node", "nodes")} changed technical status`} action={<Button onClick={() => { regroup(); heading.current?.focus(); }}>Regroup</Button>}>
            {moved.length === 1 ? "It stays" : "They stay"} where you saw {moved.length === 1 ? "it" : "them"} until you regroup. The card shows the latest reported status.
          </StateNotice>
        )}
        {attention && shownOperational === 0 && !searching && !historical && (
          <StateNotice kind="empty" title="No nodes need technical attention" live={false} action={<Button onClick={clearFilters}>Show all nodes</Button>}>
            This filter is your hub's own: it lists nodes with a technical problem worth acting on.
          </StateNotice>
        )}
        {counts.operational === 0 && !attention && !historical && !searching && (
          <div className="hw-workshop__setup-only" data-setup-only>
            <p className="ngds-helper">No node is set up yet.</p>
            <AddNode secondary />
          </div>
        )}
        {groups.map((g) => (
          g.label
            ? (
                <section key={g.id} className="hw-workshop__group" aria-labelledby={`hw-${g.id}`} data-group={g.id}>
                  <h3 id={`hw-${g.id}`} className="hw-workshop__group-title">{g.label} <span className="ngds-helper">{g.cards.length}</span></h3>
                  <CardGrid cards={g.cards} level={4} layout={layout} historical={historical} />
                </section>
              )
            : <CardGrid key={g.id} cards={g.cards} level={3} layout={layout} historical={historical} />
        ))}
        {searching && shownOperational > 0 && <p className="ngds-helper">Showing {shownOperational} of {arrangement.total} nodes.</p>}
      </section>
    </>
  );
}

export function CardGrid({ cards, level, layout, historical }: { cards: readonly WorkshopCard[]; level: 3 | 4; layout: HardwareCardLayout; historical: boolean }) {
  return (
    <ul className="hw-workshop__grid" data-layout={layout} role="list">
      {cards.map((c) => (
        <li key={c.id}>
          <HardwareCard
            card={{
              id: c.id,
              name: c.name,
              nameMono: c.unnamed,
              art: <BoardIllustration node={c.boardIdentity} />,
              garden: c.garden,
              place: c.place,
              status: c.status,
              firmware: c.firmware,
              power: c.power,
              contact: c.contact,
              model: c.board,
            }}
            href={c.action.href}
            returnId={"node:" + c.id}
            layout={layout}
            headingLevel={level}
            historical={historical}
          />
        </li>
      ))}
    </ul>
  );
}

/* ---------- Setup continuation (P4.1-OE1 §5) ---------- */

const SETUP_ORDER: readonly SetupKind[] = ["rejected", "running", "pending"];

/**
 * Nodes the hub lists as not set up yet, as a friendly next step. Pending,
 * running and rejected setups are told apart and never reassure about a
 * failure; with more than one node the person chooses which one. Every
 * action is the accepted P3 path: Meet for a pending node, the node's own
 * Living Apply for a sent configuration (its recovery included).
 */
export function SetupContinuation({ cards, historical }: { cards: readonly WorkshopCard[]; historical: boolean }) {
  return (
    <div className="hw-continue-stack" data-section="setup">
      {SETUP_ORDER.map((kind) => {
        const matching = cards.filter((c) => c.setupKind === kind);
        return matching.length ? <ContinuationPanel key={kind} kind={kind} cards={matching} historical={historical} /> : null;
      })}
    </div>
  );
}

function ContinuationPanel({ kind, cards, historical }: { kind: SetupKind; cards: readonly WorkshopCard[]; historical: boolean }) {
  const titleId = `hw-continue-${kind}`;
  const copy = continuationCopy(kind, cards, historical);
  return (
    <section className="hw-continue" data-kind={kind} data-historical={historical || undefined} aria-labelledby={titleId}>
      <div className="hw-continue__body">
        {kind === "pending" && !historical && <Plug aria-hidden="true" className="hw-continue__icon" />}
        <div className="hw-continue__text">
          <h2 id={titleId} className="hw-continue__title">{copy.title}</h2>
          <p className="hw-continue__lead">{copy.lead}</p>
        </div>
      </div>
      <ul className="hw-continue__nodes" role="list">
        {cards.map((c) => {
          const status = c.status;
          return (
            <li key={c.id} className="hw-continue__node" data-node={c.id}>
              <span className="hw-continue__art"><HardwareStatusAnchor art={<BoardIllustration node={c.boardIdentity} />} status={status} historical={historical} /></span>
              <span className="hw-continue__who">
                <span className={c.unnamed ? "hw-continue__name ngds-hwcard__mono" : "hw-continue__name"}>{c.name}</span>
                <span className="hw-continue__stage" data-tone={status.tone}>{status.text} · {c.contact}</span>
              </span>
              <ContinueAction card={c} />
            </li>
          );
        })}
      </ul>
    </section>
  );
}

function ContinueAction({ card }: { card: WorkshopCard }) {
  const label = card.action.kind === "open" ? "Open" : card.action.label;
  return (
    <a className="hw-continue__action" href={card.action.href} data-return-id={"setup:" + card.id}>
      <span aria-hidden="true">{label}</span>
      <span className="ngds-sr-only">{label}: {card.name}</span>
      <ChevronRight aria-hidden="true" />
    </a>
  );
}

/** Cards on screen now (the transition is bounded to them). */
function visibleCards(root: HTMLElement): HTMLElement[] {
  const height = window.innerHeight;
  return [...root.querySelectorAll<HTMLElement>(".ngds-hwcard[data-node]")].filter((el) => {
    const r = el.getBoundingClientRect();
    return r.bottom > 0 && r.top < height;
  });
}

/** The card to keep in place across a layout switch: the focused one, else the first fully in view. */
function scrollAnchor(root: HTMLElement): { element: HTMLElement; top: number } | null {
  const visible = visibleCards(root);
  const focused = (document.activeElement as HTMLElement | null)?.closest<HTMLElement>(".ngds-hwcard[data-node]");
  const el = (focused && visible.includes(focused) ? focused : null) ?? visible.find((e) => e.getBoundingClientRect().top >= 0) ?? visible[0];
  return el?.dataset.node ? { element: el, top: el.getBoundingClientRect().top } : null;
}

/** Loading: the page's frame and neutral placeholders; no invented rows, names or counts. */
function LoadingCards({ layout }: { layout: HardwareCardLayout }) {
  return (
    <div className="hw-workshop__loading" data-loading>
      <StateNotice kind="loading" title="Asking your hub for its hardware…" />
      <ul className="hw-workshop__grid hw-workshop__skeleton" data-layout={layout} aria-hidden="true">
        {[0, 1, 2, 3].map((i) => <li key={i}><span className="hw-skeleton" /></li>)}
      </ul>
    </div>
  );
}

function Notices({ response, historical, unavailable, onRetry }: {
  response?: FleetResponse;
  historical: boolean;
  unavailable: boolean;
  onRetry: () => void;
}) {
  const retry = <Button onClick={onRetry}>Try again</Button>;
  if (!response) {
    return unavailable ? (
      <StateNotice kind="unavailable" title="Hardware unavailable" action={retry}>
        Your hub hasn’t returned a list for this view.
      </StateNotice>
    ) : null;
  }
  if (historical) {
    return (
      <StateNotice kind={unavailable ? "unavailable" : "stale"}
        title={unavailable ? "Couldn’t refresh your hardware" : "Checking with your hub…"}
        action={unavailable ? retry : undefined}>
        This is what your hub reported at {clockAt(response.generated_at)}. Nothing here is current until it answers again.
      </StateNotice>
    );
  }
  const partial = response.evidence.measurements === "unavailable";
  const absent = response.evidence.firmware_artifact === "absent";
  if (!partial && !absent) return null;
  return (
    <div className="hw-stack-tight">
      {partial && (
        <StateNotice kind="partial" title="Readings can't be checked right now" live={false}>
          Your hub can't reach its reading store. Connection, power, configuration and firmware facts are current.
        </StateNotice>
      )}
      {absent && <p className="ngds-helper" data-firmware-absent>Your hub has no firmware file, so firmware isn't compared.</p>}
    </div>
  );
}

function clockAt(iso: string): string {
  const t = new Date(iso);
  return `${String(t.getUTCHours()).padStart(2, "0")}:${String(t.getUTCMinutes()).padStart(2, "0")} UTC`;
}
