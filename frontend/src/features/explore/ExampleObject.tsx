import { useLayoutEffect, useRef } from "react";
import { Breadcrumbs, SpatialLayout } from "../../design-system/layout/AppShell";
import { Tabs } from "../../design-system/primitives/Tabs";
import { MeasurementBoard, type BoardView } from "../../design-system/product/MeasurementBoard";
import { CameraCard, ObjectCard, TechnicalFacts, VisualAnchor } from "../../design-system/product/ObjectViews";
import type { MeasurementPresentation } from "../../design-system/product/types";
import { Artwork, Illustration } from "../illustrations/Artwork";
import { boardProfileMotif } from "../illustrations/catalog";
import { EpisodePanel } from "../journal/EpisodePanel";
import { ReadingSummary, Section } from "../nodes/DetailSections";
import "../nodes/ReadingsTab.css";
import { exampleHistory, exampleTime, exampleZone, gardens, nodes, systems } from "./exampleBook";
import { targetsFor, type ExamplePage } from "./exampleNavigation";

type Page = Extract<ExamplePage, { id: string }>;
type Device = typeof nodes[number];
type System = typeof systems[number];

// Authored example facts. No rollup, connection check or receipt events.
const normal = { state: "ok", reason: "Monitored readings are within configured limits." } as const;
const media = { state: "not_assessed", reason: "Camera only · no sensor channels" } as const;
const count = (n: number, label: string) => n + " " + label + (n === 1 ? "" : "s");

// Authored equipment for the household. Never infer capabilities from art.
const equipment: Record<string, { profile: string; power: string }> = {
  "reservoir-node": { profile: "bp_devkit30", power: "Wired" },
  "ph-node-b": { profile: "bp_devkit30", power: "Wired" },
  "ec-node": { profile: "bp_devkit38", power: "Wired" },
  "nft-node": { profile: "bp_devkit30", power: "Wired" },
  "climate-node": { profile: "bp_firebeetle", power: "Battery" },
  "terrace-camera": { profile: "bp_esp32cam", power: "Wired" },
  "bed-node": { profile: "bp_devkit30", power: "Wired" },
  "weather-node": { profile: "bp_firebeetle", power: "Battery" },
};
const board = (node: Device) => boardProfileMotif(equipment[node.id].profile);

function SystemCard({ system }: { system: System }) {
  const members = targetsFor("system", system.id);
  const channels = members.flatMap(n => n.channels);
  return <ObjectCard layout="row" illustration={<Illustration kind="system" imageId={system.imageId} />} object={{
    kind: "system", id: system.id, name: system.name, href: "#/systems/" + system.id,
    art: "raised_bed", assessment: normal,
    context: count(members.length, "node") + " · " + count(channels.length, "channel"),
  }} />;
}

function NodeCard({ node, parent }: { node: Device; parent: string }) {
  return <ObjectCard layout={node.system ? "stacked" : "row"} illustration={<Artwork item={board(node)} />}
    object={{
      kind: "node", id: node.id, name: node.name, href: "#/nodes/" + node.id,
      art: "node_generic", assessment: node.camera ? media : normal,
      context: parent + " · " + (node.camera ? "camera" : count(node.channels.length, "channel")),
      preview: { label: "Board", value: board(node).label },
    }} />;
}

function Configuration({ node, garden, system }: { node: Device; garden: string; system?: string }) {
  return (
    <div className="detail-stack">
      <TechnicalFacts title="Identity and assignment" note="Demo · Read only" facts={[
        { label: "Name", value: node.name },
        { label: "Garden", value: garden },
        { label: "System", value: system ?? "None · direct garden node" },
        { label: "Board profile", value: board(node).label },
      ]} />
      {node.camera
        ? <TechnicalFacts title="Camera" facts={[{ label: "Snapshots", value: "No example image available" }]} />
        : <TechnicalFacts title="Sensor channels" facts={node.channels.map(c => ({
            label: c.name,
            value: c.limits ? `Limits ${c.limits.display} ${c.unit}`.trim()
              : c.kind === "water_level_switch" ? "Binary switch" : "No limits configured",
          }))} />}
    </div>
  );
}

function inPeriod(channel: MeasurementPresentation, period: Page["period"]) {
  const { history } = channel;
  if (!history || !period || period === "24h") return channel;
  const start = exampleTime - (period === "6h" ? 6 : 1) * 3_600_000;
  return { ...channel, history: { ...history, label: period + " · Example day", start,
    points: history.points.filter(p => p.t >= start) } };
}

function Readings({ page, members, path }: { page: Page; members: Device[]; path: string }) {
  const period = page.period ?? "24h";
  const channels = members.flatMap(n => n.channels);
  const selected = channels.filter(c => c.id === page.focus || c.id === page.compare);
  const visible = selected.length ? selected : channels;
  const episode = page.episode && exampleHistory().find(item => item.item_id === page.episode);
  const view: BoardView = { focusId: page.focus, compareId: page.compare,
    quantity: page.quantity, needsAction: page.action === "1" };

  function update(next: BoardView, range = period) {
    const query = new URLSearchParams({ tab: "measurements" });
    if (next.focusId) query.set("focus", next.focusId);
    if (next.compareId) query.set("compare", next.compareId);
    if (next.quantity) query.set("quantity", next.quantity);
    if (next.needsAction) query.set("action", "1");
    if (page.episode && next.focusId === page.focus && !next.compareId) query.set("episode", page.episode);
    if (range !== "24h") query.set("period", range);
    const destination = path + "?" + query;
    // Board controls refine the same entry. Preserve a historical episode
    // on Back when the visitor switches to a current comparison.
    if (page.episode && next.compareId) window.location.assign(destination);
    else window.location.replace(destination);
  }

  const groups = page.kind === "garden" ? [
    ...systems.filter(s => s.garden === page.id),
    { id: null, name: "Direct garden nodes" },
  ].map(s => ({ id: s.id ?? "direct", label: s.name,
    measurementIds: members.filter(n => n.system === s.id).flatMap(n => n.channels.map(c => c.id)) })) : undefined;

  return (
    <section className="nd-readings" aria-label="Reading history">
      <div className="nd-readings-toolbar">
        <div>
          <h2>Readings</h2>
          <p>Example · 18 June 2026 · 16:00 Berlin</p>
        </div>
        {visible.some(c => c.history) && (
          <div className="nd-readings-ranges" role="group" aria-label="History time range">
            {(["1h", "6h", "24h"] as const).map(range => (
              <button key={range} type="button" className={period === range ? "is-active" : ""}
                aria-pressed={period === range} onClick={() => update(view, range)}>{range}</button>
            ))}
          </div>
        )}
      </div>
      {episode && episode.item_type === "alert" && selected.length === 1 && (
        <EpisodePanel item={episode} name={selected[0].name} unit={selected[0].unit} history={selected[0].history} />
      )}
      {visible.some(c => c.kind === "soil_moisture") && (
        <p className="ngds-helper">Soil moisture is relative to this probe’s dry and wet reference points.</p>
      )}
      <MeasurementBoard label="Measurements" measurements={channels.map(c => inPeriod(c, period))}
        filters compare groups={groups} headingLevel={2} timeZone={exampleZone} view={view} onViewChange={update} />
      {page.kind !== "node" && selected.length > 0 && (
        <div className="detail-actions">
          {selected.map(c => {
            const source = members.find(n => n.channels.includes(c))!;
            return <a key={c.id} className="detail-link" href={`#/nodes/${source.id}?focus=${c.id}&period=${period}`}>
              Open {c.name} on {source.name}
            </a>;
          })}
        </div>
      )}
    </section>
  );
}

/** Scope and channel IDs have already been resolved against the local book. */
export function ExampleObject({ page, homeHref }: { page: Page; homeHref: string }) {
  const members = targetsFor(page.kind, page.id);
  const node = page.kind === "node" ? members[0] : undefined;
  const system = systems.find(s => s.id === (page.kind === "system" ? page.id : node?.system));
  const garden = gardens.find(g => g.id === (page.kind === "garden" ? page.id : system?.garden ?? node?.garden))!;
  const name = node?.name ?? system?.name ?? garden.name;
  const tab = page.focus ? "measurements" : page.tab ?? "overview";
  const path = "#/" + page.kind + "s/" + page.id;
  const children = systems.filter(s => s.garden === garden.id);
  const rows = system ? members : members.filter(n => !n.system);
  const camera = rows.find(n => n.camera);
  const channels = members.flatMap(n => n.channels);
  const overview = useRef<HTMLDivElement>(null);
  const opener = useRef<string | undefined>(undefined);
  useLayoutEffect(() => {
    if (tab === "overview" && opener.current) {
      const link = Array.from(overview.current?.querySelectorAll<HTMLElement>("[data-open-id]") ?? [])
        .find(el => el.dataset.openId === opener.current);
      opener.current = undefined;
      link?.focus();
    }
  }, [tab]);

  const summary = (
    <div className="detail-stack" ref={overview} onClick={event => {
      opener.current = (event.target as Element).closest<HTMLElement>("[data-open-id]")?.dataset.openId;
    }}>
      {page.kind === "garden" && (
        <Section title="Systems">
          <div className="detail-cards" data-layout="row">
            {children.map(s => <SystemCard key={s.id} system={s} />)}
          </div>
        </Section>
      )}
      {page.kind !== "garden" && channels.length > 0 && (
        <ReadingSummary node={!!node} measurements={node ? channels : channels.slice(0, 4)}
          href={id => path + "?focus=" + id} />
      )}
      {!node && rows.length > 0 && (
        <Section title={system ? "Nodes" : "Direct garden nodes"}
          note={system ? undefined : "Assigned to the Garden without a System. Their placement and coverage are not implied."}>
          <div className="detail-cards" data-layout={system ? undefined : "row"}>
            {rows.map(n => <NodeCard key={n.id} node={n} parent={system?.name ?? garden.name + " · direct node"} />)}
          </div>
        </Section>
      )}
      {camera && (
        <Section title={node ? "Camera" : "Garden camera"}>
          <CameraCard camera={{ name: camera.name, context: garden.name + " · direct node",
            state: { status: "unavailable", reason: "No example image available." } }} />
          {!node && <p><a className="detail-link" href={"#/nodes/" + camera.id}>Open {camera.name}</a></p>}
        </Section>
      )}
      {node && <TechnicalFacts title={"Technical facts · " + node.name} facts={[
        { label: "Board", value: board(node).label },
        { label: "Power policy", value: equipment[node.id].power },
      ]} details={[{ label: "Example node ID", value: node.id, mono: true }]} />}
    </div>
  );

  const description = node ? node.camera ? "Camera node · media evidence" : count(channels.length, "sensor channel")
    : system ? `System in ${garden.name} · ${count(members.length, "node")}`
    : `${count(children.length, "system")} · ${count(members.length, "node")}`;
  const anchor = (
    <VisualAnchor name={name} size="hero" headingLevel={1} nameId="page-title" description={description}
      art={node ? "node_generic" : system ? "raised_bed" : "garden_soil"} assessment={node?.camera ? media : normal}
      illustration={node ? <Artwork item={board(node)} large detail />
        : <Illustration kind={system ? "system" : "garden"} imageId={system?.imageId ?? garden.imageId} large />} />
  );
  return (
    <SpatialLayout mode="detail" anchorKey={page.kind + ":" + page.id}
      anchor={node ? <div className="detail-node-anchor">{anchor}</div> : anchor}>
      <div className="detail-page">
        <header className="detail-board-head">
          <Breadcrumbs items={[
            { label: "Home", href: homeHref },
            { label: garden.name, href: "#/gardens/" + garden.id },
            ...(system ? [{ label: system.name, href: "#/systems/" + system.id }] : []),
            ...(node ? [{ label: node.name }] : []),
          ]} />
        </header>
        <Tabs label={name + " views"} selectedId={tab} onSelect={id => {
          opener.current = undefined;
          window.location.replace(id === "overview" ? path : path + "?tab=" + id);
        }} tabs={[
          { id: "overview", label: "Overview", content: tab === "overview" ? summary : null },
          ...(channels.length ? [{ id: "measurements", label: "Measurements", content: tab === "measurements"
            ? <Readings page={page} members={members} path={path} /> : null }] : []),
          ...(node ? [{ id: "configuration", label: "Configuration", content: tab === "configuration"
            ? <Configuration node={node} garden={garden.name} system={system?.name} /> : null }] : []),
        ]} />
      </div>
    </SpatialLayout>
  );
}
