/**
 * P3 First Experience (A5 reference), on the same connected entry as the
 * P2 Daily Experience (`daily.html?journey=first`).
 *
 *   Living Bootstrap → Welcome → Explore (isolated demo) or Start growing
 *   → hardware entry and discovery → Meet your node → Select & Resolve or
 *   camera setup → Guided Wiring → Review → Unified Living Apply → handoff
 *   into the P2 daily pages → genuine first-data reward.
 *
 * Two contexts never mix: the demo renders the frozen P2 fixture world
 * (`?ctx=demo`); the installation renders what the fixture hub (./hub.ts)
 * holds. Both use the same P2 Experience, shell and pages. Setup routes
 * need an explicit exit from the demo first (a direct link or browser
 * navigation included), and the fixture hub itself refuses every
 * installation change while the context is the demo.
 *
 * Reference only: no API, MQTT, USB, Web Serial, flash tool, persistent
 * storage or device command. Fixture time is compressed: the hub answers
 * every PACE_MS instead of on its real schedule.
 *
 * P4 (`manage`, ../manage/ManageExperience.tsx): the management reference
 * runs this same installation context, setup flow and daily pages with an
 * explicit seed and its own destinations. Without it P3 is unchanged.
 */
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { BookOpen, Cpu, House, Settings } from "lucide-react";
import { AppShell, ButtonLink, StateNotice, UtilityCapsule, buttonClass, type CapsuleMode, type DockItem } from "../../src/design-system";
import { useAttentionPanel, AttentionContext } from "../daily/useAttentionPanel";
import { ARRIVAL_DEFAULT_MESSAGE, ARRIVAL_FIRST_MESSAGE, Experience, type ExperienceExtensions, type ReferenceParams } from "../daily/DailyApp";
import { beforeRouteChange, parseHash, subscribeRoute, useHash, type Location } from "../daily/router";
import { buildWorld, type GardenRecord, type NodeRecord, type World } from "../daily/world";
import { FirstBand, type BandVariant } from "./FirstBand";
import { readFirstParams, writeFirstParams, type FirstParams } from "./params";
import { buildInstallWorld, nodeRouteId } from "./fixtures/installWorld";
import { hub, useHub, type HubSeed, type HubState } from "./hub";
import { attribute, evidenceOf, newSession, observe, rewardId, type Reward, type RewardSession } from "./model/firstData";
import { RewardNotification } from "./screens/Reward";
import type { OperationRead } from "./fixtures/apply";
import { newDraft, PACE_MS, withNode, type Draft } from "./session";
import { BootstrapScreen } from "./screens/Bootstrap";
import { WelcomeScreen } from "./screens/Welcome";
import { GardenFirstScreen, StartScreen } from "./screens/Start";
import { DiscoverScreen } from "./screens/Discover";
import { MeetScreen } from "./screens/Meet";
import { SelectResolveScreen } from "./screens/SelectResolve";
import { CameraScreen } from "./screens/Camera";
import { CameraViewScreen } from "./screens/CameraView";
import { StoredWiring, WiringScreen } from "./screens/Wiring";
import { ReviewScreen } from "./screens/Review";
import { ApplyScreen, type ApplyCache } from "./screens/Apply";
import { EditIdentity } from "./screens/EditIdentity";
import { configurationHref, sameHardware } from "./model/edit";
import { guardStep } from "./model/guard";
import "./first.css";
import { go } from "./nav";

/** What a P4 destination receives: the hub state, the daily projection and the two setup entries. */
export type ManagePageArgs = {
  location: Location;
  state: HubState;
  world: World;
  /** Continue the setup of a node the hub already knows (P3 Meet, same draft rules). */
  continueSetup: (nodeId: string) => void;
  /** A new setup from the P3 Hardware Entry. */
  addNode: () => void;
  /**
   * One token per page load ("Simulate reload" makes a new one): what a
   * page keeps only in memory is keyed by it, so it is lost on reload the
   * way a real browser loses it.
   */
  browserSession: object;
};

/**
 * P4 extension (`?journey=manage`). Optional: P3 passes none.
 * `seedKey` names the seed; a new key is a new fixture hub.
 */
export type FirstExtension = {
  attention?: (args: Pick<ManagePageArgs, "world" | "state">) => ExperienceExtensions["attention"];
  episode?: (args: Pick<ManagePageArgs, "world" | "state" | "location">) => ExperienceExtensions["episode"];
  journalAction?: ExperienceExtensions["journalAction"];
  demoJournal?: (world: World) => ReactNode;
  guided?: (location: Location) => ReactNode;
  configurationFor?: (node: NodeRecord, start: (draft: Draft) => void) => ReactNode;
  seedKey: string;
  seed: HubSeed;
  /** Runs after each new fixture hub, e.g. a setup another session already sent. */
  prepare?: () => void;
  band: BandVariant;
  /** The daily projection with the hub's runtime facts. */
  world?: (world: World, state: HubState) => World;
  page: (args: ManagePageArgs) => ReturnType<NonNullable<ExperienceExtensions["page"]>>;
  hardwareHref: string;
  unavailableNote: string;
};

export function FirstExperience({ params, setParams, manage }: { params: ReferenceParams; setParams: (p: ReferenceParams) => void; manage?: FirstExtension }) {
  const [first, setFirst] = useState<FirstParams>(readFirstParams);
  // Same-document history can restore an earlier demo URL. Only a
  // deliberate exit can turn an active demo into an installation.
  useLayoutEffect(() => {
    const restore = () => {
      const params = readFirstParams();
      if (params.context === first.context) return;
      if (params.context === "demo") {
        hub.setContext("demo");
        setFirst(current => ({ ...current, context: "demo", demoScenario: params.demoScenario }));
      } else if (first.context === "demo") {
        writeFirstParams(first);
      }
    };
    return subscribeRoute(restore);
  }, [first]);
  const [sessionKey, setSessionKey] = useState(0);
  /** What a browser cache would still hold across a reload (operation reads only). */
  const [carried, setCarried] = useState<ApplyCache>({});

  // One fixture hub per scenario set; a new set is a new hub. The first
  // reset runs in the initializer, before anything subscribes.
  const hubKey = `${first.hardware}|${first.installation}${manage ? `|${manage.seedKey}` : ""}`;
  const [initialKey] = useState(() => {
    hub.reset({ hardware: first.hardware, apply: first.apply, installation: first.installation, camera: first.camera, seed: manage?.seed });
    hub.setContext(first.context);
    manage?.prepare?.();
    return hubKey;
  });
  const resetFor = useRef(initialKey);
  useLayoutEffect(() => {
    if (resetFor.current === hubKey) return;
    resetFor.current = hubKey;
    hub.reset({ hardware: first.hardware, apply: first.apply, installation: first.installation, camera: first.camera, seed: manage?.seed });
    hub.setContext(first.context);
    manage?.prepare?.();
    // first.camera is applied without a new hub (below); it is read here only for the new hub.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [hubKey, first.hardware, first.apply, first.installation]);
  useEffect(() => hub.setApplyScenario(first.apply), [first.apply]);
  useEffect(() => hub.setCameraScenario(first.camera), [first.camera]);
  // The adapter boundary knows the context too: in the demo it refuses installation changes.
  useLayoutEffect(() => hub.setContext(first.context), [first.context, hubKey]);
  useLayoutEffect(() => writeFirstParams(first), [first]);

  // The hub progresses on its own, whatever page is open (leave and resume).
  const state = useHub();
  useEffect(() => {
    if (first.pace !== "auto") return;
    const timer = setInterval(() => {
      for (const id of Object.keys(hub.get().operations)) hub.advance(id);
      hub.tick();
    }, PACE_MS);
    return () => clearInterval(timer);
  }, [first.pace]);

  const simulateReload = useCallback((cache: ApplyCache) => {
    setCarried(cache);
    setSessionKey((k) => k + 1);
  }, []);

  return (
    <Session
      key={manage ? hubKey + "|" + sessionKey : sessionKey}
      params={params}
      setParams={setParams}
      first={first}
      setFirst={setFirst}
      carried={carried}
      onReload={simulateReload}
      hubSeq={state.events.length}
      reloaded={sessionKey > 0}
      manage={manage}
    />
  );
}

/** Every reconciled sensor reading after `since`, as the latest receipt per node (Living Circuit). */
function receiptsSince(events: HubState["events"], since: number): Record<string, number> {
  const out: Record<string, number> = {};
  for (const ev of events) if (ev.seq > since && ev.type === "sensor_reading" && ev.changedState) out[nodeRouteId(ev.nodeId)] = ev.seq;
  return out;
}

function Session({
  params,
  setParams,
  first,
  setFirst,
  carried,
  onReload,
  hubSeq,
  reloaded,
  manage,
}: {
  params: ReferenceParams;
  setParams: (p: ReferenceParams) => void;
  first: FirstParams;
  setFirst: (p: FirstParams) => void;
  carried: ApplyCache;
  onReload: (cache: ApplyCache) => void;
  hubSeq: number;
  reloaded: boolean;
  manage?: FirstExtension;
}) {
  const state = useHub();
  const location = parseHash(useHash(), { firstJourney: true });
  const { route } = location;
  const [draft, setDraft] = useState<Draft>(() => newDraft());
  const [discard, setDiscard] = useState(false);
  const editing = draft.edit && !draft.submission && route.page === "setup" && !location.params.stored;
  const installed = editing ? state.installation.nodes[draft.edit!.nodeId] : null;
  const dirty = !!installed && (!sameHardware(draft.resolution, installed) || !!draft.review ||
    draft.resolution.selected.some(m => !installed.applied?.expected.some(e => e.measurement === m)) ||
    installed.applied?.expected.some(e => !draft.resolution.selected.includes(e.measurement)));
  const editPath = location.path;
  const discarded = useRef<number | null>(null);
  useEffect(() => {
    if (!dirty) return;
    const leave = (e: BeforeUnloadEvent) => { e.preventDefault(); e.returnValue = true; };
    const back = () => {
      if (discarded.current === draft.id) return;
      if (/^#\/setup\/(measure|wiring|review|apply)(\?|$)/.test(window.location.hash) && !window.location.hash.includes("stored=")) return;
      if (window.confirm("Discard your hardware changes? The applied configuration will stay unchanged.")) {
        discarded.current = draft.id;
        setDraft(newDraft());
      } else window.history.pushState(null, "", "#" + editPath);
    };
    window.addEventListener("beforeunload", leave);
    // Ask before the shared hash subscriber renders the destination and
    // unmounts this guard. Dismissing Back restores the draft route.
    const release = beforeRouteChange(back);
    return () => {
      window.removeEventListener("beforeunload", leave);
      release();
    };
  }, [dirty, editPath, draft.id]);
  const [browserSession] = useState<object>(() => ({}));
  const [applyCache, setApplyCache] = useState<ApplyCache>(() => (reloaded ? Object.fromEntries(Object.entries(carried).map(([k, v]) => [k, { ...v, stale: true }])) : {}));
  const onCache = useCallback((op: string, read: OperationRead) => setApplyCache((c) => (c[op]?.read === read && !c[op].stale ? c : { ...c, [op]: { read, stale: false } })), []);
  /** A reconciled request belongs to the draft that sent it (by key); none found clears it for an explicit new start. */
  const onReconciled = useCallback((key: string, commandId: string | null) => {
    setDraft((d) => (d.submission?.key !== key ? d : { ...d, submission: commandId ? { ...d.submission, commandId } : null }));
  }, [setDraft]);

  /* ---------------- First data: attribution and genuine rewards ---------------- */
  // This session starts at the hub's current event sequence: nothing earlier replays.
  const [startSeq] = useState(hubSeq);
  const rewardSession = useRef<RewardSession | null>(null);
  const [shown, setShown] = useState<Reward | null>(null);
  const receipts = useMemo(() => receiptsSince(state.events, startSeq), [state.events, startSeq]);
  useEffect(() => {
    rewardSession.current ??= newSession(startSeq);
    // Observe the hub as an external store: each change is reconciled against
    // the canonical evidence it carries.
    return hub.subscribe(() => {
      const s = hub.get();
      const up = s.connectivity === "connected";
      const evidence = Object.fromEntries(Object.values(s.installation.nodes).map((n) => [n.nodeId, evidenceOf(n, up)]));
      const { session, rewards: won } = observe(rewardSession.current ?? newSession(startSeq), s.events, evidence);
      rewardSession.current = session;
      if (won.length) setShown(won[won.length - 1]);
    });
  }, [startSeq]);
  // The floating notification owns its timing (screens/Reward.tsx); it clears only the reward it showed.
  const dismissReward = useCallback((id: string) => setShown((r) => (r && rewardId(r) === id ? null : r)), []);

  const handoff = useCallback((nodeId: string) => {
    const node = hub.get().installation.nodes[nodeId];
    if (node) rewardSession.current = attribute(rewardSession.current ?? newSession(startSeq), evidenceOf(node, hub.get().connectivity === "connected"));
  }, [startSeq]);

  // One notification in the same tree position for daily pages and setup, so navigating between them neither restarts nor re-announces it.
  const rewardNotice = <RewardNotification reward={shown} nodeName={shown ? state.installation.nodes[shown.nodeId]?.name ?? null : null} onDismiss={dismissReward} />;

  /* ---------------- Contexts ---------------- */
  const demo = first.context === "demo";
  const demoWorld = useMemo(() => buildWorld(first.demoScenario), [first.demoScenario]);
  const installWorld = useMemo(() => buildInstallWorld(state), [state]);
  // P4: the same projection with the hub's runtime facts (absent in P3).
  const shownWorld = useMemo(() => (manage?.world ? manage.world(installWorld, state) : installWorld), [manage, installWorld, state]);
  const firstRun = state.installation.setupState === "first_run" && state.installation.gardens.length === 0;

  /*
   * Arrival overlay (owner revision P3-OE1), one shared implementation in
   * Experience: once per context in this visit, and only when that context
   * opens on Home. Each explicit demo entry is a new arrival.
   */
  const [arrived, setArrived] = useState<ReadonlySet<"demo" | "install">>(() => new Set());
  /*
   * First entry or returning, from evidence already here only: the hub's
   * own setup state, or this page visit having started on the first-run
   * Welcome (in memory, never stored). The demo is always a first entry.
   */
  const [metFirstRun, setMetFirstRun] = useState(firstRun);
  if (firstRun && !metFirstRun) setMetFirstRun(true);
  const installArrival = state.installation.setupState === "first_run" || metFirstRun ? ARRIVAL_FIRST_MESSAGE : ARRIVAL_DEFAULT_MESSAGE;
  const arrivalFor = (scope: "demo" | "install", message: string) =>
    arrived.has(scope) ? (false as const) : { message, onEntered: () => setArrived((s) => new Set(s).add(scope)) };

  const leaveDemo = () => {
    setFirst({ ...first, context: "install" });
    go(firstRun ? "#/welcome" : "#/");
  };
  const enterDemo = () => {
    setArrived((s) => new Set([...s].filter((x) => x !== "demo")));
    setFirst({ ...first, context: "demo" });
    go("#/");
  };
  const startGrowing = () => {
    setFirst({ ...first, context: "install" });
    setDraft(newDraft());
    go("#/start");
  };

  const band = (
    <FirstBand
      params={params}
      setParams={setParams}
      first={first}
      setFirst={setFirst}
      location={location}
      onReload={() => onReload(applyCache)}
      variant={manage?.band}
      onFresh={() => {
        hub.reset({ hardware: first.hardware, apply: first.apply, installation: first.installation, camera: first.camera, seed: manage?.seed });
        manage?.prepare?.();
        setApplyCache({});
        discarded.current = draft.id;
        setDraft(newDraft());
        go("#/start");
      }}
    />
  );

  /* ---------------- Shellless: Bootstrap and Welcome ---------------- */
  const onTheme = () => setParams({ ...params, theme: params.theme === "light" ? "dark" : "light" });
  // Keyed by scenario: another scenario is a new polling session, never the old verdict.
  if (!demo && route.page === "bootstrap") return <>{band}<BootstrapScreen key={first.bootstrap} scenarioId={first.bootstrap} pace={first.pace} theme={params.theme} onTheme={onTheme} /></>;
  if (!demo && (route.page === "welcome" || (route.page === "home" && firstRun))) {
    return <>{band}<WelcomeScreen hub={state.connectivity} theme={params.theme} onTheme={onTheme} onExplore={enterDemo} onStart={startGrowing} firstRun={firstRun} /></>;
  }
  const attention = !demo ? manage?.attention?.({ state, world: shownWorld }) : undefined;
  const shell = { attention, band, hubState: state.connectivity, theme: params.theme, onTheme, manage: manage ? { hardwareHref: manage.hardwareHref, unavailableNote: manage.unavailableNote } : undefined };

  const guided = !demo && manage?.guided?.(location);
  if (guided) return <SetupShell {...shell}>{guided}</SetupShell>;

  /* ---------------- Demo: the actual P2 daily experience, isolated ---------------- */
  const demoMode: CapsuleMode = {
    label: "Demo",
    description: "Demo mode: example gardens, not your hub",
    content: (
      <div className="ref-demo-mode">
        <p className="ngds-capsule__details-state">You're exploring a demo</p>
        <p className="ngds-helper">Terrace Garden and Backyard Garden are examples with made-up readings and alerts. Nothing here reads from or changes your hub, and none of it moves into your own garden.</p>
        <button type="button" className={buttonClass("primary")} onClick={startGrowing}>Start growing</button>
        <button type="button" className={buttonClass("ghost")} onClick={leaveDemo}>Leave the demo</button>
      </div>
    ),
  };
  const isDaily = route.page === "home" || route.page === "garden" || route.page === "system" || route.page === "node" || route.page === "not_found";
  if (demo && isDaily) {
    const journal = manage?.demoJournal;
    return <Experience key="demo" world={demoWorld} params={params} setParams={setParams} ext={{
      banner: band, mode: demoMode, hubName: "nodegarden.local", arrival: arrivalFor("demo", ARRIVAL_FIRST_MESSAGE),
      journalHref: journal && "#/journal",
      page: loc => journal && loc.path === "/journal" ? { dock: "journal", content: journal(demoWorld) } : null,
    }} />;
  }

  /* ---------------- Demo → setup needs an explicit exit ---------------- */
  const demoSetup = demo && (route.page === "start" || route.page === "start_garden" || route.page === "setup");
  if (demoSetup || (demo && (route.page === "bootstrap" || route.page === "welcome"))) {
    return (
      <SetupShell {...shell}>
        <div className="ref-workspace ref-narrow" data-demo-guard>
          <StateNotice kind="info" title="You're exploring the demo" live={false}>
            {demoSetup ? "Setting up a node changes your own hub, and the demo never does. Leave the demo first; the example gardens stay examples." : "Leave the demo to open your own hub."}
          </StateNotice>
          <div className="ref-actions">
            <button type="button" className={buttonClass("primary")} onClick={() => setFirst({ ...first, context: "install" })}>Leave the demo and continue</button>
            <ButtonLink variant="secondary" href="#/">Back to the demo</ButtonLink>
          </div>
        </div>
      </SetupShell>
    );
  }

  /* ---------------- Installation daily pages ---------------- */
  if (isDaily) {
    if (installWorld.gardens.length === 0 && !(manage && (location.path === "/journal" || /^\/settings(?:\/|$)/.test(location.path)))) {
      return <SetupShell {...shell}><StateNotice kind="empty" title="No gardens yet" live={false}><ButtonLink variant="primary" href="#/start">Start growing</ButtonLink></StateNotice></SetupShell>;
    }
    const running = Object.values(state.operations).filter((op) => !op.submission.edit && !hub.isTerminal(op.attempt.commandId));
    const leadFor = ({ garden, node }: { garden?: GardenRecord; node?: NodeRecord }) => {
      const gardenHere = node ? undefined : garden;
      return (
        <InstallLead
          garden={gardenHere}
          empty={!!gardenHere && !Object.values(state.installation.nodes).some((n) => n.gardenId === gardenHere.id)}
          running={running.map((op) => ({ commandId: op.attempt.commandId, name: state.installation.nodes[op.attempt.nodeId]?.name ?? op.attempt.nodeId }))}
          onAddNode={(gardenId) => { setDraft(newDraft({ gardenId })); go(`#/start?garden=${gardenId}`); }}
        />
      );
    };
    const manageExt: ExperienceExtensions = manage
      ? {
          hardwareHref: manage.hardwareHref,
          journalHref: "#/journal",
          settingsHref: "#/settings",
          journalAction: manage.journalAction,
          attention,
          episode: manage.episode?.({ location, state, world: shownWorld }),
          unavailableNote: manage.unavailableNote,
          configurationFor: manage.configurationFor && ((node) => manage.configurationFor!(node, (next) => {
            setDraft(next);
            setDiscard(false);
            go("#/setup/measure");
          })),
          page: (loc) => manage.page({
            location: loc,
            state,
            world: shownWorld,
            continueSetup: (nodeId) => { setDraft(withNode({ ...newDraft(), path: "running" }, nodeId)); go("#/setup/meet"); },
            addNode: () => { setDraft(newDraft()); go("#/start"); },
            browserSession,
          }),
        }
      : {};
    return (
      <>
        <Experience
          key={`install-${installWorld.gardens.length}`}
          world={shownWorld}
          params={params}
          setParams={setParams}
          ext={{ banner: band, hubName: "nodegarden.local", leadFor, receipts, arrival: arrivalFor("install", installArrival), hardwareHref: "#/start", ...manageExt }}
        />
        {rewardNotice}
      </>
    );
  }

  /* ---------------- Setup ---------------- */
  let content: ReactNode;
  if (route.page === "start") {
    content = <StartScreen state={state} draft={draft} setDraft={setDraft} location={location} firstRun={firstRun} />;
  } else if (route.page === "start_garden") {
    content = <GardenFirstScreen connected={state.connectivity === "connected"} onCreated={(id) => { go(`#/gardens/${id}`); }} />;
  } else if (route.page === "setup") {
    const guard = route.step === "apply" || route.step === "view" ? { ok: true as const } : guardStep(route.step, draft, state);
    if (manage && route.step === "meet" && location.params.identity) {
      content = <EditIdentity state={state} id={location.params.identity} onReady={d => {
        setDraft(d);
        setDiscard(false);
        go("#/setup/measure");
      }} />;
    } else if (manage && route.step === "wiring" && location.params.stored) {
      content = <StoredWiring id={location.params.stored} state={state} />;
    } else if (draft.edit && !draft.boardChecked && draft.changedFrom && route.step === "wiring") {
      const profile = state.discovered[draft.edit.nodeId]?.board.profileId;
      content = <div className="ref-workspace ref-wizard">
        <StateNotice kind="partial" title="Check your board again">
          The hub’s board identity changed. Compare the board and printed markings before reviewing all connections again.
        </StateNotice>
        {draft.plan?.kind === "plan" && profile === draft.plan.plan.board.board_profile_id &&
          <button className={buttonClass("primary")} onClick={() => setDraft({ ...draft, boardChecked: true })}>My board matches {draft.plan.plan.board.display_name}</button>}
      </div>;
    } else if (!guard.ok) {
      content = (
        <div className="ref-workspace">
          <StateNotice kind="info" title="This step isn't ready yet" live={false}>
            {guard.reason} {!draft.edit && "Your setup draft lives only in this browser tab and is not rebuilt from a link or a reload."}
            <a className="ref-link" href={guard.href}>{guard.label}</a>
          </StateNotice>
        </div>
      );
    } else {
      switch (route.step) {
        case "discover": content = <DiscoverScreen state={state} draft={draft} setDraft={setDraft} />; break;
        case "meet": content = <MeetScreen state={state} draft={draft} setDraft={setDraft} />; break;
        case "measure": content = <SelectResolveScreen state={state} draft={draft} setDraft={setDraft} />; break;
        case "camera": content = <CameraScreen state={state} draft={draft} setDraft={setDraft} />; break;
        case "wiring": content = <WiringScreen state={state} draft={draft} setDraft={setDraft} pace={first.pace} />; break;
        case "review": content = <ReviewScreen state={state} draft={draft} setDraft={setDraft} />; break;
        // Post-Apply and optional: read from the hub's operation, not from the draft (P3-OE6).
        case "view": content = <CameraViewScreen state={state} location={location} pace={first.pace} onHandoff={handoff} />; break;
        case "apply":
          content = (
            <ApplyScreen
              state={state}
              draft={draft}
              setDraft={setDraft}
              location={location}
              cache={applyCache}
              onCache={onCache}
              pace={first.pace}
              onHandoff={handoff}
              onReconciled={onReconciled}
            />
          );
          break;
      }
    }
  } else {
    content = null;
  }
  return (
    <>
      <SetupShell {...shell}>
        {draft.edit && route.page === "setup" && route.step !== "apply" && !location.params.stored && !location.params.identity && (
          <div className="ref-workspace ref-editbar">
            {discard && <span role="status">Discard the draft? The applied configuration will stay unchanged.</span>}
            <button type="button" className="ref-sectionaction" onClick={() => {
              if (dirty && !discard) { setDiscard(true); return; }
              discarded.current = draft.id;
              const target = configurationHref(draft.edit!.nodeId);
              setDraft(newDraft());
              setDiscard(false);
              go(target);
            }}>{discard ? "Discard changes" : draft.submission ? "Back to Configuration" : "Cancel"}</button>
            {discard ? <button className="ref-sectionaction" onClick={() => setDiscard(false)}>Keep editing</button> : <span>{draft.name} · Configuration</span>}
          </div>
        )}
        {content}
      </SetupShell>
      {rewardNotice}
    </>
  );
}

/** The same AppShell for the guided workspaces (DS-L04), without a hero. */
function SetupShell({ attention, band, hubState, theme, onTheme, manage, children }: { attention?: ExperienceExtensions["attention"]; band: ReactNode; hubState: "connected" | "unavailable"; theme: "light" | "dark"; onTheme: () => void; manage?: { hardwareHref: string; unavailableNote: string }; children: ReactNode }) {
  const { panelOpen, bellRef, panelHeadingRef, openPanel, closePanel } = useAttentionPanel();
  const p3Dock: DockItem[] = [
    { id: "home", label: "Home", icon: <House aria-hidden="true" />, href: "#/" },
    { id: "journal", label: "Journal", icon: <BookOpen aria-hidden="true" />, unavailableNote: "arrives with P4, not in this reference" },
    { id: "hardware", label: "Hardware", icon: <Cpu aria-hidden="true" />, unavailableNote: "arrives with P4, not in this reference", current: true },
    { id: "settings", label: "Settings", icon: <Settings aria-hidden="true" />, unavailableNote: "arrives with P4, not in this reference", dividerBefore: true },
  ];
  // P4: setup belongs to Hardware, which is a real destination there.
  const dock = !manage ? p3Dock : p3Dock.map((d): DockItem => (
    d.id === "hardware"
      ? { id: d.id, label: d.label, icon: d.icon, href: manage.hardwareHref, current: true }
      : d.id === "journal" ? { id: d.id, label: d.label, icon: d.icon, href: "#/journal" }
      : d.id === "settings" ? { id: d.id, label: d.label, icon: d.icon, href: "#/settings", dividerBefore: true }
      : d
  ));
  return (
    <AppShell
      brandHref="#/"
      dock={dock}
      banner={band}
      overlay={attention && <AttentionContext.Provider value={{ open: panelOpen, headingRef: panelHeadingRef,
        bellRef, onClose: closePanel, onEvidence: closePanel }}>{attention.panel}</AttentionContext.Provider>}
      utility={(
        <UtilityCapsule
          hub={hubState}
          hubName="nodegarden.local"
          ref={bellRef}
          attention={attention?.summary ?? (hubState === "connected" ? { state: "none", label: "no active alerts in current evidence" } : { state: "unknown", label: "current assessment unavailable, hub unavailable" })}
          panelId={attention ? "attention-panel" : "setup-attention"}
          panelOpen={panelOpen}
          onBell={attention ? (panelOpen ? closePanel : openPanel) : () => go("#/")}
          theme={theme}
          onTheme={onTheme}
        />
      )}
    >
      {children}
    </AppShell>
  );
}

/**
 * Installation leads (owner revision P3-OE5). A populated Garden carries
 * no permanent Add-a-node action: adding nodes belongs to Hardware (the
 * dock's Hardware entry opens node setup). Only an empty Garden keeps a
 * contextual "Add a node" so the Garden-first path has no dead end. A
 * setup that is still running stays resumable from here by its own
 * operation, never through a generic new setup. The First Reading Reward
 * is a floating notification now (screens/Reward.tsx), not a row here.
 */
function InstallLead({
  garden,
  empty,
  running,
  onAddNode,
}: {
  garden?: GardenRecord;
  empty: boolean;
  running: ReadonlyArray<{ commandId: string; name: string }>;
  onAddNode: (gardenId: string) => void;
}) {
  return (
    <div className="ref-install-lead">
      {running.map((op) => (
        <StateNotice key={op.commandId} kind="info" title={`Setting up ${op.name}`} live={false}>
          Your hub is still working on it. <a className="ref-link" href={`#/setup/apply?op=${op.commandId}`}>Check on this setup</a>
        </StateNotice>
      ))}
      {garden && empty && (
        <div className="ref-install-lead__actions" data-empty-garden>
          <p className="ngds-helper">{garden.name} has no nodes yet.</p>
          <button type="button" className={buttonClass("primary")} onClick={() => onAddNode(garden.id)}>Add a node</button>
        </div>
      )}
    </div>
  );
}

export type { Location };
