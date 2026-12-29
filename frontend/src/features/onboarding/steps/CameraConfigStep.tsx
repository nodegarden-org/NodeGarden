import { Camera, ChevronDown, CircleCheck, Clock, HardDrive, Info, Video } from "lucide-react";
import type { NodeSnapshot } from "../../../api/nodeDetail";
import { Button } from "../../../design-system/primitives/Button";
import { SelectField } from "../../../design-system/primitives/Field";
import { StateNotice } from "../../../design-system/primitives/StateNotice";
import { BoardIllustration } from "../../illustrations/Illustration";
import { presentCameraStatus } from "../../nodes/cameraPresentation";
import {
  cameraSummary, intervalLabel, intervalValue, LIVE_SIZES, SNAPSHOT_INTERVAL_PRESETS, SNAPSHOT_SIZES,
} from "../../nodes/configurationModel";
import { Steps, Title } from "../hardware/common";
import type { WizardData } from "../OnboardingWizard";

type Editor = {
  data: WizardData;
  onUpdate: (patch: Partial<WizardData>) => void;
};
const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);
const sizesOf = (data: WizardData) => cameraSummary({
  snapshot_interval: data.snapshotInterval, storage_mode:data.storageMode,
  snapshot_resolution: data.snapshotResolution, stream_resolution:data.streamResolution,
});

export function CameraConfigStep({node, data, onUpdate, onNext}: Editor & {node:NodeSnapshot; onNext:() => void}) {
  const sizes = sizesOf(data);
  const evidence = presentCameraStatus({
    configured: node.camera_configured, capable: node.camera_capable, state: node.camera_state,
    failure_code: node.camera_failure_code, sensor: node.camera_sensor, observed_at: node.camera_observed_at,
    connectivity: node.connectivity_status,
  });
  return (
    <div className="fe-workspace fe-wizard fe-cam">
      <Steps current="camera"/>
      <div className="fe-hero fe-cam__hero" data-tone="neutral">
        <span className="fe-hero__art" data-art="node_camera" aria-hidden><BoardIllustration node={node} large/></span>
      </div>
      <Title lead={`${data.name.trim()} takes photos of your garden on its own and keeps them on your hub.`}>Watch your garden grow.</Title>
      {evidence.kind === "ready" && (
        <p className="fe-cam__evidence" data-camera="ready"><CircleCheck aria-hidden/> Camera started{evidence.sensor ? ` · ${evidence.sensor}` : ""}, reported by your node</p>
      )}
      {evidence.kind === "unknown" && (
        <p className="fe-cam__evidence" data-camera="not_reported"><Info aria-hidden/> Your node hasn't reported its camera yet. You'll see whether it started after setup.</p>
      )}
      {evidence.kind === "offline" && (
        <p className="fe-cam__evidence" data-camera="offline"><Info aria-hidden/> The node is out of contact. Its current camera status is unknown.</p>
      )}
      {evidence.kind === "not_supported" && (
        <p className="fe-cam__evidence" data-camera="not_supported"><Info aria-hidden/> Your node reports no camera. Check your board and firmware.</p>
      )}
      {evidence.kind === "failed" && (
        <div className="fe-cam__notice" data-camera="failed">
          <StateNotice kind="error" title={evidence.headline} live={false}>
            {evidence.explanation} {evidence.next_step} Setup can still save these settings, but the camera takes no photos until this is fixed.
          </StateNotice>
        </div>
      )}
      <ul className="fe-cam__caps" aria-label="What your camera will do">
        <li className="fe-cam__cap" data-cap="snapshots">
          <span className="fe-cam__capicon" aria-hidden><Clock/></span>
          <strong>Automatic snapshots</strong>
          <span data-interval={data.snapshotInterval}>{cap(intervalLabel(data.snapshotInterval))} · {sizes.snapshot}</span>
        </li>
        <li className="fe-cam__cap" data-cap="live">
          <span className="fe-cam__capicon" aria-hidden><Video/></span>
          <strong>Live view</strong>
          <span>When you open it · {sizes.live}</span>
        </li>
        <li className="fe-cam__cap" data-cap="storage">
          <span className="fe-cam__capicon" aria-hidden><HardDrive/></span>
          <strong>Stored on your hub</strong>
          <span>Snapshots stay on your hub</span>
        </li>
      </ul>
      <details className="fe-freq__adjust fe-cam__adjust">
        <summary>Adjust camera settings <ChevronDown aria-hidden className="fe-more__chev"/></summary>
        <CameraSettingsFields data={data} onUpdate={onUpdate}/>
      </details>
      <div className="fe-wizard__next fe-wizard__next--block">
        <Button variant="primary" block onClick={onNext}>Continue to review</Button>
      </div>
    </div>
  );
}

/** Setup and Review use one controlled block and the same choices as Configuration. */
export function CameraSettingsFields({data, onUpdate}: Editor) {
  const dflt = (on:boolean) => on ? " (default)" : "";
  return <div className="fe-freq__fields fe-cam__fields">
    <SelectField label="Snapshot interval" value={String(data.snapshotInterval)}
      onChange={e => onUpdate({snapshotInterval:Number(e.target.value)})}
      options={SNAPSHOT_INTERVAL_PRESETS.map(value => ({value:String(value), label:cap(intervalLabel(value)) + dflt(value === 900)}))}/>
    <SelectField label="Snapshot size" value={data.snapshotResolution}
      onChange={e => onUpdate({snapshotResolution:e.target.value})}
      options={SNAPSHOT_SIZES.map(s => ({value:s.value, label:s.label + " · " + s.name + dflt(s.value === "svga")}))}/>
    <SelectField label="Live view size" value={data.streamResolution}
      onChange={e => onUpdate({streamResolution:e.target.value})}
      options={LIVE_SIZES.map(s => ({value:s.value, label:s.label + " · " + s.name + dflt(s.value === "vga")}))}/>
    <p className="ngds-helper">The standard settings suit most gardens. Snapshots are stored on your hub; no other storage is offered.</p>
  </div>;
}

export function CameraTiles({data}: {data: WizardData}) {
  const sizes = sizesOf(data);
  return <ul className="fe-rv-tiles fe-rv-tiles--camera">
    <li className="fe-rv-tile" data-cam="snapshot">
      <span className="fe-rv-tile__icon" aria-hidden><Camera/></span>
      <strong className="fe-rv-tile__label">Snapshots</strong>
      <span className="fe-rv-tile__source">{sizes.snapshot}</span>
    </li>
    <li className="fe-rv-tile" data-cam="live">
      <span className="fe-rv-tile__icon" aria-hidden><Video/></span>
      <strong className="fe-rv-tile__label">Live view</strong>
      <span className="fe-rv-tile__source">On demand · {sizes.live}</span>
    </li>
  </ul>;
}

export function CaptureFrequency({seconds}: {seconds:number}) {
  return <div className="fe-freq__now">
    <Clock aria-hidden className="fe-freq__icon"/>
    <div>
      <strong className="fe-freq__value" data-interval={seconds}>{intervalValue(seconds)}</strong>
      <span className="fe-freq__label">Automatic snapshot interval · stored on your hub</span>
    </div>
  </div>;
}
