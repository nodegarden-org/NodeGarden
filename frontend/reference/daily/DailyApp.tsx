/**
 * P2 connected Daily Experience (A5 reference). One application: open
 * AppShell, Living Welcome, Garden → optional System → Node with Living
 * Instruments, Focus/Compare, the global Attention Panel and Living
 * Circuit, over the deterministic fixture world. No hub connection, no
 * device command, no configuration write.
 *
 * P3 extends the same entry: `?journey=first` runs the first experience
 * (../first/FirstExperience.tsx), which renders these same daily pages for
 * the isolated demo and for the installation it sets up. Without the
 * parameter the P2 reference is unchanged.
 *
 * P4 extends it once more: `?journey=manage` runs the management
 * reference (../manage/ManageExperience.tsx) on the P3 installation, with
 * Hardware as a real destination. P2 and `?journey=first` are unchanged.
 */
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { BookOpen, Cpu, House, Settings } from "lucide-react";
import { FirstExperience } from "../first/FirstExperience";
import { AttentionContext, useAttentionPanel } from "./useAttentionPanel";
import { ManageExperience } from "../manage/ManageExperience";
import {
  AppShell,
  ArrivalOverlay,
  AttentionPanel,
  DesignSystemRoot,
  SpatialLayout,
  UtilityCapsule,
  showcaseOrder,
  useDsEnvironment,
  useShowcase,
  useSwipe,
  type AttentionItemPresentation,
  type BoardView,
  type CapsuleMode,
  type DockItem,
  type DsTheme,
} from "../../src/design-system";
import { ReferenceBand } from "./ReferenceBand";
import {
  GardenAnchor,
  GardenBoardView,
  HomeBoard,
  NodeAnchor,
  NodeBoardView,
  NotFoundBoard,
  PAGE_TITLE_ID,
  SystemAnchor,
  SystemBoardView,
  type BoardBinding,
  type TabBinding,
} from "./pages";
import { parseHash, replaceQuery, useHash, type Location } from "./router";
import { buildWorld, gardenOf, WORLD_SCENARIOS, type GardenRecord, type NodeRecord, type World, type WorldScenarioId } from "./world";
import "./daily.css";

/* ---------------- Reference parameters (URL search, not product state) ---------------- */

export type ReferenceParams = {
  scenario: WorldScenarioId;
  theme: DsTheme;
  reduceMotion: boolean;
  autoplay: boolean;
  /** P3: `first` runs the first experience on the same entry; P4: `manage` the management reference. */
  journey: "daily" | "first" | "manage";
};

function readParams(): ReferenceParams {
  const p = new URLSearchParams(window.location.search);
  const scenario = WORLD_SCENARIOS.find((s) => s.id === p.get("scenario"))?.id ?? "attention";
  const osDark = !!window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
  const theme = p.get("theme") === "dark" || p.get("theme") === "light" ? (p.get("theme") as DsTheme) : osDark ? "dark" : "light";
  return { scenario, theme, reduceMotion: p.get("motion") === "reduce", autoplay: p.get("autoplay") !== "off", journey: p.get("journey") === "first" ? "first" : p.get("journey") === "manage" ? "manage" : "daily" };
}

/** Writes the known parameters; P3 journey parameters it does not own are kept. */
function writeParams(params: ReferenceParams) {
  const p = new URLSearchParams(window.location.search);
  const set = (key: string, value: string | null) => (value === null ? p.delete(key) : p.set(key, value));
  set("journey", params.journey === "daily" ? null : params.journey);
  set("scenario", params.scenario !== "attention" ? params.scenario : null);
  if (params.journey !== "manage") set("theme", params.theme);
  set("motion", params.reduceMotion ? "reduce" : null);
  set("autoplay", params.autoplay ? null : "off");
  window.history.replaceState(window.history.state, "", `${window.location.pathname}?${p}${window.location.hash}`);
}

export function DailyApp() {
  const [params, setParams] = useState<ReferenceParams>(readParams);
  useEffect(() => writeParams(params), [params]);
  const world = useMemo(() => buildWorld(params.scenario), [params.scenario]);
  if (params.journey === "manage") return <ManageExperience params={params} setParams={setParams} />;
  return (
    <DesignSystemRoot theme={params.theme} forceReducedMotion={params.reduceMotion} className="ref-daily">
      {params.journey === "first"
        ? <FirstExperience params={params} setParams={setParams} />
        : <Experience world={world} params={params} setParams={setParams} />}
    </DesignSystemRoot>
  );
}

/**
 * P3 hooks into the same experience, all optional (absent in P2): a
 * replacement reference band, a capsule context indicator (Demo mode),
 * board leads per object, genuine receipts from fixture events, and the
 * instance name shown in the capsule.
 */
/**
 * Arrival for this mount (owner revision P3-OE1): the overlay plays only
 * when the mount opens on Home. `false` means the visit already arrived
 * (no replay). `onEntered` runs once on mount, whatever the route, so the
 * caller can remember that this context has been entered.
 */
export type ArrivalRequest = { message: string; onEntered?: () => void };
/** Arrival copy (owner revision P3-OE1). The P2 daily reference is a returning visit. */
export const ARRIVAL_DEFAULT_MESSAGE = "Welcome back.";
export const ARRIVAL_FIRST_MESSAGE = "Good to have you here.";

export type ExperienceExtensions = {
  attention?: { summary: World["attentionSummary"]; panel: ReactNode };
  configurationFor?: (node: NodeRecord) => ReactNode;
  arrival?: ArrivalRequest | false;
  banner?: ReactNode;
  mode?: CapsuleMode;
  hubName?: string;
  leadFor?: (target: { garden?: GardenRecord; node?: NodeRecord; systemId?: string }) => ReactNode;
  /** Receipt sequence per node from genuine fixture data events. */
  receipts?: Readonly<Record<string, number>>;
  /** P3-OE5: where the dock's Hardware entry leads (the installation's node setup). Absent: unavailable, as in P2. */
  hardwareHref?: string;
  journalHref?: string;
  settingsHref?: string;
  episode?: import("./pages").EpisodeFocus;
  journalAction?: (world: World, type: "garden" | "system" | "node", id: string) => ReactNode;
  /**
   * P4: a management destination for the current location (Hardware
   * Workshop), rendered in this shell without a hero, or null. `dock`
   * names the destination that is current. Absent in P2 and P3.
   */
  page?: (location: Location) => { content: ReactNode; dock: "hardware" | "journal" | "settings" } | null;
  /** P4: wording for dock destinations this reference does not have yet. */
  unavailableNote?: string;
};

/* ---------------- The experience ---------------- */

type ScrollMemory = Map<string, { board: number; page: number }>;

export function Experience({ world, params, setParams, ext = {} }: { world: World; params: ReferenceParams; setParams: (p: ReferenceParams) => void; ext?: ExperienceExtensions }) {
  const { reducedMotion } = useDsEnvironment();
  const location = parseHash(useHash());
  const { route, query, path } = location;
  const extPage = ext.page?.(location) ?? null;

  /*
   * Home selection: kept across detail views and back to Home (UX W01.2).
   * It is Home's own state and only changes on Home (dots, showcase).
   * Visiting another Garden, e.g. through cross-Garden attention evidence,
   * does not reselect: Home returns to the Garden the user left it on.
   */
  const [selectedId, setSelectedId] = useState<string>(() => showcaseOrder(world.gardens)[0]?.id ?? "");
  const selected = gardenOf(world, selectedId) ?? world.gardens[0];

  /*
   * Arrival overlay: only when this mount opens on Home, and never again
   * once the person has left Home (no replay on return, on Garden
   * switching or on internal navigation). It replaces the P2 inline
   * greeting; Home itself renders underneath from the first frame.
   */
  const [arrival, setArrival] = useState(() => ext.arrival !== false && parseHash(window.location.hash).route.page === "home");
  const [arrivalMessage] = useState(() => (ext.arrival && ext.arrival.message) || ARRIVAL_DEFAULT_MESSAGE);
  const entered = useRef(ext.arrival ? ext.arrival.onEntered : undefined);
  useEffect(() => {
    entered.current?.();
  }, []);
  /* Direction of the last showcase change, for the horizontal transition on Home. */
  const [slide, setSlide] = useState<"next" | "prev" | undefined>(undefined);

  /* Attention Panel: global, non-modal, never mutates an episode. */
  const { panelOpen, bellRef, panelHeadingRef, openPanel, closePanel, setPanelOpen } = useAttentionPanel();
  /*
   * Show evidence always closes the panel and lands on the evidence, also
   * when the link targets the route (or only the query) already open, where
   * no route change would close it. Focus moves once the target is rendered.
   */
  const evidenceTarget = useRef<string | null>(null);
  const showEvidence = (item: AttentionItemPresentation) => {
    evidenceTarget.current = item.evidenceHref ?? null;
    setPanelOpen(false);
  };

  /* Overview summary opened into Measurements: where Back should return focus. */
  const overviewReturnRef = useRef<{ path: string; id: string } | null>(null);

  /* Receipts: explicit, simulated events per Node (DS-M01). */
  const [receipts, setReceipts] = useState<Record<string, number>>({});
  const seq = useRef(0);
  const simulateReceipt = useCallback((nodeId: string, count: number) => {
    for (let i = 0; i < count; i += 1) {
      setTimeout(() => {
        seq.current += 1;
        const next = seq.current;
        setReceipts((r) => ({ ...r, [nodeId]: next }));
      }, i * 150);
    }
  }, []);

  /* Board memory: filters per board and scroll per page path (UX N03). */
  const scrollMemory = useRef<ScrollMemory>(new Map());
  const [filterMemory, setFilterMemory] = useState<Record<string, BoardView>>({});
  const boardRef = useRef<HTMLDivElement>(null);

  const tabs: TabBinding = {
    tab: query.tab ?? "overview",
    onTab: (tab) => replaceQuery(path, { ...query, tab: tab === "overview" ? undefined : tab }),
  };
  const board: BoardBinding = {
    view: { ...filterMemory[path], focusId: query.focus, compareId: query.compare },
    onViewChange: (view) => {
      setFilterMemory((m) => ({ ...m, [path]: { quantity: view.quantity, needsAction: view.needsAction } }));
      replaceQuery(path, { tab: query.tab, focus: view.focusId, compare: view.compareId });
    },
  };

  useEffect(() => {
    const board = boardRef.current;
    const save = () => scrollMemory.current.set(path, { board: board?.scrollTop ?? 0, page: window.scrollY });
    board?.addEventListener("scroll", save, { passive: true });
    window.addEventListener("scroll", save, { passive: true });
    return () => {
      board?.removeEventListener("scroll", save);
      window.removeEventListener("scroll", save);
    };
  });

  /* Route change: restore scroll, close the panel, move focus sensibly. */
  const previous = useRef<string | null>(null);
  useLayoutEffect(() => {
    const prev = previous.current;
    previous.current = path;
    if (prev === null || prev === path) return;
    setPanelOpen(false);
    if (prev === "/") {
      // Leaving Home ends the arrival; it is not replayed on return.
      setArrival(false);
      setSlide(undefined);
    }
    overviewReturnRef.current = overviewReturnRef.current?.path === path ? overviewReturnRef.current : null;
    const saved = scrollMemory.current.get(path);
    if (boardRef.current) boardRef.current.scrollTop = saved?.board ?? 0;
    window.scrollTo({ top: saved?.page ?? 0 });
    const main = document.getElementById("ngds-main");
    const active = document.activeElement;
    if (main && active && main.contains(active) && active !== main) return; // e.g. Focus deep link
    // Return to the object we came from (a child card or entry link), never
    // to a breadcrumb: an ancestor link is not where the user was.
    const back = [...(main?.querySelectorAll<HTMLElement>(`.ngds-spatial a[href="#${prev}"]:not([tabindex="-1"])`) ?? [])]
      .find((el) => el.offsetParent !== null && !el.closest(".ngds-crumbs"));
    (back ?? document.getElementById(PAGE_TITLE_ID))?.focus({ preventScroll: true });
  }, [path, setPanelOpen]);

  useLayoutEffect(() => {
    const href = evidenceTarget.current;
    if (!href) return;
    const target = parseHash(href);
    if (target.params.episode && target.params.episode !== location.params.episode) return;
    const arrived = target.path === path && target.query.tab === query.tab
      && target.query.focus === query.focus && target.query.compare === query.compare;
    if (!arrived) return; // navigation still pending
    evidenceTarget.current = null;
    const evidence = [...document.querySelectorAll<HTMLElement>("#ngds-main .ngds-focus")]
      .find((el) => el.dataset.focusId === target.query.focus)
      ?.querySelector<HTMLElement>(".ngds-focus__title");
    const trigger = target.params.episode ? document.querySelector<HTMLElement>("#ngds-main .jn-history") : null;
    if (trigger) {
      trigger.focus({ preventScroll: true });
      trigger.scrollIntoView({ block: "nearest" });
      return;
    }
    (evidence ?? document.getElementById(PAGE_TITLE_ID))?.focus({ preventScroll: true });
    evidence?.closest(".ngds-focus")?.scrollIntoView({ block: "nearest" });
  });

  /*
   * Overview summary → Measurements Focus is a history entry; Back returns
   * to the Overview with focus on the summary the person opened.
   */
  useEffect(() => {
    const onClick = (event: MouseEvent) => {
      const link = (event.target as Element | null)?.closest?.<HTMLElement>("a[data-open-id]");
      if (link?.dataset.openId) overviewReturnRef.current = { path, id: link.dataset.openId };
    };
    document.addEventListener("click", onClick, true);
    return () => document.removeEventListener("click", onClick, true);
  }, [path]);
  useLayoutEffect(() => {
    const back = overviewReturnRef.current;
    if (!back || back.path !== path || query.focus || (query.tab ?? "overview") !== "overview") return;
    overviewReturnRef.current = null;
    [...document.querySelectorAll<HTMLElement>("#ngds-main a[data-open-id]")]
      .find((el) => el.dataset.openId === back.id)?.focus({ preventScroll: false });
  });

  /* Showcase (Home only). */
  const ordered = useMemo(() => showcaseOrder(world.gardens).map((g): string => g.id), [world]);
  const autoAdvance = useCallback((id: string) => {
    setSlide("next");
    setSelectedId(id);
  }, []);
  const showcase = useShowcase({
    orderedIds: ordered,
    selectedId: selected?.id ?? "",
    onSelect: autoAdvance,
    autoplay: params.autoplay && route.page === "home" && !panelOpen,
    reducedMotion,
  });
  // Leaving Home (after having been there) ends the automatic pass; Home
  // keeps its selection and does not restart the showcase on return.
  const { stop: stopShowcase } = showcase;
  const seenHome = useRef(false);
  useEffect(() => {
    if (route.page === "home") seenHome.current = true;
    else if (seenHome.current) stopShowcase();
  }, [route.page, stopShowcase]);
  const focusHeadline = useRef(false);
  /** Manual choice (dot, hint, swipe): stops the automatic pass. */
  const selectGarden = (id: string, moveFocus = false) => {
    if (id === selected.id) return;
    focusHeadline.current = moveFocus;
    showcase.select(id);
    setSlide(ordered.indexOf(id) > ordered.indexOf(selected.id) ? "next" : "prev");
  };
  const swipe = useSwipe((direction) => {
    const next = ordered[ordered.indexOf(selected.id) + (direction === "next" ? 1 : -1)];
    if (next) selectGarden(next);
  }, route.page === "home");
  useLayoutEffect(() => {
    if (!focusHeadline.current) return;
    focusHeadline.current = false;
    document.getElementById(PAGE_TITLE_ID)?.focus();
  });

  /* Compose the route. */
  const historical = world.hub === "unavailable";
  let anchorKey = "none";
  let anchor: ReactNode = null;
  let content: ReactNode;
  let mode: "welcome" | "detail" = "detail";
  const node = route.page === "node" ? world.nodes.get(route.id) : undefined;
  const system = route.page === "system" ? world.systems.get(route.id) : undefined;
  const garden = route.page === "garden" ? gardenOf(world, route.id) : undefined;

  if (route.page === "home") {
    mode = "welcome";
    anchorKey = `garden-${selected.id}`;
    anchor = <GardenAnchor garden={selected} entry historical={historical} />;
    content = <HomeBoard world={world} selected={selected} onSelect={selectGarden} showcase={showcase} slide={slide} />;
  } else if (garden) {
    anchorKey = `garden-${garden.id}`;
    anchor = <GardenAnchor garden={garden} entry={false} historical={historical} />;
    content = <GardenBoardView action={ext.journalAction?.(world, "garden", garden.id)} world={world} garden={garden} tabs={tabs} board={board} lead={ext.leadFor?.({ garden })} />;
  } else if (system) {
    const g = gardenOf(world, system.gardenId)!;
    anchorKey = `system-${system.id}`;
    anchor = <SystemAnchor system={system} garden={g} historical={historical} />;
    content = <SystemBoardView action={ext.journalAction?.(world, "system", system.id)} world={world} system={system} garden={g} tabs={tabs} board={board} lead={ext.leadFor?.({ systemId: system.id, garden: g })} />;
  } else if (node) {
    anchorKey = `node-${node.id}`;
    anchor = <NodeAnchor node={node} managed={!!ext.configurationFor} showBoard={!!ext.configurationFor || tabs.tab === "measurements" || tabs.tab === "configuration"} receiptSeq={ext.receipts?.[node.id] ?? receipts[node.id] ?? 0} historical={historical} />;
    content = <NodeBoardView episode={ext.episode} action={ext.journalAction?.(world, "node", node.hardwareId)} configurationBoard={ext.configurationFor?.(node)} world={world} node={node} tabs={tabs} board={board} lead={ext.leadFor?.({ node })} />;
  } else {
    content = extPage?.content ?? <NotFoundBoard />;
  }

  const onHomeSection = route.page !== "home" && route.page !== "not_found";
  const dock: DockItem[] = [
    { id: "home", label: "Home", icon: <House aria-hidden="true" />, href: "#/", current: route.page === "home", section: onHomeSection },
    ext.journalHref
      ? { id: "journal", label: "Journal", icon: <BookOpen aria-hidden="true" />, href: ext.journalHref }
      : { id: "journal", label: "Journal", icon: <BookOpen aria-hidden="true" />, unavailableNote: "arrives with P4, not in this reference" },
    ext.hardwareHref
      ? { id: "hardware", label: "Hardware", icon: <Cpu aria-hidden="true" />, href: ext.hardwareHref }
      : { id: "hardware", label: "Hardware", icon: <Cpu aria-hidden="true" />, unavailableNote: "arrives with P4, not in this reference" },
    ext.settingsHref
      ? { id: "settings", label: "Settings", icon: <Settings aria-hidden="true" />, href: ext.settingsHref, dividerBefore: true }
      : { id: "settings", label: "Settings", icon: <Settings aria-hidden="true" />, unavailableNote: "arrives with P4, not in this reference", dividerBefore: true },
  ];
  // P4: the management destination is current; deferred destinations keep their own wording.
  const dockItems = !ext.page && !ext.unavailableNote ? dock : dock.map((d) => ({
    ...d,
    current: extPage ? d.id === extPage.dock : d.current,
    section: extPage ? false : d.section,
    unavailableNote: d.unavailableNote && ext.unavailableNote ? ext.unavailableNote : d.unavailableNote,
  }));

  return (
    <>
      <AppShell
        brandHref="#/"
        dock={dockItems}
        banner={ext.banner ?? (
          <ReferenceBand
            params={params}
            setParams={setParams}
            node={node}
            hub={world.hub}
            onReceipt={simulateReceipt}
            lastReceipt={node ? receipts[node.id] ?? 0 : 0}
          />
        )}
        utility={(
          <UtilityCapsule
            ref={bellRef}
            hub={world.hub}
            hubName={ext.hubName ?? "nodegarden.local"}
            attention={ext.attention?.summary ?? world.attentionSummary}
            mode={ext.mode}
            panelId="attention-panel"
            panelOpen={panelOpen}
            onBell={() => (panelOpen ? closePanel() : openPanel())}
            theme={params.theme}
            onTheme={() => setParams({ ...params, theme: params.theme === "light" ? "dark" : "light" })}
          />
        )}
        overlay={ext.attention ? (
          <AttentionContext.Provider value={{ open: panelOpen, headingRef: panelHeadingRef, bellRef, onClose: closePanel,
            onEvidence: href => { evidenceTarget.current = href; setPanelOpen(false); } }}>
            {ext.attention.panel}
          </AttentionContext.Provider>
        ) : (
          <AttentionPanel
            id="attention-panel"
            open={panelOpen}
            hub={world.hub}
            items={world.attention}
            coverage={world.coverage}
            onClose={closePanel}
            onEvidence={showEvidence}
            headingRef={panelHeadingRef}
            footer={(
              <p className="ngds-helper">
                Alert history in the Journal and delivery settings arrive with P4. This reference has no alert service: nothing here is acknowledged, snoozed or resolved.
              </p>
            )}
          />
        )}
      >
        {route.page === "not_found" ? content : (
          <SpatialLayout
            anchorKey={anchorKey}
            anchor={anchor}
            mode={mode}
            boardRef={boardRef}
            slide={route.page === "home" ? slide : undefined}
            {...(route.page === "home" ? { ...showcase.pauseHandlers, ...swipe } : {})}
          >
            {content}
          </SpatialLayout>
        )}
      </AppShell>
      {arrival && <ArrivalOverlay message={arrivalMessage} onDone={() => setArrival(false)} />}
    </>
  );
}
