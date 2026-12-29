/**
 * Start growing (UX W09B.3): Node-first by default, with an optional
 * Garden-first path, and three hardware paths recommended from evidence.
 *
 * Owner revision P3-OE2 (Hardware Entry, PROVISIONAL): a compact
 * landing-style composition. Each path is one directly selectable card
 * (icon, title, one sentence, factual indicator, chevron) with a
 * separate "Connection details" disclosure beside it, never inside it,
 * so expanding details neither selects nor navigates. Selecting only
 * moves to discovery; nothing is installed until the board is confirmed
 * and the person agrees.
 */
import { useDraftGuard } from "../../shared/useDraftGuard";
import { gardenLabel } from "../model/gardenLabel";
import { useId, useState, type ReactNode } from "react";
import { ChevronRight, Laptop, Server, Wifi } from "lucide-react";
import { Button, SchematicArt, StateNotice, TextField } from "../../../src/design-system";
import type { Location } from "../../daily/router";
import { hub, type HubState } from "../hub";
import { RECOMMENDATION_REASON, pathOptions, unprovisionedNodes, type PathOption } from "../model/hardware";
import { newDraft, type Draft, type HardwarePath } from "../session";
import { Title } from "./common";
import { go } from "../nav";

const ICON: Record<HardwarePath, ReactNode> = {
  hub_usb: <Server aria-hidden="true" />,
  browser_usb: <Laptop aria-hidden="true" />,
  running: <Wifi aria-hidden="true" />,
};

export function StartScreen({ state, draft, setDraft, location, firstRun }: { state: HubState; draft: Draft; setDraft: (d: Draft) => void; location: Location; firstRun: boolean }) {
  const origin = location.params.garden ? { gardenId: location.params.garden, systemId: location.params.system } : draft.origin;
  const originGarden = state.installation.gardens.find((g) => g.id === origin.gardenId);
  const options = pathOptions(state.hardware.connection, unprovisionedNodes(state).length);
  const choose = (path: HardwarePath) => {
    const base = draft.nodeId || draft.origin.gardenId !== origin.gardenId ? newDraft(origin) : draft;
    setDraft({ ...base, path });
    go("#/setup/discover");
  };
  return (
    <div className="ref-workspace ref-hwentry">
      <div className="ref-hwentry__hero">
        <div className="ref-hwentry__art" aria-hidden="true">
          <span className="ref-hwentry__float"><SchematicArt art="node" decorative /></span>
        </div>
        <Title lead="How would you like to get started?">
          {firstRun ? "Let's connect your first node." : "Let's connect a node."}
        </Title>
        {originGarden && <p className="ngds-helper ref-hwentry__origin">It will go into {gardenLabel(originGarden, state.installation.gardens)}; you can change that while you set it up.</p>}
      </div>
      <ul className="ref-hwentry__options" aria-label="How is your board connected?">
        {options.map((o) => <PathCard key={o.id} option={o} onChoose={choose} />)}
      </ul>
      {firstRun && (
        <p className="ref-secondary-path ref-hwentry__secondary">
          <a className="ref-link" href="#/start/garden">I'd rather create a garden first.</a>
        </p>
      )}
    </div>
  );
}

/** One hardware path; also the USB reinstall entry of P4.2 (decision D-6). */
export function PathCard({ option: o, onChoose }: { option: PathOption; onChoose: (path: HardwarePath) => void }) {
  const id = useId();
  const unavailable = !o.available;
  return (
    <li className="ref-conn" data-path={o.id} data-recommended={o.recommended || undefined} data-available={o.available}>
      <button
        type="button"
        className="ref-conn__card"
        aria-disabled={unavailable || undefined}
        aria-labelledby={`${id}-title`}
        aria-describedby={[o.recommended && `${id}-tag`, `${id}-summary`, o.indicator && `${id}-indicator`].filter(Boolean).join(" ")}
        onClick={() => { if (!unavailable) onChoose(o.id); }}
      >
        <span className="ref-conn__icon">{ICON[o.id]}</span>
        <span className="ref-conn__text">
          <span className="ref-conn__head">
            <span className="ref-conn__title" id={`${id}-title`}>{o.title}</span>
            {o.recommended && <span className="ref-conn__tag" id={`${id}-tag`}>Suggested</span>}
          </span>
          <span className="ref-conn__summary" id={`${id}-summary`}>{o.summary}</span>
          {o.indicator && <span className="ref-conn__indicator" id={`${id}-indicator`} data-tone={o.indicator.tone}>{o.indicator.text}</span>}
        </span>
        <ChevronRight className="ref-conn__chevron" aria-hidden="true" />
      </button>
      <details className="ref-conn__details">
        <summary>Connection details<span className="ngds-sr-only">: {o.title}</span></summary>
        <div className="ref-conn__details-body">
          <p>{o.body}</p>
          <p className="ref-conn__evidence">{o.evidence}</p>
          {o.recommended && <p>{RECOMMENDATION_REASON[o.id]}</p>}
          <ul className="ref-list">
            {o.requirements.map((r) => <li key={r}>{r}</li>)}
          </ul>
        </div>
      </details>
    </li>
  );
}

export function GardenFirstScreen({ connected, onCreated }: { connected: boolean; onCreated: (id: string) => void }) {
  const [name, setName] = useState("");
  const guard = useDraftGuard(name !== "");
  return (
    <div className="ref-workspace ref-narrow">
      <Title lead="A Garden is a place you grow in: a balcony, a greenhouse, a raised bed. You can add nodes to it whenever you're ready.">Create a garden</Title>
      <TextField label="Garden name" onFocus={guard.remember} value={name} onChange={(e) => setName(e.target.value)} placeholder="Kitchen Garden" />
      {connected ? <StateNotice kind="info" title="Saved right away" live={false}>Creating the Garden saves it on your hub immediately.</StateNotice>
        : <StateNotice kind="info" title="Garden not sent">Reconnect, then choose Create garden.</StateNotice>}
      <div className="ref-actions">
        <Button variant="primary" disabled={!connected || !name.trim()} onClick={() => { const id = hub.createGarden(name.trim()); if (id) { guard.finish(); onCreated(id); } }}>Create garden</Button>
        <a className="ref-link" href="#/start">Add a node instead</a>
      </div>
      {guard.decision}
    </div>
  );
}
