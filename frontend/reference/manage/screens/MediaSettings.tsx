import { useEffect, useState } from "react";
import { Camera, ChevronDown, Film, History } from "lucide-react";
import { Setting } from "./Setting";
import { fps, MediaHub, resolution, snapshots, validSummary, videos } from "../mediaHub";
import { Card } from "./ConfigurationCard";
import "./mediaSettings.css";

type Props = { hub: MediaHub; offline: boolean };

function formatBytes(bytes: number) {
  const scale = bytes >= 1e9 ? 3 : bytes >= 1e6 ? 2 : bytes >= 1000 ? 1 : 0;
  return (bytes / 1000 ** scale).toFixed(scale === 3 ? 2 : 0) + " " + ["B","kB","MB","GB"][scale];
}

function Summary({ hub, offline }: Props) {
  const [phase, setPhase] = useState(hub.mode);
  useEffect(() => {
    if (phase !== "loading" || offline) return;
    const timer = window.setTimeout(() => setPhase("typical"), 2200);
    return () => window.clearTimeout(timer);
  }, [phase, offline]);
  const data = hub.summary;
  const stale = offline || phase === "stale";
  const retry = !offline && <button className="ref-sectionaction" type="button" onClick={() => setPhase("loading")}>
    Refresh media
  </button>;
  if (phase === "loading" || phase === "unavailable" || !validSummary(data)) {
    return <div role="status">{phase === "loading" && !offline ? "Loading camera media…" :
      <>Camera media totals are unavailable.{retry}</>}</div>;
  }
  const total = data.total_media_bytes;
  return <div className="ms-summary">
    {stale && <p className="ngds-helper" role="status">Last known totals · {data.calculated_at?.replace("T"," ").replace("Z"," UTC")} {retry}</p>}
    <strong className="ms-total">{formatBytes(total)}</strong>
    {total > 0 && <div className="ms-bar" aria-hidden="true">
      <span style={{width: (100 * data.snapshot_storage_bytes / total) + "%"}} />
    </div>}
    {data.snapshot_count + data.timelapse_count === 0 && <p>No stored camera media.</p>}
    <dl>{([
      ["Snapshots",data.snapshot_count,"image",data.snapshot_storage_bytes],
      ["Timelapses",data.timelapse_count,"video",data.timelapse_storage_bytes],
    ] as const).map(([label,count,noun,bytes]) => <div key={label}>
      <dt>{label}<span className="ngds-helper">{count.toLocaleString("en-US")} {noun}{count === 1 ? "" : "s"}</span></dt>
      <dd>{formatBytes(bytes)}</dd>
    </div>)}</dl>
    <p className="ngds-helper">Across the hub, including media kept after reinstalling a node.</p>
  </div>;
}

function OutputSizes() {
  return <details className="ref-more ref-nc__compare ms-compare">
    <summary>Compare output sizes <ChevronDown className="ref-more__chev" aria-hidden="true" /></summary>
    <figure>
      <div className="ms-frames" aria-hidden="true">
        {resolution.choices.map(({value}, i) => {
          const [width,height] = value.split("x").map(Number);
          return <span key={value} style={{width: width / 1920 * 100 + "%", aspectRatio: width + "/" + height}}>
            {i === 0 ? <b>640 × 480</b> : i === 1 ? "HD" : "Full HD"}
          </span>;
        })}
      </div>
      <figcaption className="ngds-helper">640 × 480 · HD 1280 × 720 · Full HD 1920 × 1080<br />
        Larger videos can’t add detail to the original snapshots.</figcaption>
    </figure>
  </details>;
}

export function MediaSettings({ hub, offline, video }: Props & { video: boolean }) {
  return <div className="ref-nc ms-workspace">
    {offline && <p role="status">Hub disconnected. Showing last known settings.</p>}
    {!video && <Card title="Camera media" icon={<Camera aria-hidden="true" />}>
      <Summary hub={hub} offline={offline} />
    </Card>}
    <Card title={video ? "Video settings" : "Media retention"}
      icon={video ? <Film aria-hidden="true" /> : <History aria-hidden="true" />}>
      <div className="ms-fields">
        {(video ? [fps,resolution] : [snapshots,videos]).map(definition =>
          <Setting key={definition.key} hub={hub} offline={offline} definition={definition} />)}
        {video ? <OutputSizes /> : <p className="ngds-helper">Older camera media is removed automatically during daily cleanup.</p>}
      </div>
    </Card>
    {video && <p className="ngds-helper">Changes apply to new timelapse renders. Existing videos remain unchanged.</p>}
  </div>;
}
