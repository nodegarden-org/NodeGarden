import { intervalValue } from "./configurationModel";
import { useRef } from "react";
import { CAMERA_CONFLICT, type CameraEditor } from "./useCameraEdit";
import { Camera, ChevronDown, Video } from "lucide-react";
import type { ConfigPayload } from "../../api/nodeConfig";
import type { NodeActionAvailabilityMap, NodeSnapshot } from "../../api/nodeDetail";
import { SelectField } from "../../design-system/primitives/Field";
import { Button } from "../../design-system/primitives/Button";
import { useDraftGuard } from "../../hooks/useDraftGuard";
import { StageSymbol } from "../firmware/OperationStage";
import { Card } from "./ConfigurationCard";
import { Rows, IntervalRow } from "./ConfigurationFields";
import { cameraSummary, validCameraChange, sameSettings, SNAPSHOT_INTERVAL_PRESETS, SNAPSHOT_SIZES, LIVE_SIZES, STATUS, type CameraBlock as Settings } from "./configurationModel";
import type { ConfigSession } from "./useConfiguration";
import sizeIllustration from "./camera-size-example.svg";

export function CameraTiles({ camera }: { camera: Settings }) {
  const camSizes = cameraSummary(camera);
  return <ul className="nc-rv-tiles nc-rv-tiles--camera">
    <li className="nc-rv-tile" data-cam="snapshot">
      <span className="nc-rv-tile__icon" aria-hidden="true"><Camera /></span>
      <strong className="nc-rv-tile__label">Snapshots</strong>
      <span className="nc-rv-tile__source">{camSizes.snapshot}</span>
    </li>
    <li className="nc-rv-tile" data-cam="live">
      <span className="nc-rv-tile__icon" aria-hidden="true"><Video /></span>
      <strong className="nc-rv-tile__label">Live view</strong>
      <span className="nc-rv-tile__source">On demand · {camSizes.live}</span>
    </li>
  </ul>;
}

function kept(value: string, options: { value: string; label: string }[]) {
  return options.some(o => o.value === value) ? options : [{ value, label: value.toUpperCase() + " · retained" }, ...options];
}

export function SettingsFields({ camera: c, onChange, existing }: {
  camera: Settings; onChange: (patch: Partial<Settings>) => void; existing: Settings;
}) {
  const interval = existing.snapshot_interval;
  const presets = SNAPSHOT_INTERVAL_PRESETS.map(v => ({ value: String(v),
    label: (v / 60) + " minutes" }));
  if (!presets.some(s => s.value === String(interval)))
    presets.unshift({ value: String(interval), label: intervalValue(interval) + " · retained" });
  function resolutions(sizes: typeof SNAPSHOT_SIZES | typeof LIVE_SIZES, live: boolean) {
    const key = live ? "stream_resolution" : "snapshot_resolution";
    return kept(existing[key], sizes.map((s,i) => ({
      value: s.value, label: (i === 0 ? "More detail" : live ? "Smaller frames" : "Smaller images") +
        " · " + s.label + " (" + s.name + ")",
    })));
  }
  return <div className="nc-freq__fields nc-cam__fields">
    <SelectField label="Snapshot interval" value={String(c.snapshot_interval)}
      onChange={e => onChange({ snapshot_interval: Number(e.target.value) })} options={presets} />
    <SelectField label="Snapshot size" value={c.snapshot_resolution}
      onChange={e => onChange({ snapshot_resolution: e.target.value })} options={resolutions(SNAPSHOT_SIZES,false)} />
    <SelectField label="Live view size" value={c.stream_resolution}
      onChange={e => onChange({ stream_resolution: e.target.value })} options={resolutions(LIVE_SIZES,true)} />
  </div>;
}
function SizeComparison() {
  return <details className="nc-more nc-nc__compare">
    <summary>Compare image sizes <ChevronDown aria-hidden="true" className="nc-more__chev" /></summary>
    <p className="ngds-helper">Example illustration at relative frame sizes. This is not a camera capture.</p>
    <div>{[...SNAPSHOT_SIZES, LIVE_SIZES[1]].map(size =>
      <figure key={size.value}>
        <img src={sizeIllustration} alt="" width={Number(size.label.split(" ")[0])} />
        <figcaption>{size.label}</figcaption>
      </figure>)}</div>
  </details>;
}


export function CameraSettings({ editor, applied, actions, node, session }: {
  editor: CameraEditor;
  applied: ConfigPayload; actions: NodeActionAvailabilityMap | null; node: NodeSnapshot; session: ConfigSession;
}) {
  const { edit } = editor;
  const trigger = useRef<HTMLButtonElement>(null);
  const form = useRef<HTMLFormElement>(null);
  const { allowed, live, state, phase, base, save, busy } = session;
  const camera = applied.camera!;
  const requested = state?.desired_config?.camera;
  const hasRequest = requested && !sameSettings(camera, requested);
  const repeated = !!(edit && hasRequest && sameSettings(requested,edit.draft));
  useDraftGuard(!!edit && !sameSettings(edit.draft, camera));
  const finish = () => {
    editor.close(editor.stale);
    requestAnimationFrame(() => trigger.current?.focus({ preventScroll: true }));
  };
  const legacy = camera.storage_mode !== "hub";
  return <Card title="Camera" icon={<Camera aria-hidden="true" />} action={!edit &&
    <button type="button" className="nc-sectionaction" aria-label="Edit camera" ref={trigger} aria-disabled={!allowed}
      onClick={() => {
        if (!allowed) return;
        editor.open();
        requestAnimationFrame(() => form.current?.querySelector("select")?.focus());
      }}>Edit</button>}>
    <CameraTiles camera={camera} />
    <div className="nc-nc__capture">
      <IntervalRow label="Capture frequency" seconds={camera.snapshot_interval} />
      <p className="ngds-helper">Automatic snapshots · stored on your hub</p>
    </div>
    {legacy && <p className="ngds-helper">Stored setting · {camera.storage_mode}. Only hub storage is available. Saving a change switches storage to Hub.</p>}
    {live && node.camera_state === "failed" && <p role="status">Camera failed to initialise. Stored images remain available.</p>}
    {live && actions?.config_push.availability === "blocked" && actions.config_push.reason_message &&
      <p className="ngds-helper">{actions.config_push.reason_message}</p>}
    {edit && <form ref={form} onSubmit={event => {
      event.preventDefault();
      if (allowed && edit.base === base && !repeated && validCameraChange(camera,edit.draft)) {
        void save("camera", edit.base, { ...applied, camera:edit.draft }).then(ok => { if (ok) finish(); });
      }
    }}>
      {actions?.config_push.availability === "queued_until_contact" &&
        <p className="ngds-helper">If you save, the hub will queue this change until the node makes contact.</p>}
      <SettingsFields existing={camera} camera={edit.draft}
        onChange={editor.change} />
      <p className="ngds-helper nc-nc__draft-sizes">
        Snapshots · {cameraSummary(edit.draft).snapshot}<br />
        Live view · {cameraSummary(edit.draft).live}
      </p>
      <SizeComparison />
      <p className="ngds-helper">Your node restarts when it accepts these settings. Snapshots stay on your hub.</p>
      {repeated && <p role="status">These settings are already the requested revision. Choose different settings.</p>}
      {edit.base !== base && <p role="alert">{CAMERA_CONFLICT}</p>}
      <div className="nc-nc__buttons">
        <Button onClick={finish} disabled={busy}>Cancel</Button>
        <Button variant="primary" type="submit" disabled={!allowed || edit.base !== base ||
          repeated || !validCameraChange(camera,edit.draft)}>Save changes</Button>
      </div>
    </form>}
    {hasRequest && <div className="nc-nc__request" role="status">
      <strong>Requested · revision {state?.desired_version}</strong>
      <span className="nc-nc__local"><StageSymbol symbol={STATUS[phase][1]} />{STATUS[phase][0]}</span>
      <Rows rows={[{ label: "Snapshots", value: cameraSummary(requested).snapshot },
        { label: "Live view", value: cameraSummary(requested).live },
        { label: "Capture frequency", value: intervalValue(requested.snapshot_interval) }]} />
    </div>}
    {session.receipt?.section === "camera" && phase === "in_sync" && <p role="status">The node confirmed revision {state?.applied_version}.</p>}
  </Card>;
}
