import { useEffect, useMemo, useRef, useState } from "react";
import type { WiringPlan } from "../../api/wiringPlan";
import { WiringDiagram } from "./WiringDiagram";
import { buildVisualGuideModel, walkthroughDeviceKeys, type VisualDevice } from "./model";

type Props = { plan: WiringPlan };

export function WiringGuide({ plan }: Props) {
  const model = useMemo(() => buildVisualGuideModel(plan), [plan]);
  const sequence = walkthroughDeviceKeys(model);
  const [mode, setMode] = useState<"full" | "walkthrough">("full");
  const [walkthroughIndex, setWalkthroughIndex] = useState(0);
  const walkthroughHeading = useRef<HTMLHeadingElement>(null);
  const walkthroughButton = useRef<HTMLButtonElement>(null);
  const activeKey = mode === "walkthrough" ? sequence[walkthroughIndex] ?? null : null;
  const activeDevice = model.devices.find((device) => device.instanceKey === activeKey) ?? null;

  useEffect(() => {
    if (mode === "walkthrough") walkthroughHeading.current?.focus();
  }, [mode, walkthroughIndex]);

  function enterWalkthrough() {
    setWalkthroughIndex(0);
    setMode("walkthrough");
  }

  function exitWalkthrough() {
    setMode("full");
    requestAnimationFrame(() => walkthroughButton.current?.focus());
  }

  return (
    <div className="wg-root">
      <div className="wg-toolbar" aria-label="Wiring guide view">
        <div>
          <span className="wg-mode-label">Showing</span>
          <strong>{mode === "full" ? "Complete finished setup" : `Step ${walkthroughIndex + 1} of ${sequence.length}`}</strong>
        </div>
        {mode === "full" ? (
          <button ref={walkthroughButton} type="button" className="ob-btn ob-btn--secondary" onClick={enterWalkthrough}>
            Walk me through it
          </button>
        ) : (
          <button type="button" className="ob-btn ob-btn--secondary" onClick={exitWalkthrough}>
            Show full plan
          </button>
        )}
      </div>

      {mode === "walkthrough" && activeDevice && (
        <section className="wg-walkthrough" aria-live="polite">
          <div>
            <span className="wg-section-kicker">Connect this physical item</span>
            <h3 ref={walkthroughHeading} tabIndex={-1}>{activeDevice.title}</h3>
            <DeviceInstructions device={activeDevice} />
          </div>
          <div className="wg-walkthrough-nav">
            <button
              type="button"
              className="ob-btn ob-btn--secondary"
              disabled={walkthroughIndex === 0}
              onClick={() => setWalkthroughIndex((index) => Math.max(0, index - 1))}
            >
              Previous
            </button>
            {walkthroughIndex < sequence.length - 1 ? (
              <button
                type="button"
                className="ob-btn ob-btn--primary"
                onClick={() => setWalkthroughIndex((index) => Math.min(sequence.length - 1, index + 1))}
              >
                Next sensor
              </button>
            ) : (
              <button type="button" className="ob-btn ob-btn--primary" onClick={exitWalkthrough}>
                Finish walkthrough
              </button>
            )}
          </div>
        </section>
      )}

      <WiringDiagram model={model} activeDeviceKey={activeKey} />

      <section className="wg-text-guide" aria-labelledby="wg-list-title">
        <div className="wg-text-guide-head">
          <div>
            <span className="wg-section-kicker">Accessible wiring list</span>
            <h3 id="wg-list-title">Every connection in words</h3>
          </div>
          <p>This list and the diagram come from the same plan.</p>
        </div>
        <ol className="wg-text-devices">
          {model.devices.map((device) => (
            <li key={device.instanceKey}>
              <h4>{device.title}</h4>
              <DeviceInstructions device={device} />
            </li>
          ))}
        </ol>
        {(model.buses.length > 0 || model.nets.length > 0) && (
          <section className="wg-text-shared" aria-labelledby="wg-shared-title">
            <h4 id="wg-shared-title">Shared connections</h4>
            <ul>
              {model.buses.map((bus) => (
                <li key={bus.busId}>
                  {bus.memberNames.length > 1
                    ? `${bus.memberNames.join(" and ")} share ${bus.lineLabels[0]} and ${bus.lineLabels[1]}.`
                    : `Connect ${bus.memberNames[0]} to ${bus.lineLabels[0]} and ${bus.lineLabels[1]}.`}
                </li>
              ))}
              {model.nets.map((net) => (
                <li key={net.netId}>
                  {net.members.map((member) => `${member.deviceName} ${member.terminal}`).join(", ")} connect to {net.boardLabel}.
                  {net.distributionRequired ? " Join them at a shared connection point before the single board connection." : ""}
                </li>
              ))}
            </ul>
          </section>
        )}
      </section>

      <details className="wg-details">
        <summary>Hardware details</summary>
        <div className="wg-details-grid">
          <div><span>Board layout</span><strong>{model.board.referenceLayout ?? "No reference artwork"}</strong></div>
          <div><span>Plan version</span><strong>{plan.planner_version}</strong></div>
          {model.devices.map((device) => (
            <div key={device.instanceKey}>
              <span>{device.title}</span>
              <strong>{device.displayName}</strong>
              <small>{device.terminals.map((terminal) => terminal.technicalLabel).filter(Boolean).join(" · ")}</small>
            </div>
          ))}
        </div>
      </details>
    </div>
  );
}

function DeviceInstructions({ device }: { device: VisualDevice }) {
  return (
    <ul className="wg-instructions">
      {device.terminals.map((terminal) => (
        <li key={terminal.terminal} className={`wg-instruction--${terminal.targetKind}`}>
          {terminal.instruction}
        </li>
      ))}
      {device.parts.map((part) => <li key={part.partId}><strong>{part.instruction}</strong></li>)}
    </ul>
  );
}
