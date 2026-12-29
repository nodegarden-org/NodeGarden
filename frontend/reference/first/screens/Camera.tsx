/**
 * Camera setup (UX W09C.04, W09C.11; owner redesign P3-OE6): a calm,
 * illustrated summary of what the camera will do, reached only by the
 * explicit "Set up the camera" choice on a qualified camera board
 * (AI-Thinker ESP32-CAM / OV2640 with PSRAM, wired). No sensors, wiring
 * or reading intervals.
 *
 * Defaults are the product's Standard camera block (CAMERA_RUNTIME_
 * CONTRACT.md §8): SVGA snapshots every 15 minutes, VGA live view on
 * demand, hub storage stated, not chosen. Only supported choices are
 * offered, and the standard path needs none. The optional settings here
 * and in Review edit the same draft (`draft.camera`), so they cannot
 * disagree. No frame rate, compression, SD card or data volume.
 *
 * Three truths stay apart: this screen states what WILL be configured;
 * what the node reported about its camera at startup is shown as the
 * node's report (never a check by a person); a stored image is a later,
 * separate fact.
 */
import { Camera, ChevronDown, CircleCheck, Clock, HardDrive, Info, Video } from "lucide-react";
import { Button, SchematicArt, SelectField, StateNotice } from "../../../src/design-system";
import type { HubState } from "../hub";
import { cameraEvidence, cameraSummary, LIVE_SIZES, SNAPSHOT_SIZES } from "../model/camera";
import { CAMERA_DEFAULTS, SNAPSHOT_INTERVAL_PRESETS, type Draft } from "../session";
import { Steps, Title } from "./common";
import { intervalLabel, intervalValue } from "../model/steps";
import { go } from "../nav";

const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

export function CameraScreen({ state, draft, setDraft }: { state: HubState; draft: Draft; setDraft: (d: Draft) => void }) {
  const c = draft.camera;
  const sizes = cameraSummary(c);
  const evidence = cameraEvidence(state, draft.nodeId);
  const name = draft.name.trim() || "Your camera";
  return (
    <div className="ref-workspace ref-wizard ref-cam">
      <Steps draft={draft} current="camera" />
      <div className="ref-hero ref-cam__hero" data-tone="neutral">
        <span className="ref-hero__art" data-art="node_camera" aria-hidden="true"><SchematicArt art="node_camera" decorative /></span>
      </div>
      <Title lead={`${name} takes photos of your garden on its own and keeps them on your hub.`}>Watch your garden grow.</Title>

      {evidence.kind === "ready" && (
        <p className="ref-cam__evidence" data-camera="ready"><CircleCheck aria-hidden="true" /> Camera started{evidence.sensor ? ` · ${evidence.sensor}` : ""}, reported by your node</p>
      )}
      {evidence.kind === "not_reported" && (
        <p className="ref-cam__evidence" data-camera="not_reported"><Info aria-hidden="true" /> Your node hasn't reported its camera yet. You'll see whether it started after setup.</p>
      )}
      {evidence.kind === "failed" && (
        <div className="ref-cam__notice" data-camera="failed">
          <StateNotice kind="error" title={evidence.headline} live={false}>
            {evidence.explanation} {evidence.next_step} Setup can still save these settings, but the camera takes no photos until this is fixed.
          </StateNotice>
        </div>
      )}

      <ul className="ref-cam__caps" aria-label="What your camera will do">
        <li className="ref-cam__cap" data-cap="snapshots">
          <span className="ref-cam__capicon" aria-hidden="true"><Clock /></span>
          <strong>Automatic snapshots</strong>
          <span data-interval={c.snapshot_interval}>{cap(intervalLabel(c.snapshot_interval))} · {sizes.snapshot}</span>
        </li>
        <li className="ref-cam__cap" data-cap="live">
          <span className="ref-cam__capicon" aria-hidden="true"><Video /></span>
          <strong>Live view</strong>
          <span>When you open it · {sizes.live}</span>
        </li>
        <li className="ref-cam__cap" data-cap="storage">
          <span className="ref-cam__capicon" aria-hidden="true"><HardDrive /></span>
          <strong>Stored on your hub</strong>
          <span>Snapshots stay on your hub</span>
        </li>
      </ul>

      <details className="ref-freq__adjust ref-cam__adjust">
        <summary>Adjust camera settings <ChevronDown aria-hidden="true" className="ref-more__chev" /></summary>
        <CameraSettingsFields draft={draft} setDraft={setDraft} />
      </details>

      <div className="ref-wizard__next ref-wizard__next--block">
        <Button variant="primary" block onClick={() => { setDraft({ ...draft, intent: "camera" }); go("#/setup/review"); }}>Continue to review</Button>
      </div>
    </div>
  );
}

/**
 * The supported camera choices, editing the one authoritative draft
 * (`draft.camera`). Used by Camera setup and by Review, so both always
 * show and submit the same values.
 */
export function CameraSettingsFields({ draft, setDraft }: { draft: Draft; setDraft: (d: Draft) => void }) {
  const c = draft.camera;
  return <SettingsFields camera={c} onChange={patch => setDraft({ ...draft, camera: { ...c, ...patch } as Draft["camera"] })} />;
}

type Settings = { snapshot_resolution: string; stream_resolution: string; snapshot_interval: number };

export function CameraTiles({ camera }: { camera: Settings }) {
  const camSizes = cameraSummary(camera);
  return <ul className="ref-rv-tiles ref-rv-tiles--camera">
    <li className="ref-rv-tile" data-cam="snapshot">
      <span className="ref-rv-tile__icon" aria-hidden="true"><Camera /></span>
      <strong className="ref-rv-tile__label">Snapshots</strong>
      <span className="ref-rv-tile__source">{camSizes.snapshot}</span>
    </li>
    <li className="ref-rv-tile" data-cam="live">
      <span className="ref-rv-tile__icon" aria-hidden="true"><Video /></span>
      <strong className="ref-rv-tile__label">Live view</strong>
      <span className="ref-rv-tile__source">On demand · {camSizes.live}</span>
    </li>
  </ul>;
}

export function CaptureFrequency({ seconds, existing = false }: { seconds: number; existing?: boolean }) {
  return <div className="ref-freq__now">
    <Clock aria-hidden="true" className="ref-freq__icon" />
    <div>
      <strong className="ref-freq__value" data-interval={seconds}>{intervalValue(seconds)}</strong>
      <span className="ref-freq__label">{existing ? "Automatic snapshots · stored on your hub" : "Automatic snapshot interval · stored on your hub"}</span>
    </div>
  </div>;
}

function kept(value: string, options: { value: string; label: string }[]) {
  return options.some(o => o.value === value) ? options : [{ value, label: value.toUpperCase() + " · retained" }, ...options];
}

export function SettingsFields({ camera: c, onChange, existing }: {
  camera: Settings; onChange: (patch: Partial<Settings>) => void; existing?: Settings;
}) {
  const dflt = (on: boolean) => (on ? " (default)" : "");
  const interval = existing?.snapshot_interval ?? c.snapshot_interval;
  const presets = SNAPSHOT_INTERVAL_PRESETS.map(v => ({ value: String(v),
    label: existing ? (v / 60) + " minutes" : cap(intervalLabel(v)) + dflt(v === CAMERA_DEFAULTS.snapshot_interval) }));
  if (!presets.some(s => s.value === String(interval)))
    presets.unshift({ value: String(interval), label: intervalValue(interval) + " · retained" });
  function resolutions(sizes: typeof SNAPSHOT_SIZES | typeof LIVE_SIZES, live: boolean) {
    const key = live ? "stream_resolution" : "snapshot_resolution";
    return kept((existing ?? c)[key], sizes.map((s,i) => ({
      value: s.value, label: existing ? (i === 0 ? "More detail" : live ? "Smaller frames" : "Smaller images") +
        " · " + s.label + " (" + s.name + ")" : s.label + " · " + s.name + dflt(s.value === CAMERA_DEFAULTS[key]),
    })));
  }
  return <div className="ref-freq__fields ref-cam__fields">
    <SelectField label="Snapshot interval" value={String(c.snapshot_interval)}
      onChange={e => onChange({ snapshot_interval: Number(e.target.value) })} options={presets} />
    <SelectField label="Snapshot size" value={c.snapshot_resolution}
      onChange={e => onChange({ snapshot_resolution: e.target.value })} options={resolutions(SNAPSHOT_SIZES,false)} />
    <SelectField label="Live view size" value={c.stream_resolution}
      onChange={e => onChange({ stream_resolution: e.target.value })} options={resolutions(LIVE_SIZES,true)} />
    {!existing && <p className="ngds-helper">The standard settings suit most gardens. Snapshots are stored on your hub; no other storage is offered.</p>}
  </div>;
}
