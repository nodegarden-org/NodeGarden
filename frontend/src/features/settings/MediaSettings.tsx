import { Camera, ChevronDown, Film, History } from "lucide-react";
import { useMediaStorage } from "../../hooks/useSettings";
import { Card } from "../nodes/ConfigurationCard";
import { Setting, SettingsStatus } from "./Setting";
import { choiceSetting, numberSetting } from "./settingsInventory";
import { formatMediaBytes, isMediaSummaryEmpty, validSummary } from "./settingsModel";
import { useSettingFields } from "./useSettingFields";
import "./mediaSettings.css";

const snapshots = numberSetting("snapshot_retention_days");
const videos = numberSetting("timelapse_retention_days");
const fps = numberSetting("timelapse_fps");
const resolution = choiceSetting("timelapse_resolution");

function Summary({ offline }: { offline: boolean }) {
  const { data, isLoading, isError, isPaused, refetch } = useMediaStorage(offline);
  const stale = offline || isError || isPaused;
  const retry = !offline && <button className="nc-sectionaction" type="button" onClick={() => refetch()}>
    Refresh media
  </button>;
  if (!validSummary(data)) {
    return <div role="status">{isLoading && !offline ? "Loading camera media…" :
      <>Camera media totals are unavailable.{retry}</>}</div>;
  }
  const total = data.total_media_bytes;
  return <div className="ms-summary">
    {stale && <p className="ngds-helper" role="status">Last known totals{data.calculated_at && " · " + data.calculated_at.replace("T", " ").replace("Z", " UTC")} {retry}</p>}
    <strong className="ms-total">{formatMediaBytes(total)}</strong>
    {total > 0 && <div className="ms-bar" aria-hidden="true">
      <span style={{width: (100 * data.snapshot_storage_bytes / total) + "%"}} />
    </div>}
    {isMediaSummaryEmpty(data) && <p>No stored camera media.</p>}
    <dl>{([
      ["Snapshots",data.snapshot_count,"image",data.snapshot_storage_bytes],
      ["Timelapses",data.timelapse_count,"video",data.timelapse_storage_bytes],
    ] as const).map(([label,count,noun,bytes]) => <div key={label}>
      <dt>{label}<span className="ngds-helper">{count.toLocaleString("en-US")} {noun}{count === 1 ? "" : "s"}</span></dt>
      <dd>{formatMediaBytes(bytes)}</dd>
    </div>)}</dl>
    <p className="ngds-helper">Across the hub, including media kept after reinstalling a node.</p>
  </div>;
}

function OutputSizes() {
  return <details className="nc-more nc-nc__compare ms-compare">
    <summary>Compare output sizes <ChevronDown className="nc-more__chev" aria-hidden="true" /></summary>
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

export function MediaSettings({ offline, video }: { offline: boolean; video: boolean }) {
  const fields = useSettingFields(offline);
  return <div className="nc-nc ms-workspace">
    <SettingsStatus fields={fields} />
    {!video && <Card title="Camera media" icon={<Camera aria-hidden="true" />}>
      <Summary offline={offline} />
    </Card>}
    <Card title={video ? "Video settings" : "Media retention"}
      icon={video ? <Film aria-hidden="true" /> : <History aria-hidden="true" />}>
      <div className="ms-fields">
        {(video ? [fps,resolution] : [snapshots,videos]).map(definition =>
          <Setting key={definition.key} fields={fields} definition={definition} />)}
        {video ? <OutputSizes /> : <p className="ngds-helper">Older camera media is removed automatically during daily cleanup.</p>}
      </div>
    </Card>
    {video && <p className="ngds-helper">Changes apply to new timelapse renders. Existing videos remain unchanged.</p>}
  </div>;
}
