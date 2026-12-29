/**
 * Page compositions of the connected Daily Experience. They compose the
 * real v2 components with the fixture world; they hold no judgment of
 * their own: every assessment, reason and value is read from the world.
 */
import type { ReactNode } from "react";
import { AlertTriangle, OctagonAlert } from "lucide-react";
import {
  Breadcrumbs,
  CameraCard,
  LivingWelcome,
  MeasurementBoard,
  MeasurementCard,
  ObjectCard,
  StateNotice,
  Tabs,
  TechnicalFacts,
  VisualAnchor,
  showcaseOrder,
  useDsEnvironment,
  useLivingCircuit,
  type BoardView,
  type ShowcaseControl,
} from "../../src/design-system";
import { FIXTURE_TIME_ZONE } from "../fixtures/gardens";
import {
  channelsOfNodes,
  gardenBoard,
  gardenOf,
  objectHref,
  type GardenRecord,
  type NodeRecord,
  type SystemRecord,
  type World,
} from "./world";

export const PAGE_TITLE_ID = "page-title";

/** Board state owned by the app: Focus/Compare from the URL, filters in memory. */
export type BoardBinding = {
  view: BoardView;
  onViewChange: (view: BoardView) => void;
};

export type TabBinding = { tab: string; onTab: (tab: string) => void };

/* ---------------- Anchors ---------------- */

/**
 * One Garden anchor for Home and Garden Detail, so that entering the
 * Garden keeps the same anchor element and art geometry (DS-L02/L03). On
 * Home the art and name are the entry; in the detail view it is the
 * page identity with assessment and reason.
 */
export function GardenAnchor({ garden, entry, historical }: { garden: GardenRecord; entry: boolean; historical: boolean }) {
  return (
    <VisualAnchor
      name={garden.welcome.name}
      art={garden.art}
      assessment={garden.assessment}
      description={entry ? undefined : garden.description}
      size="hero"
      href={entry ? garden.welcome.href : undefined}
      showAssessment={!entry}
      headingLevel={entry ? 2 : 1}
      nameId={entry ? undefined : PAGE_TITLE_ID}
      historical={historical}
    />
  );
}

export function SystemAnchor({ system, garden, historical }: { system: SystemRecord; garden: GardenRecord; historical: boolean }) {
  return (
    <VisualAnchor
      name={system.name}
      art={system.art}
      assessment={system.assessment}
      description={`System in ${garden.welcome.name} · ${system.nodeIds.length} ${system.nodeIds.length === 1 ? "node" : "nodes"}`}
      size="hero"
      headingLevel={1}
      nameId={PAGE_TITLE_ID}
      historical={historical}
    />
  );
}

/**
 * Node anchor with Living Circuit (DS-M01). The circuit reacts only to an
 * explicit receipt event; it is disabled when a receipt could not be
 * genuine (hub unavailable, no current reading) and absent on a camera
 * board. The aura keeps showing the supplied assessment throughout.
 */
export function NodeAnchor({ node, receiptSeq, historical, showBoard, managed }: { managed?: boolean; node: NodeRecord; receiptSeq: number; historical: boolean; showBoard: boolean }) {
  const { reducedMotion } = useDsEnvironment();
  const channels = `${node.channelIds.length} sensor ${node.channelIds.length === 1 ? "channel" : "channels"}`;
  const circuit = useLivingCircuit(receiptSeq, reducedMotion, node.receiptCapable);
  return (
    <div className="ref-node-anchor" data-managed={managed || undefined} data-circuit-pulses={circuit.pulses} data-circuit-coalesced={circuit.coalesced}>
      <VisualAnchor
        name={node.name}
        art={node.art}
        assessment={node.assessment}
        description={node.camera ? "Camera node · media evidence" : showBoard ? `${channels} · ${node.board}` : channels}
        size="hero"
        headingLevel={1}
        nameId={PAGE_TITLE_ID}
        historical={historical}
        signal={node.camera ? undefined : circuit.signal}
      />
    </div>
  );
}

/* ---------------- Home (Living Welcome v3) ---------------- */

export function HomeBoard({
  world,
  selected,
  onSelect,
  showcase,
  slide,
}: {
  world: World;
  selected: GardenRecord;
  /** A manual choice; `focusHeadline` moves focus to the new headline. */
  onSelect: (id: string, focusHeadline?: boolean) => void;
  showcase: ShowcaseControl;
  slide?: "next" | "prev";
}) {
  const ordered = showcaseOrder(world.gardens.map((g) => g.welcome));
  // Discreet global hint: supplied active episodes in another Garden (UX W01.2).
  const elsewhere = world.attention.find((i) => i.status === "active" && i.gardenId !== selected.id);
  const elsewhereGarden = elsewhere && gardenOf(world, elsewhere.gardenId);
  const hint = elsewhere && elsewhereGarden && (
    <button
      type="button"
      className="ref-hint"
      data-severity={elsewhere.severity}
      onClick={() => onSelect(elsewhereGarden.id, true)}
    >
      {elsewhere.severity === "critical" ? <OctagonAlert aria-hidden="true" /> : <AlertTriangle aria-hidden="true" />}
      {elsewhere.severity === "critical" ? "Critical alert in" : "Attention needed in"} {elsewhereGarden.name}
    </button>
  );
  return (
    <LivingWelcome
      slide={slide}
      gardens={ordered}
      selected={selected.welcome}
      onSelect={(id) => onSelect(id)}
      showcase={showcase}
      hint={hint}
      headingId={PAGE_TITLE_ID}
    />
  );
}

/* ---------------- Shared board pieces ---------------- */

function BoardHead({ crumbs, children }: { crumbs: ReadonlyArray<{ label: string; href?: string }>; children?: ReactNode }) {
  return (
    <div className="ref-board-head">
      <Breadcrumbs items={crumbs} />
      {children}
    </div>
  );
}

function Section({ title, note, children }: { title: string; note?: string; children: ReactNode }) {
  return (
    <section className="ref-section" aria-label={title}>
      <h2 className="ref-section__title">{title}</h2>
      {note && <p className="ngds-helper">{note}</p>}
      {children}
    </section>
  );
}

function HubNotice({ world }: { world: World }) {
  if (world.hub === "connected") return null;
  return (
    <StateNotice kind="unavailable" title="Hub unavailable · showing last known evidence" live={false}>
      Current assessment is unavailable. Values and judgments below are the last known state, not current readings.
    </StateNotice>
  );
}

const MEASUREMENT_EMPTY = (
  <StateNotice kind="empty" title="No sensor channels" live={false}>
    No measurement channel belongs to this scope.
  </StateNotice>
);

/* ---------------- Garden Detail (W02.1, W04.1) ---------------- */

/**
 * `lead` (P3): optional content under the breadcrumb, e.g. the installation's
 * Add node action or a First Reading Reward. Absent in the P2 reference.
 */
export function GardenBoardView({ action, world, garden, tabs, board, lead }: { world: World; garden: GardenRecord; tabs: TabBinding; board: BoardBinding; action?: ReactNode; lead?: ReactNode }) {
  const { groups, measurements } = gardenBoard(world, garden);
  const systems = garden.systemIds.map((id) => world.systems.get(id)!);
  const direct = garden.directNodeIds.map((id) => world.nodes.get(id)!);
  const cameraNode = garden.camera && world.nodes.get(garden.camera.nodeId);
  return (
    <div className="ref-page">
      <BoardHead crumbs={[{ label: "Home", href: "#/" }, { label: garden.welcome.name }]}>{action}</BoardHead>
      <HubNotice world={world} />
      {lead}
      <Tabs
        label={`${garden.name} views`}
        selectedId={tabs.tab}
        onSelect={tabs.onTab}
        tabs={[
          {
            id: "overview",
            label: "Overview",
            content: (
              <div className="ref-stack">
                {systems.length > 0 && (
                  <Section title="Systems">
                    <div className="ref-cards" data-layout="row">{systems.map((s) => <ObjectCard key={s.id} object={s.card} layout="row" />)}</div>
                  </Section>
                )}
                {direct.length > 0 && (
                  <Section title="Direct garden nodes" note="Assigned to the Garden without a System. Their placement and coverage are not implied.">
                    <div className="ref-cards" data-layout="row">{direct.map((n) => <ObjectCard key={n.id} object={n.card} layout="row" />)}</div>
                  </Section>
                )}
                {garden.camera && cameraNode && (
                  <Section title="Garden camera">
                    <CameraCard camera={garden.camera.view} />
                    <p><a className="ref-link" href={objectHref("nodes", cameraNode.id)}>Open {cameraNode.name}</a></p>
                  </Section>
                )}
              </div>
            ),
          },
          {
            id: "measurements",
            label: "Measurements",
            content: (
              <MeasurementBoard
                label={`${garden.name} measurements`}
                measurements={measurements}
                groups={groups}
                filters
                compare
                headingLevel={2}
                timeZone={FIXTURE_TIME_ZONE}
                empty={MEASUREMENT_EMPTY}
                {...board}
              />
            ),
          },
        ]}
      />
    </div>
  );
}

/* ---------------- System Detail (W03.1) ---------------- */

/** PROVISIONAL summary: the first channels in ownership order, at most four (UX O03). */
const SUMMARY_LIMIT = 4;

/**
 * Overview summaries open the channel's Focus on the object's own
 * Measurements board (a new history entry, so Back returns to the
 * Overview). There is no second Focus inside the Overview.
 */
function focusHref(kind: "systems" | "nodes", id: string, channelId: string): string {
  return objectHref(kind, id, { tab: "measurements", focus: channelId });
}

export function SystemBoardView({ action, world, system, garden, tabs, board, lead }: { world: World; system: SystemRecord; garden: GardenRecord; tabs: TabBinding; board: BoardBinding; action?: ReactNode; lead?: ReactNode }) {
  const nodes = system.nodeIds.map((id) => world.nodes.get(id)!);
  const measurements = channelsOfNodes(world, system.nodeIds);
  return (
    <div className="ref-page">
      <BoardHead crumbs={[{ label: "Home", href: "#/" }, { label: garden.welcome.name, href: objectHref("gardens", garden.id) }, { label: system.name }]}>{action}</BoardHead>
      <HubNotice world={world} />
      {lead}
      <Tabs
        label={`${system.name} views`}
        selectedId={tabs.tab}
        onSelect={tabs.onTab}
        tabs={[
          {
            id: "overview",
            label: "Overview",
            content: (
              <div className="ref-stack">
                {measurements.length > 0 && (
                  <Section title="Key readings" note="Each channel shown separately with its source; select one to open it in Measurements.">
                    <div className="ref-readings">
                      {measurements.slice(0, SUMMARY_LIMIT).map((m) => (
                        <MeasurementCard key={m.id} measurement={m} density="compact" treatment="instrument" openHref={focusHref("systems", system.id, m.id)} />
                      ))}
                    </div>
                  </Section>
                )}
                <Section title="Nodes">
                  {nodes.length > 0
                    ? <div className="ref-cards">{nodes.map((n) => <ObjectCard key={n.id} object={n.card} />)}</div>
                    : <StateNotice kind="empty" title="No nodes in this System yet" live={false}>Adding a node is part of the first-experience packet (P3).</StateNotice>}
                </Section>
              </div>
            ),
          },
          {
            id: "measurements",
            label: "Measurements",
            content: (
              <MeasurementBoard
                label={`${system.name} measurements`}
                measurements={measurements}
                filters
                compare
                timeZone={FIXTURE_TIME_ZONE}
                empty={MEASUREMENT_EMPTY}
                {...board}
              />
            ),
          },
        ]}
      />
    </div>
  );
}

/* ---------------- Living Node (W07.1–2) ---------------- */

export type EpisodeFocus = { panel: ReactNode; available: boolean };

export function NodeBoardView({ action, world, node, tabs, board, lead, configurationBoard, episode }: { episode?: EpisodeFocus; configurationBoard?: ReactNode; world: World; node: NodeRecord; tabs: TabBinding; board: BoardBinding; action?: ReactNode; lead?: ReactNode }) {
  const garden = gardenOf(world, node.gardenId)!;
  const system = node.systemId ? world.systems.get(node.systemId) : undefined;
  const measurements = channelsOfNodes(world, [node.id]);
  const crumbs = [
    { label: "Home", href: "#/" },
    { label: garden.welcome.name, href: objectHref("gardens", garden.id) },
    ...(system ? [{ label: system.name, href: objectHref("systems", system.id) }] : []),
    { label: node.name },
  ];
  // Capability-driven sections: a camera-only node has no Measurements tab
  // and no sensor controls (UX W07.1; camera-only tabs are OPEN, O04).
  const hasSensors = measurements.length > 0;
  const overview = (
    <div className="ref-stack">
      {!hasSensors && episode?.panel}
      {hasSensors && (
        <Section title="Readings" note="Select a reading to open it in Measurements, where you can also compare two.">
          <div className="ref-readings">
            {measurements.map((m) => <MeasurementCard key={m.id} measurement={m} density="compact" treatment="instrument" openHref={focusHref("nodes", node.id, m.id)} />)}
          </div>
        </Section>
      )}
      {node.cameraView && (
        <Section title="Camera">
          <CameraCard camera={node.cameraView} />
        </Section>
      )}
      <TechnicalFacts
        title={`Connection and power · ${node.name}`}
        facts={node.facts.summary}
        details={node.facts.details}
        note="Technical facts, separate from the assessment. An online node can still report a critical reading."
      />
    </div>
  );
  const configuration = configurationBoard ?? (
    <div className="ref-stack">
      <StateNotice kind="info" title="Read-only in this reference" live={false}>
        Applied configuration from the fixture. Editing, wiring review, calibration and firmware actions belong to the management packet (P4).
      </StateNotice>
      {node.config.map((section) => <TechnicalFacts key={section.title} title={section.title} facts={section.rows} />)}
    </div>
  );
  return (
    <div className="ref-page">
      <BoardHead crumbs={crumbs}>{action}</BoardHead>
      <HubNotice world={world} />
      {lead}
      <Tabs
        label={`${node.name} views`}
        selectedId={tabs.tab}
        onSelect={tabs.onTab}
        tabs={[
          { id: "overview", label: "Overview", content: overview },
          ...(hasSensors
            ? [{
                id: "measurements",
                label: "Measurements",
                content: (
                  <>
                    {episode?.panel}
                    {(!episode || episode.available) && (
                      <MeasurementBoard
                        label={`${node.name} measurements`}
                        measurements={measurements}
                        filters
                        compare
                        timeZone={FIXTURE_TIME_ZONE}
                        {...board}
                      />
                    )}
                  </>
                ),
              }]
            : []),
          { id: "configuration", label: "Configuration", content: configuration },
        ]}
      />
    </div>
  );
}

export function NotFoundBoard() {
  return (
    <div className="ref-page">
      <h1 id={PAGE_TITLE_ID} tabIndex={-1} className="ref-section__title">Not found</h1>
      <StateNotice kind="error" title="This destination does not exist in the reference" live={false}>
        <a className="ref-link" href="#/">Return Home</a>
      </StateNotice>
    </div>
  );
}
