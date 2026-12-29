/**
 * Hardware Workshop (UX W08.1; owner revision P4.1-OE1) on the fixture
 * hub's Fleet answer.
 *
 * One canonical card model, two presentations: Gallery (default; large P3
 * board art with the status anchor, name, Garden, short status) and List
 * (the same card with firmware, power, last contact and the board). The
 * person's layout is remembered in this browser; search, filters,
 * grouping and sort survive a switch, and so do the cards themselves,
 * their order, focus and scroll place. A compact toolbar keeps search in
 * view and arrangement behind one filter control. Nodes the hub lists as
 * not set up yet are a friendly continuation above the cards, which
 * reuses the accepted P3 setup and recovery paths.
 *
 * Truth stays with the hub: sections, reasons, counts and the attention
 * filter are its answer (../model/fleet.ts); this page arranges and words
 * them (../model/workshop.ts).
 */
import { useEffect, useLayoutEffect, useMemo, useRef, useState, type MouseEvent, type ReactNode } from "react";
import { flushSync } from "react-dom";
import { ChevronRight, LayoutGrid, List, ListFilter, Plug, Plus, X } from "lucide-react";
import {
  Button,
  Checkbox,
  HardwareCard,
  HardwareStatusAnchor,
  SchematicArt,
  SelectField,
  StateNotice,
  useDsEnvironment,
} from "../../../src/design-system";
import type { FleetResponse } from "../../../src/api/fleet";
import type { ManagePageArgs } from "../../first/FirstExperience";
import { manageHub, useManageHub } from "../hub";
import { signatures } from "../model/fleet";
import { runtimeOf, workshopScenario } from "../fixtures/seeds";
import { LAYOUT_TRANSITION_MS, readLayout, writeLayout, type HardwareLayout } from "../preferences";
import { HardwareHeader, HardwareToolbar } from "./HardwareHeader";
import { memory, remember } from "./memory";
import {
  GROUP_OPTIONS,
  SORT_OPTIONS,
  arrange,
  continuationCopy,
  historicalStatus,
  plural,
  technicalSnapshot,
  type GroupBy,
  type SetupKind,
  type SortBy,
  type TechnicalGroup,
  type WorkshopCard,
  type WorkshopView,
} from "../model/workshop";

export function WorkshopPage({ args }: { args: ManagePageArgs }) {
  const { state, world } = args;
  const m = useManageHub();
  const { reducedMotion } = useDsEnvironment();
  const rootRef = useRef<HTMLDivElement>(null);
  const [view, setViewState] = useState<WorkshopView>(memory.view);
  const [attention, setAttentionState] = useState(memory.attention);
  const [snapshot, setSnapshot] = useState<Map<string, TechnicalGroup>>(memory.snapshot);
  const [layout, setLayoutState] = useState<HardwareLayout>(readLayout);
  const [filtersOpen, setFiltersOpen] = useState(false);
  const setView = (v: WorkshopView) => { remember({ view: v }); setViewState(v); };
  const setAttention = (a: boolean) => { remember({ attention: a }); setAttentionState(a); };

  // Requested on open and whenever something the Fleet answer depends on
  // changes (the hub's realtime invalidation, FLEET_CONTRACT.md §34).
  const relevance = useMemo(() => JSON.stringify([state.connectivity, [...signatures(state)], Object.values(state.installation.nodes).map((n) => [n.name, n.gardenId, n.systemId, n.configRejected])]), [state]);
  useEffect(() => {
    manageHub.request(attention);
  }, [attention, relevance, m.evidence, m.scenario]);

  // Back from a node: focus returns to the card the person opened (UX N03), not to the page title.
  useLayoutEffect(() => {
    const node = memory.returnTo;
    remember({ returnTo: null });
    if (!node) return;
    document.querySelector<HTMLElement>(`.ref-workshop [data-node="${node}"] .ngds-hwcard__link`)?.focus({ preventScroll: true });
  }, []);
  const rememberCard = (e: MouseEvent) => {
    const card = (e.target as Element).closest<HTMLElement>(".ngds-hwcard[data-node]");
    if (card?.dataset.node) remember({ returnTo: card.dataset.node });
  };

  /** Gallery ⇄ List: same cards, same order; a short shared-element transition where motion is welcome. */
  const switchLayout = (next: HardwareLayout) => {
    if (next === layout) return;
    writeLayout(next);
    const root = rootRef.current;
    const anchor = root ? scrollAnchor(root) : null;
    const apply = () => {
      flushSync(() => setLayoutState(next));
      if (!root || !anchor) return;
      const el = root.querySelector<HTMLElement>(`.ngds-hwcard[data-node="${anchor.id}"]`);
      if (el) window.scrollBy(0, el.getBoundingClientRect().top - anchor.top);
    };
    if (!root || reducedMotion || !("startViewTransition" in document)) {
      apply();
      return;
    }
    // Bounded: only cards on screen take part, never the whole fleet.
    const named = new Set<HTMLElement>();
    const name = () => visibleCards(root).forEach((el) => { el.style.setProperty("view-transition-name", `hw-${el.dataset.node}`); named.add(el); });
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

  const answer = m.fleet.last;
  const response: FleetResponse | null = answer?.response ?? null;
  const historical = !!answer && m.fleet.status === "failed";
  const runtime = useMemo(() => runtimeOf(workshopScenario(m.scenario).seed), [m.scenario]);
  const arrangement = useMemo(
    () => (response
      ? arrange(response.items, view, { state, world, generatedAt: response.generated_at, firmwareOf: (id) => (answer?.running && id in answer.running ? answer.running[id] : runtime.get(id)?.firmwareVersion ?? null) }, snapshot)
      : null),
    [response, view, snapshot, state, world, runtime, answer],
  );

  const chooseGroup = (groupBy: GroupBy) => {
    if (groupBy === "technical" && response) {
      const snap = technicalSnapshot(response.items);
      remember({ snapshot: snap });
      setSnapshot(snap);
    }
    setView({ ...view, groupBy });
  };
  const regroup = () => {
    if (!response) return;
    const snap = technicalSnapshot(response.items);
    remember({ snapshot: snap });
    setSnapshot(snap);
  };

  // The one Hardware header (P4.2-OE2), shared with the Firmware view.
  const head = (counts?: FleetResponse["counts"]) => (
    <>
    <HardwareHeader
      view="nodes"
      counts={counts}
      historical={historical}
      attention={{ view: "nodes", pressed: attention, onToggle: () => setAttention(!attention) }}
      addNode={args.addNode}
    />
    {m.removal?.phase === "removed" && <p role="status">{m.removal.name} was removed from this hub.</p>}
    </>
  );

  /* ---------- No answer yet ---------- */
  if (!response) {
    const failed = m.fleet.status === "failed";
    return (
      <div className="ref-workspace ref-workshop" data-workshop="no-answer" ref={rootRef}>
        {head()}
        {failed
          ? m.fleet.failure === "unreachable"
            ? <StateNotice kind="unavailable" title="Hub unavailable">Your hub isn't answering, and this browser has no earlier list. Nothing about your hardware is shown until it answers again.</StateNotice>
            : <StateNotice kind="error" title="Couldn't load your hardware" action={<Button onClick={() => manageHub.request(attention)}>Try again</Button>}>Your hub answered with an error. Nothing was changed.</StateNotice>
          : <LoadingCards layout={layout} />}
      </div>
    );
  }

  const counts = response.counts;
  const emptyHub = counts.setup === 0 && counts.operational === 0;
  const searching = view.search.trim().length > 0;
  const setupCards = arrangement!.setup;
  const shownOperational = arrangement!.groups.reduce((n, g) => n + g.cards.length, 0);

  /* ---------- Empty hub: one calm invitation ---------- */
  if (emptyHub) {
    return (
      <div className="ref-workspace ref-workshop" data-workshop="empty" ref={rootRef}>
        {head()}
        <Notices response={response} historical={historical} failure={m.fleet.failure} gaps={answer!.gaps} onRetry={() => manageHub.request(attention)} />
        <section className="ref-workshop__invite" aria-labelledby="hw-invite-title" data-empty-hub>
          <div className="ref-workshop__invite-art"><SchematicArt art="node" decorative /></div>
          <h2 id="hw-invite-title" className="ref-section__title">Add your first node</h2>
          <p className="ngds-helper">A node is a small board that measures your Garden. NodeGarden helps you pick it, wire it and set it up.</p>
          <Button variant="primary" icon={<Plus aria-hidden="true" />} onClick={args.addNode}>Add node</Button>
        </section>
      </div>
    );
  }

  const groupLabel = GROUP_OPTIONS.find((o) => o.value === view.groupBy)!.label;
  const chips: Array<{ id: string; label: string; clear: () => void }> = [
    ...(attention ? [{ id: "attention", label: "Needs attention", clear: () => setAttention(false) }] : []),
    ...(view.groupBy !== "none" ? [{ id: "group", label: `Grouped by ${groupLabel.toLowerCase()}`, clear: () => setView({ ...view, groupBy: "none" }) }] : []),
    ...(view.sortBy !== "name" ? [{ id: "sort", label: "Sorted by placement", clear: () => setView({ ...view, sortBy: "name" }) }] : []),
  ];

  return (
    <div
      className="ref-workspace ref-workshop"
      data-workshop="list"
      data-layout={layout}
      data-historical={historical || undefined}
      onClickCapture={rememberCard}
      ref={rootRef}
    >
      {head(counts)}
      <Notices response={response} historical={historical} failure={m.fleet.failure} gaps={answer!.gaps} onRetry={() => manageHub.request(attention)} />

      <HardwareToolbar
        label="Find nodes"
        placeholder="Find a node"
        search={{ value: view.search, onChange: (e) => setView({ ...view, search: e.target.value }) }}
        action={(
          <button
            type="button"
            className="ref-hwfilter"
            aria-expanded={filtersOpen}
            aria-controls="hw-filters"
            data-active={chips.length > 0 || undefined}
            onClick={() => setFiltersOpen(!filtersOpen)}
          >
            <ListFilter aria-hidden="true" />
            <span className="ngds-sr-only">Filter and arrange{chips.length > 0 ? `, ${chips.length} active` : ""}</span>
            {chips.length > 0 && <span className="ref-hwfilter__badge" aria-hidden="true">{chips.length}</span>}
          </button>
        )}
      >
        {filtersOpen && (
          <div id="hw-filters" className="ref-hwfilters" role="group" aria-label="Filter and arrange">
            <SelectField label="Group" value={view.groupBy} onChange={(e) => chooseGroup(e.target.value as GroupBy)} options={GROUP_OPTIONS} />
            <SelectField label="Sort" value={view.sortBy} onChange={(e) => setView({ ...view, sortBy: e.target.value as SortBy })} options={SORT_OPTIONS} />
            <Checkbox
              label={`Only nodes that need technical attention${counts.needs_attention ? ` (${counts.needs_attention})` : ""}`}
              checked={attention}
              onChange={(e) => setAttention(e.target.checked)}
            />
            <div className="ref-hwfilters__actions">
              {chips.length > 0 && <Button onClick={() => { setAttention(false); setView({ ...view, groupBy: "none", sortBy: "name" }); }}>Reset</Button>}
              <Button variant="secondary" onClick={() => setFiltersOpen(false)}>Done</Button>
            </div>
          </div>
        )}
        {chips.length > 0 && (
          <ul className="ref-hwchips" aria-label="Active filters">
            {chips.map((c) => (
              <li key={c.id}>
                <button type="button" className="ref-hwchip" data-chip={c.id} onClick={c.clear} aria-label={`Remove: ${c.label}`}>
                  {c.label}<X aria-hidden="true" />
                </button>
              </li>
            ))}
          </ul>
        )}
      </HardwareToolbar>

      {m.fleet.status === "pending" && <p className="ngds-helper" role="status">Updating from your hub…</p>}

      {searching && setupCards.length + shownOperational === 0 && (
        <StateNotice kind="empty" title={`No nodes match “${view.search.trim()}”`} live={false} action={<Button onClick={() => setView({ ...view, search: "" })}>Clear search</Button>}>
          Search looks at node names, Gardens and Systems.
        </StateNotice>
      )}

      {setupCards.length > 0 && <SetupContinuation cards={setupCards} historical={historical} onContinue={args.continueSetup} />}

      <section className="ref-section ref-workshop__section" aria-labelledby="hw-nodes-title" data-section="operational">
        <div className="ref-workshop__nodeshead">
          <h2 id="hw-nodes-title" className="ref-section__title">Your nodes</h2>
          {counts.operational > 0 && (
            <div className="ref-viewswitch" role="group" aria-label="Layout">
              <button type="button" aria-pressed={layout === "gallery"} aria-label="Gallery view" data-layout-choice="gallery" onClick={() => switchLayout("gallery")}><LayoutGrid aria-hidden="true" /></button>
              <button type="button" aria-pressed={layout === "list"} aria-label="List view" data-layout-choice="list" onClick={() => switchLayout("list")}><List aria-hidden="true" /></button>
            </div>
          )}
        </div>
        {arrangement!.moved.length > 0 && (
          <StateNotice kind="info" title={`${plural(arrangement!.moved.length, "node", "nodes")} changed technical status`} action={<Button onClick={regroup}>Regroup</Button>}>
            {arrangement!.moved.length === 1 ? "It stays" : "They stay"} where you saw {arrangement!.moved.length === 1 ? "it" : "them"} until you regroup. The card already shows the current status.
          </StateNotice>
        )}
        {attention && shownOperational === 0 && !searching && (
          <StateNotice kind="empty" title="No nodes need technical attention" live={false} action={<Button onClick={() => setAttention(false)}>Show all nodes</Button>}>
            This filter is your hub's own: it lists nodes with a technical problem worth acting on.
          </StateNotice>
        )}
        {counts.operational === 0 && !attention && (
          <div className="ref-workshop__setup-only" data-setup-only>
            <p className="ngds-helper">No node is set up yet.</p>
            <Button variant="secondary" icon={<Plus aria-hidden="true" />} onClick={args.addNode}>Add node</Button>
          </div>
        )}
        {arrangement!.groups.map((g) => (
          g.label
            ? (
                <section key={g.id} className="ref-workshop__group" aria-labelledby={`hw-${g.id}`} data-group={g.id}>
                  <h3 id={`hw-${g.id}`} className="ref-workshop__group-title">{g.label} <span className="ngds-helper">{g.cards.length}</span></h3>
                  <CardGrid cards={g.cards} level={4} layout={layout} historical={historical} />
                </section>
              )
            : <CardGrid key={g.id} cards={g.cards} level={3} layout={layout} historical={historical} />
        ))}
        {searching && shownOperational > 0 && <p className="ngds-helper">Showing {shownOperational} of {arrangement!.total} nodes.</p>}
      </section>
    </div>
  );
}

function CardGrid({ cards, level, layout, historical }: { cards: readonly WorkshopCard[]; level: 3 | 4; layout: HardwareLayout; historical: boolean }) {
  return (
    <ul className="ref-workshop__grid" data-layout={layout} role="list">
      {cards.map((c) => (
        <li key={c.id}>
          <HardwareCard
            card={{
              id: c.id,
              name: c.name,
              nameMono: c.unnamed,
              art: c.art,
              garden: c.garden,
              place: c.place,
              status: historical ? historicalStatus(c.status) : c.status,
              firmware: c.firmware,
              power: c.power,
              contact: c.contact,
              model: c.board,
            }}
            href={c.action.kind === "continue" ? "#/hardware" : c.action.href}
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
function SetupContinuation({ cards, historical, onContinue }: { cards: readonly WorkshopCard[]; historical: boolean; onContinue: (nodeId: string) => void }) {
  return (
    <div className="ref-continue-stack" data-section="setup">
      {SETUP_ORDER.map((kind) => {
        const of = cards.filter((c) => c.setupKind === kind);
        return of.length ? <ContinuationPanel key={kind} kind={kind} cards={of} historical={historical} onContinue={onContinue} /> : null;
      })}
    </div>
  );
}

function ContinuationPanel({ kind, cards, historical, onContinue }: { kind: SetupKind; cards: readonly WorkshopCard[]; historical: boolean; onContinue: (nodeId: string) => void }) {
  const titleId = `hw-continue-${kind}`;
  const copy = continuationCopy(kind, cards, historical);
  return (
    <section className="ref-continue" data-kind={kind} data-historical={historical || undefined} aria-labelledby={titleId}>
      <div className="ref-continue__body">
        {kind === "pending" && !historical && <Plug aria-hidden="true" className="ref-continue__icon" />}
        <div className="ref-continue__text">
          <h2 id={titleId} className="ref-continue__title">{copy.title}</h2>
          <p className="ref-continue__lead">{copy.lead}</p>
        </div>
      </div>
      <ul className="ref-continue__nodes" role="list">
        {cards.map((c) => {
          const status = historical ? historicalStatus(c.status) : c.status;
          return (
            <li key={c.id} className="ref-continue__node" data-node={c.id}>
              <span className="ref-continue__art"><HardwareStatusAnchor art={c.art} status={status} historical={historical} /></span>
              <span className="ref-continue__who">
                <span className={c.unnamed ? "ref-continue__name ngds-hwcard__mono" : "ref-continue__name"}>{c.name}</span>
                <span className="ref-continue__stage" data-tone={status.tone}>{status.text} · {c.contact}</span>
              </span>
              <ContinueAction card={c} onContinue={onContinue} />
            </li>
          );
        })}
      </ul>
    </section>
  );
}

function ContinueAction({ card, onContinue }: { card: WorkshopCard; onContinue: (nodeId: string) => void }) {
  const label = card.action.kind === "open" ? "Open" : card.action.label;
  const named = <><span aria-hidden="true">{label}</span><span className="ngds-sr-only">{label}: {card.name}</span></>;
  if (card.action.kind === "continue") {
    const nodeId = card.action.nodeId;
    return <button type="button" className="ref-continue__action" onClick={() => onContinue(nodeId)}>{named}<ChevronRight aria-hidden="true" /></button>;
  }
  return <a className="ref-continue__action" href={card.action.href}>{named}<ChevronRight aria-hidden="true" /></a>;
}

/* ---------- Supporting pieces ---------- */

/** Cards on screen now (the transition is bounded to them). */
function visibleCards(root: HTMLElement): HTMLElement[] {
  const height = window.innerHeight;
  return [...root.querySelectorAll<HTMLElement>(".ngds-hwcard[data-node]")].filter((el) => {
    const r = el.getBoundingClientRect();
    return r.bottom > 0 && r.top < height;
  });
}

/** The card to keep in place across a layout switch: the focused one, else the first fully in view. */
function scrollAnchor(root: HTMLElement): { id: string; top: number } | null {
  const visible = visibleCards(root);
  const focused = (document.activeElement as HTMLElement | null)?.closest<HTMLElement>(".ngds-hwcard[data-node]");
  const el = (focused && visible.includes(focused) ? focused : null) ?? visible.find((e) => e.getBoundingClientRect().top >= 0) ?? visible[0];
  return el?.dataset.node ? { id: el.dataset.node, top: el.getBoundingClientRect().top } : null;
}

/** Loading: the page's frame and neutral placeholders; no invented rows, names or counts. */
function LoadingCards({ layout }: { layout: HardwareLayout }) {
  return (
    <div className="ref-workshop__loading" data-loading>
      <StateNotice kind="loading" title="Asking your hub for its hardware…" />
      <ul className="ref-workshop__grid ref-workshop__skeleton" data-layout={layout} aria-hidden="true">
        {[0, 1, 2, 3].map((i) => <li key={i}><span className="ref-skeleton" /></li>)}
      </ul>
    </div>
  );
}

function Notices({ response, historical, failure, gaps, onRetry }: { response: FleetResponse; historical: boolean; failure: "unreachable" | "server_error" | null; gaps: readonly string[]; onRetry: () => void }) {
  const at = clockAt(response.generated_at);
  const out: ReactNode[] = [];
  if (historical && failure === "unreachable") {
    out.push(
      <StateNotice key="hub" kind="unavailable" title="Hub unavailable · showing the last list">
        This is what your hub reported at {at}. Nothing here is current until it answers again.
      </StateNotice>,
    );
  } else if (historical) {
    out.push(
      <StateNotice key="err" kind="error" title="Couldn't refresh your hardware" action={<Button onClick={onRetry}>Try again</Button>}>
        Showing what your hub reported at {at}. Nothing was changed.
      </StateNotice>,
    );
  }
  if (response.evidence.measurements === "unavailable") {
    out.push(
      <StateNotice key="partial" kind="partial" title="Readings can't be checked right now" live={false}>
        Your hub can't reach its reading store. Connection, power, configuration and firmware facts are current; nodes that should report readings show “Assessment unavailable”.
      </StateNotice>,
    );
  }
  if (response.evidence.firmware_artifact === "absent") {
    out.push(<p key="fw" className="ngds-helper" data-firmware-absent>Your hub has no firmware file, so firmware isn't compared.</p>);
  }
  if (gaps.length > 0) {
    out.push(
      <StateNotice key="gaps" kind="info" title="Reference limitation" live={false}>
        The fixture hub has no recorded Fleet answer for {gaps.join(", ")} in its current state, so {gaps.length === 1 ? "it isn't" : "they aren't"} listed.
      </StateNotice>,
    );
  }
  return out.length ? <div className="ref-stack-tight">{out}</div> : null;
}

function clockAt(iso: string): string {
  const t = new Date(iso);
  return `${String(t.getUTCHours()).padStart(2, "0")}:${String(t.getUTCMinutes()).padStart(2, "0")} UTC`;
}
