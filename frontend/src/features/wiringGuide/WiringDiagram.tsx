import { BoardArtwork } from "./BoardArtwork";
import { hasBoardArtwork } from "./boardGeometry";
import { SensorArtwork } from "./SensorArtwork";
import type { VisualDevice, VisualGuideModel, VisualPart, VisualSharedNet } from "./model";

type Props = {
  model: VisualGuideModel;
  activeDeviceKey: string | null;
};

/**
 * The single diagram renderer. Full Plan passes null; walkthrough passes one
 * instance key. The markup and topology stay mounted and only emphasis moves.
 */
export function WiringDiagram({ model, activeDeviceKey }: Props) {
  const supported = hasBoardArtwork(model.board.referenceLayout);
  const activeName = model.devices.find((device) => device.instanceKey === activeDeviceKey)?.title;

  return (
    <section
      className="wg-diagram"
      data-presentation={activeDeviceKey ? "walkthrough" : "full"}
      aria-labelledby="wg-diagram-title"
      aria-describedby="wg-diagram-description"
    >
      <h3 id="wg-diagram-title" className="ob-sr-only">
        {activeName ? `Wiring diagram highlighting ${activeName}` : "Complete wiring diagram"}
      </h3>
      <p id="wg-diagram-description" className="ob-sr-only">
        The same complete plan remains visible in both views. Each sensor terminal is paired with the exact printed board label or shared connection from the Hub wiring plan.
      </p>

      <div className="wg-board-panel">
        <div className="wg-section-kicker">Your board</div>
        <h3>{model.board.displayName}</h3>
        {supported && model.board.referenceLayout ? (
          <BoardArtwork
            referenceLayout={model.board.referenceLayout}
            displayName={model.board.displayName}
            connectedLabels={model.board.connectedLabels}
          />
        ) : (
          <div className="wg-board-fallback" role="note">
            <strong>Visual wiring guide is not available for this board layout yet.</strong>
            <span>Use the labeled wiring list below. It comes directly from this plan.</span>
          </div>
        )}
        <p className="wg-board-caption">Match these highlighted names to the labels printed beside the board holes.</p>
      </div>

      <div className="wg-infrastructure" aria-label="Shared connections">
        {model.buses.map((bus) => {
          const relevant = activeDeviceKey === null || bus.memberKeys.includes(activeDeviceKey);
          return (
            <div key={bus.busId} className={`wg-shared-card ${relevant ? "" : "wg-item--dim"}`}>
              <div className="wg-shared-icon" aria-hidden="true">↔</div>
              <div>
                <h4>{bus.memberNames.length > 1 ? "Two shared signal connections" : "Two signal connections"}</h4>
                <p>
                  {bus.memberNames.length > 1
                    ? <>{bus.memberNames.join(" and ")} share <strong>{bus.lineLabels[0]}</strong> and <strong>{bus.lineLabels[1]}</strong>.</>
                    : <>Connect {bus.memberNames[0]} to <strong>{bus.lineLabels[0]}</strong> and <strong>{bus.lineLabels[1]}</strong>.</>}
                </p>
                <div className="wg-bus-lines" aria-hidden="true">
                  {bus.lineLabels.map((label) => <span key={label}><i />{label}<i /></span>)}
                </div>
              </div>
            </div>
          );
        })}
        {model.nets.map((net) => (
          <SharedNetCard key={net.netId} net={net} activeDeviceKey={activeDeviceKey} />
        ))}
      </div>

      <div className="wg-device-grid">
        {model.devices.map((device, index) => (
          <DeviceCard
            key={device.instanceKey}
            device={device}
            number={index + 1}
            dimmed={activeDeviceKey !== null && activeDeviceKey !== device.instanceKey}
          />
        ))}
      </div>
    </section>
  );
}

function SharedNetCard({ net, activeDeviceKey }: { net: VisualSharedNet; activeDeviceKey: string | null }) {
  const relevant = activeDeviceKey === null || net.memberKeys.includes(activeDeviceKey);
  const name = net.kind === "ground" ? "Ground" : net.boardLabel;
  return (
    <div className={`wg-shared-card ${relevant ? "" : "wg-item--dim"}`} data-distribution-required={net.distributionRequired}>
      <div className="wg-shared-icon" aria-hidden="true">{net.distributionRequired ? "⑂" : "●"}</div>
      <div>
        <h4>
          {net.distributionRequired
            ? `${name} shared connection point`
            : net.fanout > 1
              ? `Shared ${name} connection`
              : `${name} connection`}
        </h4>
        {net.distributionRequired ? (
          <p>
            One <strong>{net.boardLabel}</strong> board connection branches to {net.fanout} wires. Use a breadboard, terminal block, or splitter to join them safely.
          </p>
        ) : (
          <p>Connect these terminals to <strong>{net.boardLabel}</strong>.</p>
        )}
        <div className="wg-branch" aria-label={`${name}: ${net.members.map((member) => `${member.deviceName} ${member.terminal}`).join(", ")}`}>
          <span className="wg-branch-board">Board {net.boardLabel}</span>
          <span className="wg-branch-trunk" aria-hidden="true" />
          <span className="wg-branch-point">
            {net.distributionRequired ? "Shared connection point" : net.fanout > 1 ? "Shared connection" : "Connection point"}
          </span>
          <span className="wg-branch-members">
            {net.members.map((member) => (
              <span key={`${member.instanceKey}-${member.terminal}`}>{member.deviceName} · {member.terminal}</span>
            ))}
          </span>
        </div>
      </div>
    </div>
  );
}

function DeviceCard({ device, number, dimmed }: { device: VisualDevice; number: number; dimmed: boolean }) {
  return (
    <article className={`wg-device-card ${dimmed ? "wg-item--dim" : ""}`} data-device-key={device.instanceKey}>
      <div className="wg-device-head">
        <span className="wg-device-number">{number}</span>
        <div>
          <h3>{device.title}</h3>
          <p>Your module may look slightly different — match the printed terminal labels.</p>
        </div>
      </div>
      <div className="wg-device-body">
        <SensorArtwork family={device.family} title={device.title} terminals={device.terminals} />
        <div className="wg-terminal-list" aria-label={`${device.title} connections`}>
          {device.terminals.map((terminal) => (
            <div key={terminal.terminal} className={`wg-terminal wg-terminal--${terminal.targetKind}`}>
              <span className="wg-terminal-source">
                <strong>{terminal.terminal}</strong>
                {terminal.altLabels.length > 0 && <small>also {terminal.altLabels.join(" / ")}</small>}
              </span>
              <span className="wg-wire" aria-hidden="true"><i /><i /></span>
              <span className="wg-terminal-target">{terminal.targetLabel}</span>
            </div>
          ))}
        </div>
      </div>
      {device.parts.map((part) => <ExternalPart key={part.partId} part={part} />)}
    </article>
  );
}

function ExternalPart({ part }: { part: VisualPart }) {
  return (
    <div className="wg-part" data-required={part.required}>
      <div className="wg-resistor" aria-hidden="true">
        <span>{part.endpointLabels[0]}</span>
        <svg viewBox="0 0 120 24"><path d="M0 12h20l8-8 12 16 12-16 12 16 12-16 12 8h32" /></svg>
        <span>{part.endpointLabels[1]}</span>
      </div>
      <div>
        <strong>{part.description}{part.required ? " · Required" : ""}</strong>
        <p>{part.instruction}</p>
      </div>
    </div>
  );
}
