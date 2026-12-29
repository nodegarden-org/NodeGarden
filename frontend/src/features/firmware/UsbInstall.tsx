import type { ReactNode } from "react";
import { useSearchParams } from "react-router-dom";
import { useFlashContext } from "../../hooks/useFirmware";
import { useFleet } from "../../hooks/useFleet";
import { Button, ButtonLink } from "../../design-system/primitives/Button";
import { StateNotice } from "../../design-system/primitives/StateNotice";
import { HardwareHeader } from "../nodes/HardwareHeader";
import { HubDirectFlash } from "./HubDirectFlash";
import { WebSerialFlash } from "./WebSerialFlash";
import { useOtaRead } from "./firmwareMemory";
import type { FlashContext } from "../../api/firmware";

export function UsbInstall() {
  const [params] = useSearchParams();
  const nodeId = params.get("reinstall_node");
  const fleet = useFleet();
  const flash = useFlashContext();
  const data = flash.data;
  return (
    <div className="hw-workspace hw-workshop" data-firmware={nodeId === null ? "usb" : "reinstall"}>
      <HardwareHeader counts={fleet.counts} historical={fleet.countsHistorical} attention={{ view: "firmware" }} />
      {!data && flash.isLoading && <StateNotice kind="loading" title="Loading flash context…" />}
      {flash.isError && (
        <StateNotice kind="unavailable" title="Unable to check USB installation" action={<Button onClick={() => flash.refetch()}>Check again</Button>}>
          {flash.error.message}
        </StateNotice>
      )}
      {data && (
        <>
          <div className="fw-info-bar ng-card">
            <FirmwareFact label="Firmware"><strong>{data.firmware_version || "None available"}</strong></FirmwareFact>
            <FirmwareFact label="Build"><code>{data.firmware_build_hash || "—"}</code></FirmwareFact>
            <FirmwareFact label="Wi-Fi"><strong>{data.wifi_ssid || "Not configured"}</strong></FirmwareFact>
          </div>
          <section className="fw-section ng-card" aria-labelledby="fw-install">
            <div className="fw-section-heading">
              <h2 id="fw-install">{nodeId !== null ? "Reinstall firmware over USB" : "Install firmware over USB"}</h2>
              <p>Plug the Node into this hub with a USB cable, then fill in the details below.</p>
            </div>
            {nodeId !== null
              ? <Reinstall key={nodeId} nodeId={nodeId} context={data} />
              : <HubDirectFlash context={data} />}
          </section>
          {nodeId === null && (
            <section className="fw-section ng-card" aria-labelledby="fw-other-methods">
              <div className="fw-section-heading">
                <h2 id="fw-other-methods">Install from this browser</h2>
                <p>Use this when the Node cannot be plugged into the hub itself.</p>
              </div>
              {"serial" in navigator
                ? <WebSerialFlash context={data} />
                : <p className="fp-empty">This browser has no Web Serial support. Chrome or Edge on a desktop computer can flash a Node directly.</p>}
            </section>
          )}
        </>
      )}
      <div className="hw-actions"><ButtonLink href="/firmware">Back to firmware</ButtonLink></div>
    </div>
  );
}

// Only the hub-direct path accepts a specific node_id and checks it before
// erasure. A browser flash is not an identity-checked reinstall.
function Reinstall({ nodeId, context }: { nodeId: string; context: FlashContext }) {
  const [params] = useSearchParams();
  const read = useOtaRead(null);
  const node = read.status?.nodes.find((n) => n.node_id === nodeId);
  // An existing session still needs its progress and terminal result.
  if (!params.get("flash_session")) {
    if (read.loading) return <StateNotice kind="loading" title="Checking this node…" />;
    if (!read.live) {
      return (
        <StateNotice kind="unavailable" title="Your hub isn’t answering" action={<Button onClick={read.refresh}>Check again</Button>}>
          Check the node’s update status before reinstalling.
        </StateNotice>
      );
    }
    if (!node) return <StateNotice kind="unavailable" title="Your hub doesn't list this node." />;
    if (node.pending_ota) {
      return (
        <StateNotice kind="waiting" title={node.pending_ota.state_class === "active" ? "Updating firmware." : "Update outcome unknown."}
          action={<ButtonLink href={`/firmware/node/${encodeURIComponent(nodeId)}`}>View update</ButtonLink>}>
          Wait for your hub to confirm the outcome before reinstalling.
        </StateNotice>
      );
    }
  }
  return <HubDirectFlash context={context} reinstallNodeId={nodeId} reinstallNodeName={node?.name ?? null} />;
}

function FirmwareFact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="fw-fact">
      <span>{label}</span>
      {children}
    </div>
  );
}
