/**
 * P4 Management reference (A5), on the same connected entry:
 * `daily.html?journey=manage`.
 *
 * It runs the accepted P3 installation context (../first/FirstExperience)
 * with an explicit installation seed, so Add node, setup continuation and
 * Node Detail stay the accepted experiences, and adds the management
 * destinations. P4.1 delivers the Hardware Workshop (UX W08.1), P4.2 the
 * Firmware & OTA view (UX W08.2) on the OTA fixture hub (./otaHub.ts);
 * Journal reads the bounded projection in fixtures/journal-hub.json.
 *
 * Reference only: browser-local layout and theme. No API, MQTT, USB, flash tool or
 * device command. Every answer comes from the fixture hubs, whose Fleet
 * and OTA answers are the real hub's (hub/tests/test_alpha_p4_reference_fixtures.py,
 * hub/tests/test_alpha_p4_ota_fixtures.py).
 */
import { attentionSource, attentionView, withRuleContext } from "./attentionHub";
import { ConnectedAttention } from "./screens/ConnectedAttention";
import { resetRuleReplay } from "./rulePort";
import { installationFor, moduleNode, modes, scenarioOf, reservoir } from "./interpretation/fixtures";
import { projection, useCalibration } from "./interpretation/hub";
import { Interpretation } from "./interpretation/Interpretation";
import { useLayoutEffect, useMemo, useState } from "react";
import { DesignSystemRoot, SelectField, StateNotice } from "../../src/design-system";
import type { ReferenceParams } from "../daily/DailyApp";
import { FirstExperience, type FirstExtension, type ManagePageArgs } from "../first/FirstExperience";
import { go, replace } from "../first/nav";
import { parseHash, useHash } from "../daily/router";
import { hub as installationHub } from "../first/hub";
import { hubSeedOf, runtimeOf, workshopScenario, WORKSHOP_SCENARIOS, type WorkshopScenarioId } from "./fixtures/seeds";
import { otaScenario, OTA_SCENARIOS, UPLOAD_CHOICES, UPLOAD_FILES, type UploadChoice } from "./fixtures/otaScenarios";
import { manageHub, useManageHub, type AnswerMode } from "./hub";
import { firmwareFacts, OTA_INSTALLATIONS, otaHub, useOtaHub, type OutcomePlan } from "./otaHub";
import type { Evidence } from "./model/fleet";
import { withRuntime } from "./model/world";
import { FirmwarePage } from "./screens/Firmware";
import { resetFirmwareMemory } from "./screens/firmwareMemory";
import { WorkshopPage } from "./screens/Workshop";
import { resetWorkshopMemory } from "./screens/memory";
import { outcomes, type Outcome, type Removal } from "./lifecycle";
import { Configuration } from "./screens/Configuration";
import { evidenceOptions, withHardware } from "./fixtures/hardware";
import { hardwareRefusal, useConfiguration, type ConfigOutcome, type PatchOutcome } from "./configurationHub";
import "./manage.css";
import { EpisodePanel } from "./screens/JournalEvidence";
import { episodeRead, measurementTarget } from "./model/journalLinks";
import { initialInstallation } from "../first/fixtures/installation";
import { useAppearance, type Appearance } from "./useAppearance";
import { NotificationHub } from "./notificationHub";
import { AdvancedHub } from "./advancedHub";
import { MediaHub } from "./mediaHub";
import { Settings } from "./screens/Settings";
import { Journal } from "./screens/Journal";
import { ContextEntry } from "./screens/JournalComposer";
import { JournalBook, type JournalMode, type JournalSettings, type Zone } from "./journalHub";

/** Reference parameters of the management journey (URL search; reference tooling, not product state). */
export type ManageParams = { scenario: WorkshopScenarioId; evidence: Evidence; answers: AnswerMode; ota: string; plan: OutcomePlan; upload: UploadChoice };

const PLANS: ReadonlyArray<{ value: OutcomePlan; label: string }> = [
  { value: "success", label: "Updated and confirmed" },
  { value: "unknown", label: "Outcome unknown" },
  { value: "rolled_back", label: "Rolled back" },
  { value: "failed", label: "Failed" },
  { value: "declined", label: "Declined by the node" },
  { value: "already_claim", label: "Declined: node says it already runs it" },
  { value: "expired", label: "Expired (never sent)" },
  { value: "cancelled", label: "Cancelled" },
  { value: "abandoned", label: "Closed without a result" },
  { value: "mixed", label: "Mixed (success, rollback, unknown, failure)" },
];
const planOf = (v: string | null): OutcomePlan => PLANS.find((p) => p.value === v)?.value ?? "success";

function readManageParams(): ManageParams {
  const p = new URLSearchParams(window.location.search);
  return {
    scenario: workshopScenario(p.get("ws")).id,
    evidence: { measurements: p.get("readings") === "unavailable" ? "unavailable" : "available", artifact: p.get("artifact") === "absent" ? "absent" : "present" },
    answers: p.get("answers") === "slow" || p.get("answers") === "failing" ? (p.get("answers") as AnswerMode) : "prompt",
    ota: otaScenario(p.get("ota")).id,
    plan: planOf(p.get("otaplan")),
    upload: UPLOAD_CHOICES.find((c) => c === p.get("otaupload")) ?? "compatible",
  };
}

function writeManageParams(m: ManageParams) {
  const p = new URLSearchParams(window.location.search);
  const set = (key: string, value: string | null) => (value === null ? p.delete(key) : p.set(key, value));
  set("ws", m.scenario !== "household" ? m.scenario : null);
  set("readings", m.evidence.measurements === "unavailable" ? "unavailable" : null);
  set("artifact", m.evidence.artifact === "absent" ? "absent" : null);
  set("answers", m.answers !== "prompt" ? m.answers : null);
  set("ota", m.ota !== "mixed" ? m.ota : null);
  set("otaplan", m.plan !== "success" ? m.plan : null);
  set("otaupload", m.upload !== "compatible" ? m.upload : null);
  window.history.replaceState(window.history.state, "", `${window.location.pathname}?${p}${window.location.hash}`);
}

const journalCases = ["history", "first", "partial", "focus", "slow", "connected"];

export const UNAVAILABLE_NOTE = "arrives in a later P4 step, not in this reference yet";

function episodeFocus({ location, state, world }: Pick<ManagePageArgs, "location" | "state" | "world">, settings: Pick<JournalSettings, "book" | "zone">) {
  const { params, route, query } = location;
  if (route.page !== "node" || query.tab !== "measurements" || params.episode === undefined) return;
  const item = episodeRead(settings, params.date, params.episode);
  const target = item && measurementTarget(item, { world, installation: state.installation });
  if (!item || !target || target.route !== route.id || target.focus !== query.focus || query.compare) {
    return { available: false, panel: <StateNotice kind="unavailable" title="Measurement evidence unavailable">
      The episode and its original channel could not be verified. Return to Journal to review the record.
    </StateNotice> };
  }
  return { available: true, panel: <EpisodePanel item={item} name={target.measurement.name} unit={target.episodeUnit} /> };
}

function managePage(args: ManagePageArgs, scenario: string, book: JournalBook, zone: Zone, mode: JournalMode, appearance: Appearance, media: MediaHub, advanced: AdvancedHub, notifications: NotificationHub) {
  const { path } = args.location;
  if (path === "/settings" || path.startsWith("/settings/")) {
    return { dock: "settings" as const, content: <Settings key={path} path={path} world={args.world} appearance={appearance} media={media} advanced={advanced} notifications={notifications} /> };
  }
  if (args.location.path === "/journal") {
    const { entry, date, event, episode } = args.location.params;
    return { dock: "journal" as const, content: <Journal key={scenario + JSON.stringify(args.location.params)} scenario={scenario} entry={entry}
      installation={args.state.installation} target={{ date, event, episode }}
      settings={{ world: args.world, book, zone, mode }} connected={args.state.connectivity === "connected"} /> };
  }
  if (args.location.path === "/hardware") return { dock: "hardware" as const, content: <WorkshopPage args={args} /> };
  if (args.location.path === "/hardware/firmware" || args.location.path.startsWith("/hardware/firmware/")) {
    return { dock: "hardware" as const, content: <FirmwarePage args={args} /> };
  }
  return null;
}

export function ManageExperience({ params, setParams }: { params: ReferenceParams; setParams: (p: ReferenceParams) => void }) {
  const appearance = useAppearance();
  const [firstRun] = useState(() => new URLSearchParams(window.location.search).get("spaces") === "first_run");
  // The fixture hub knows the evidence conditions before the first request.
  const [removal, setRemoval] = useState<Outcome>("success");
  const [partial, setPartial] = useState(false);
  const [outcome, setOutcome] = useState<ConfigOutcome>("applied");
  const [cal, setCal] = useState(() => scenarioOf(new URLSearchParams(window.location.search).get("cal")));
  const rows = useCalibration();
  const [plans, setPlans] = useState(() => new URLSearchParams(window.location.search).get("plans") ?? "stored");
  const [answer, setAnswer] = useState<PatchOutcome>("saved");
  const [mp, setMpState] = useState<ManageParams>(() => {
    const initial = readManageParams();
    manageHub.setEvidence(initial.evidence);
    manageHub.setAnswers(initial.answers);
    otaHub.setUploadAnswer(initial.upload);
    return initial;
  });
  const setMp = (next: ManageParams) => {
    if (next.evidence !== mp.evidence) manageHub.setEvidence(next.evidence);
    if (next.answers !== mp.answers) manageHub.setAnswers(next.answers);
    if (next.plan !== mp.plan) otaHub.setPlan(next.plan);
    if (next.upload !== mp.upload) otaHub.setUploadAnswer(next.upload);
    writeManageParams(next);
    setMpState(next);
  };
  const scenario = workshopScenario(mp.scenario);
  const seed = useMemo(() => {
    const base = hubSeedOf(scenario.id);
    if (firstRun && scenario.id === "empty") return { ...base, installation: initialInstallation("first_run") };
    return installationFor(withHardware(base, scenario.seed, plans, hardwareRefusal), cal);
  }, [scenario.id, scenario.seed, plans, cal, firstRun]);
  const runtime = useMemo(() => {
    const records = new Map(runtimeOf(scenario.seed));
    const n = records.get(reservoir);
    if (n && cal === "blocked") records.set(reservoir, { ...n, power: "battery" });
    return records;
  }, [scenario.seed, cal]);

  const [zone, setZone] = useState<Zone>("Europe/Berlin");
  // A direct fixture entry or an explicit reference control chooses the
  // dataset. Product links only select a day, filters and a focus within it.
  const location = parseHash(useHash());
  const [selectedJournal, selectJournal] = useState<string>();
  // "attention" is a product link, not a request to replace the active fixture.
  const fixture = location.path === "/journal" ? location.params.scenario : undefined;
  if (fixture && journalCases.includes(fixture) &&
      fixture !== selectedJournal && new URLSearchParams(window.location.search).get("ctx") !== "demo") {
    selectJournal(fixture);
  }
  const [demoBook] = useState(() => new JournalBook("history", undefined, true));
  const [mode, setMode] = useState<JournalMode>("normal");
  const { journals, seedKey, media, advanced, notifications, attention } = useMemo(() => {
    // An in-flight read can outlive the Settings route.
    const advanced = new AdvancedHub(new URLSearchParams(window.location.search).get("advanced") ?? "typical",
      () => installationHub.get().connectivity === "connected");
    const media = new MediaHub(new URLSearchParams(window.location.search).get("media") ?? "typical",
      () => installationHub.get().connectivity === "connected");
    const notifications = new NotificationHub(new URLSearchParams(window.location.search).get("notifications") ?? "typical",
      () => installationHub.get().connectivity === "connected");
    const attention = attentionSource(scenario.id === "household"
      ? new URLSearchParams(window.location.search).get("attention") ?? "typical" : "uncached");
    const journals = new Map(journalCases.map(name => [name, new JournalBook(name)]));
    journals.set("attention", attention.book);
    return { media, advanced, notifications, attention, seedKey: `${scenario.id}|${mp.ota}|${plans}|${cal}`, journals };
  }, [scenario.id, plans, cal, mp.ota]);

  const journal = selectedJournal && journals.has(selectedJournal) ? selectedJournal
    : scenario.id === "household" ? "attention" : firstRun && scenario.id === "empty" ? "first" : "history";
  const book = journals.get(journal)!;

  const ext: FirstExtension = useMemo(() => ({
    // A new OTA scenario is a new fixture hub too (its own installation state).
    seedKey,
    seed,
    prepare: () => {
      resetRuleReplay();
      resetWorkshopMemory();
      resetFirmwareMemory();
      manageHub.start(scenario.id, cal);
      otaHub.start(mp.ota, mp.plan, scenario.seed);
    },
    band: {
      feedback: <RemovalFeedback />,
      title: "Connected reference · P4 management",
      fields: <><ManageFields mp={mp} setMp={setMp} /><OtaFields mp={mp} setMp={setMp} />
        <fieldset className="ref-band__outcome">
          <legend>Diagnostics and lifecycle</legend>
          <SelectField label="History responses" value={partial ? "partial" : "normal"}
            options={[{ value: "normal", label: "Available" }, { value: "partial", label: "Diagnostics fails once" }]}
            onChange={e => setPartial(e.target.value === "partial")} />
          <SelectField label="Removal response" value={removal} options={Object.entries(outcomes).map(([value, label]) => ({ value, label }))}
            onChange={e => setRemoval(e.target.value as Outcome)} />
        </fieldset>
        <fieldset className="ref-band__outcome" data-config-controls>
          <legend>Node Configuration</legend>
          <SelectField label="Calibration, scaling and camera" value={cal} options={modes}
            helper="Simulated samples and hub responses. Changing the case resets the installation."
            onChange={e => {
              const url = new URL(window.location.href);
              url.searchParams.set("cal", e.target.value);
              window.history.replaceState(null, "", url);
              setCal(e.target.value);
              const ecNode = /3a11f0|5c02b7/i.exec(window.location.hash);
              const target = moduleNode(e.target.value) ?? ecNode?.[0].toUpperCase() ?? reservoir;
              if (seed.installation.nodes[target]) go("#/nodes/" + target.toLowerCase() + "?tab=configuration");
            }} />
          <SelectField label="Hardware evidence" value={plans} options={evidenceOptions}
            helper="Changing evidence starts a fresh installation. For hardware edits choose the next setup outcome below."
            onChange={e => {
              const url = new URL(window.location.href);
              url.searchParams.set("plans", e.target.value);
              window.history.replaceState(null, "", url);
              setPlans(e.target.value);
            }} />
          <SelectField label="Identity response" value={answer} onChange={(e) => setAnswer(e.target.value as PatchOutcome)}
            options={[{ value: "saved", label: "Saved" }, { value: "refused", label: "Refused" }, { value: "lost", label: "Lost response · then read back" }]} />
          <SelectField label="Interval outcome" value={outcome} onChange={(e) => setOutcome(e.target.value as ConfigOutcome)}
            options={[{ value: "applied", label: "Confirmed" }, { value: "rejected", label: "Rejected" },
              { value: "expired", label: "Expired before delivery" }, { value: "unknown", label: "Unknown after delivery" }]}
            helper="Also controls camera and range saves. Step pace holds each response. For queued changes the next response simulates contact." />
          {scenario.seed === "household" && [["90723c", "Reservoir"], ["4f21a0", "Bed · duplicate sensors"], ["3a11f0", "EC · change model"], ["5c02b7", "Mixed intervals"], ["c4a012", "Camera"],
            ["71e4c9", "Offline"], ["2b9d55", "Sleeping"], ["90724a", "Rejected"]].map(([id, label]) =>
              <a key={id} className="ref-link" href={`#/nodes/${id}?tab=configuration`}>{label}</a>)}
        </fieldset>
        <fieldset className="ref-band__outcome">
          <legend>Journal · 16 December 2026 · simulated hub</legend>
          <SelectField label="Journal time zone" value={zone} options={[
            { value: "Europe/Berlin", label: "Europe/Berlin · 23:55" }, { value: "UTC", label: "UTC · 22:55" },
          ]} onChange={e => setZone(e.target.value as Zone)} />
          <SelectField label="First response per editor" value={mode} options={[
            { value: "normal", label: "Normal" }, { value: "lost", label: "Response lost after write" },
            { value: "conflict", label: "Concurrent edit before update or delete" },
            { value: "refused", label: "Write refused" }, { value: "offline", label: "Connection lost before send" },
          ]} onChange={e => setMode(e.target.value as JournalMode)} />
          <a className="ref-link" href="#/journal?scenario=history">Terrace history</a>
          <a className="ref-link" href={`#/journal?scenario=connected&date=${zone === "UTC" ? "2026-12-15" : "2026-12-16"}&event=alerts&episode=ae_0000000000000001`}>Connected measurement evidence</a>
          <a className="ref-link" href="#/journal?scenario=first">First run</a>
          <a className="ref-link" href="#/journal?scenario=partial">Alert history unavailable</a>
          <a className="ref-link" href="#/journal?scenario=slow">Slow month reads</a>
        </fieldset></>,
      trace: <ManageTrace />,
      // Data events only for nodes set up in this session: the hub fixtures answer for their every state.
      eventNodes: (nodes) => nodes.filter((n) => !runtime.has(n.nodeId)),
    },
    guided: loc => loc.path === "/interpret" ? <Interpretation outcome={outcome} key={loc.params.node + loc.params.device}
      id={loc.params.node} device={loc.params.device} /> : null,
    world: (base, state) => {
      const world = projection(withRuntime(base, state, OTA_INSTALLATIONS.has(scenario.id)
        ? withRunningFirmware(runtime) : runtime, manageHub.get().initial), rows);
      return scenario.id === "household" ? withRuleContext({ world, installation: state.installation }) : world;
    },
    configurationFor: (node, start) => <Configuration removal={removal} partial={partial} start={start} key={node.hardwareId} node={node} outcome={outcome} answer={answer} />,
    demoJournal: world => <Journal scenario="demo" target={{}} connected={world.hub === "connected"}
      settings={{ world, book: demoBook, zone: "Europe/Berlin", mode: "normal" }} />,
    attention: ({ world, state }) => {
      const view = attentionView({ ...attention, book }, { world, installation: state.installation }, zone);
      return { summary: view.summary, panel: <ConnectedAttention view={view} /> };
    },
    episode: args => episodeFocus(args, {
      book, zone,
    }),
    page: args => managePage(args, journal, book, zone, mode, appearance, media, advanced, notifications),
    journalAction: (world, type, id) => <ContextEntry key={type + id} scope={{ type, id }}
      settings={{ world, zone, mode, book }} />,
    hardwareHref: "#/hardware",
    unavailableNote: UNAVAILABLE_NOTE,
    // setMp is stable enough for the band: it closes over the current mp.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }), [scenario.id, seed, runtime, mp, outcome, answer, plans, rows, cal, removal, partial, journal, book, attention, zone, mode, demoBook, seedKey, appearance, media, advanced, notifications]);

  // All management shells, including setup, use this same resolved preference.
  return <DesignSystemRoot theme={appearance.theme} forceReducedMotion={params.reduceMotion} className="ref-daily">
    <FirstExperience params={{ ...params, theme: appearance.theme }} manage={ext} setParams={next => {
      if (next.theme !== appearance.theme) appearance.select(next.theme);
      else setParams(next);
    }} />
  </DesignSystemRoot>;
}

/** Node Detail's firmware fact from what the OTA fixture hub says each node runs (P4.2-OE1). */
function withRunningFirmware(runtime: ReturnType<typeof runtimeOf>): ReturnType<typeof runtimeOf> {
  const facts = firmwareFacts();
  return new Map([...runtime].map(([id, r]) => {
    const run = facts.running(id);
    return [id, run ? { ...r, firmware: run.version ? `${run.version}${run.build ? ` (build ${run.build})` : ""}` : null, firmwareVersion: run.version } : r];
  }));
}

/** The management controls in the shared reference band (visibly outside the product). */
function ManageFields({ mp, setMp }: { mp: ManageParams; setMp: (m: ManageParams) => void }) {
  return (
    <fieldset className="ref-band__outcome" data-manage-controls>
      <legend>Hardware Workshop</legend>
      <SelectField
        label="Installation"
        value={mp.scenario}
        onChange={(e) => { setMp({ ...mp, scenario: e.target.value as WorkshopScenarioId }); go("#/hardware"); }}
        options={WORKSHOP_SCENARIOS.map((s) => ({ value: s.id, label: s.label }))}
        helper="A new fixture hub with this installation; the current one and its records are discarded."
      />
      <SelectField
        label="Reading store"
        value={mp.evidence.measurements}
        onChange={(e) => setMp({ ...mp, evidence: { ...mp.evidence, measurements: e.target.value as Evidence["measurements"] } })}
        options={[{ value: "available", label: "Available" }, { value: "unavailable", label: "Unavailable (telemetry down)" }]}
      />
      <SelectField
        label="Firmware file on the hub"
        value={mp.evidence.artifact}
        disabled={OTA_INSTALLATIONS.has(mp.scenario)}
        onChange={(e) => setMp({ ...mp, evidence: { ...mp.evidence, artifact: e.target.value as Evidence["artifact"] } })}
        options={[{ value: "present", label: "Present (0.2.3)" }, { value: "absent", label: "Absent" }]}
        helper={OTA_INSTALLATIONS.has(mp.scenario) ? "This installation follows the Firmware & OTA fixture hub: its current firmware and what each node runs." : undefined}
      />
      <SelectField
        label="Fleet answers"
        value={mp.answers}
        onChange={(e) => setMp({ ...mp, answers: e.target.value as AnswerMode })}
        options={[
          { value: "prompt", label: "Prompt" },
          { value: "slow", label: "Slow (each request waits for the next hub response)" },
          { value: "failing", label: "Failing (503)" },
        ]}
      />
      <a className="ref-link" href="#/hardware">Open the Hardware Workshop</a>
    </fieldset>
  );
}

/**
 * Firmware & OTA reference controls (P4.2; visibly outside the product).
 * A scenario is a new fixture hub on its installation; the outcome applies
 * to updates created from now on. Disconnect hub, Next hub response and
 * Simulate reload are the shared P3 controls above.
 */
function OtaFields({ mp, setMp }: { mp: ManageParams; setMp: (m: ManageParams) => void }) {
  const current = otaScenario(mp.ota);
  return (
    <fieldset className="ref-band__outcome" data-ota-controls>
      <legend>Firmware &amp; OTA</legend>
      <SelectField
        label="OTA scenario"
        value={mp.ota}
        onChange={(e) => {
          const s = otaScenario(e.target.value);
          setMp({ ...mp, ota: s.id, scenario: s.workshop });
          go("#/hardware/firmware");
        }}
        options={OTA_SCENARIOS.map((s) => ({ value: s.id, label: `${s.group} · ${s.label}` }))}
        helper={`${current.hint} A new fixture hub with this scenario's installation; the current one is discarded.`}
      />
      <SelectField
        label="Outcome of new updates"
        value={mp.plan}
        onChange={(e) => setMp({ ...mp, plan: planOf(e.target.value) })}
        options={PLANS.map((p) => ({ value: p.value, label: p.label }))}
        helper="Each hub response moves an update one recorded hub state on; Pace: step waits for Next hub response."
      />
      <SelectField
        label="Answer to the next upload"
        value={mp.upload}
        onChange={(e) => setMp({ ...mp, upload: UPLOAD_CHOICES.find((c) => c === e.target.value) ?? "compatible" })}
        options={UPLOAD_CHOICES.map((c) => ({ value: c, label: UPLOAD_FILES[c].label }))}
        helper="The reference file the upload page offers, and the hub's recorded answer for it. Accepted files become the hub's current firmware. With a failed store check, every upload is refused."
      />
      <a className="ref-link" href="#/hardware/firmware">Open Firmware</a>
    </fieldset>
  );
}

/** The hub drops the node before publishing "removed". Remember the
 * registration while the request or its reconciliation is still pending. */
function removalTarget(op: Removal | undefined) {
  if (op?.phase !== "pending" && op?.phase !== "checking") return;
  const node = installationHub.get().installation.nodes[op.id];
  if (node?.generation === op.generation) return { id: node.nodeId, generation: node.generation };
}

function RemovalFeedback() {
  const [notice, setNotice] = useState("");
  useLayoutEffect(() => {
    let previous = manageHub.get().removal;
    let target = removalTarget(previous);
    const left = () => setNotice("");
    const unsubscribe = manageHub.subscribe(() => {
      const op = manageHub.get().removal;
      if (previous === op) return;
      previous = op;
      setNotice("");
      if (op?.phase !== "removed") {
        target = removalTarget(op);
        return;
      }
      // All tabs share one registration. A different page, a replacement
      // registration or an open editor must keep control of navigation.
      const { route } = parseHash(window.location.hash);
      const hub = installationHub.get();
      const here = target?.id === op.id && target.generation === op.generation &&
        route.page === "node" && route.id === op.id.toLowerCase() &&
        hub.context === "install" && !hub.installation.nodes[op.id] &&
        !document.querySelector("dialog[open], [role=dialog], .ref-nc form");
      target = undefined;
      if (here) replace("#/hardware");
      else if (window.location.hash !== "#/hardware") setNotice(op.name + " was removed from this hub.");
    });
    window.addEventListener("popstate", left);
    window.addEventListener("hashchange", left);
    return () => {
      unsubscribe();
      window.removeEventListener("popstate", left);
      window.removeEventListener("hashchange", left);
    };
  }, []);
  return notice ? <span className="ref-band__lease" role="status">{notice}</span> : null;
}

function ManageTrace() {
  const config = useConfiguration();
  const m = useManageHub();
  const o = useOtaHub();
  return (
    <>
      <details className="ref-trace">
        <summary>Management fixture trace ({m.trace.length})</summary>
        <ol className="ref-trace__list" data-testid="manage-trace">
          {m.trace.slice(-14).map((t) => (
            <li key={t.seq}><code>{t.call}</code> → {t.answer}</li>
          ))}
        </ol>
      </details>
      <details className="ref-trace">
        <summary>Configuration fixture trace ({config.trace.length})</summary>
        <ol className="ref-trace__list" data-testid="configuration-trace">
          {config.trace.map((line, i) => <li key={i}>{line}</li>)}
        </ol>
      </details>
      <details className="ref-trace">
        <summary>OTA fixture trace ({o.trace.length})</summary>
        <ol className="ref-trace__list" data-testid="ota-trace">
          {o.trace.slice(-14).map((t) => (
            <li key={t.seq}><code>{t.call}</code> → {t.answer}</li>
          ))}
        </ol>
      </details>
    </>
  );
}
