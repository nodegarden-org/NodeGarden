import { useState } from "react";
import { Button, Checkbox, SelectField, type HubConnectivity } from "../../src/design-system";
import type { ReferenceParams } from "./DailyApp";
import { WORLD_SCENARIOS, type NodeRecord, type WorldScenarioId } from "./world";

/**
 * Reference tooling, visibly outside the product: fixture scenario,
 * reduced-motion simulation, showcase autoplay, the simulated receipt
 * event that drives Living Circuit, and the way back to the P1 gallery.
 */
export function ReferenceBand({
  params,
  setParams,
  node,
  hub,
  onReceipt,
  lastReceipt,
}: {
  params: ReferenceParams;
  setParams: (p: ReferenceParams) => void;
  node?: NodeRecord;
  hub: HubConnectivity;
  onReceipt: (nodeId: string, count: number) => void;
  lastReceipt: number;
}) {
  const [open, setOpen] = useState(false);
  const scenarioLabel = WORLD_SCENARIOS.find((s) => s.id === params.scenario)?.label;
  const receiptReason = !node ? undefined
    : node.camera ? "Camera node: no sensor receipt path (camera motion needs its own qualification)."
      : hub === "unavailable" ? "Hub unavailable: a receipt could not be genuine."
        : !node.receiptCapable ? "No current reading on this node: a receipt would contradict the evidence."
          : undefined;

  return (
    <div className="ref-band" role="region" aria-label="Reference controls">
      <p className="ref-band__note">
        <strong>Connected reference · P2</strong> · fixture data · no hub connection, device commands or configuration writes
      </p>
      {node && (
        <div className="ref-band__receipt">
          <Button variant="secondary" disabled={!!receiptReason} onClick={() => onReceipt(node.id, 1)}>
            Simulate reading receipt
          </Button>
          <Button variant="ghost" disabled={!!receiptReason} onClick={() => onReceipt(node.id, 3)}>
            Simulate burst ×3
          </Button>
          <span className="ngds-helper" role="status">
            {receiptReason ?? (lastReceipt ? `Simulated receipt #${lastReceipt} for ${node.name} · no data changed` : "Simulation only; Living Circuit stays idle until a receipt.")}
          </span>
        </div>
      )}
      <details className="ref-band__controls" open={open} onToggle={(e) => setOpen((e.target as HTMLDetailsElement).open)}>
        <summary>Reference controls · <span className="ref-band__scenario">{scenarioLabel}</span></summary>
        <div className="ref-band__fields">
          <SelectField
            label="Fixture scenario"
            value={params.scenario}
            onChange={(e) => setParams({ ...params, scenario: e.target.value as WorldScenarioId })}
            options={WORLD_SCENARIOS.map((s) => ({ value: s.id, label: s.label }))}
          />
          <Checkbox label="Simulate reduced motion" checked={params.reduceMotion} onChange={(e) => setParams({ ...params, reduceMotion: e.target.checked })} />
          <Checkbox label="Showcase autoplay" checked={params.autoplay} onChange={(e) => setParams({ ...params, autoplay: e.target.checked })} />
          <a className="ref-link" href={`./index.html?theme=${params.theme}`}>P1 component gallery</a>
        </div>
      </details>
    </div>
  );
}
