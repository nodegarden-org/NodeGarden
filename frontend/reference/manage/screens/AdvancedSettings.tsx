import { useEffect, useState, useSyncExternalStore } from "react";
import { ChevronDown, CircleCheck, FlaskConical, Radio, ShieldCheck } from "lucide-react";
import { brokerCredentialLabel, brokerStatusLabel } from "../../../src/features/settings/settingsModel";
import {
  type AdvancedHub, connectivitySummary, credentialFor, grace, missed, roles, warning,
} from "../advancedHub";
import { Card } from "./ConfigurationCard";
import { Setting } from "./Setting";
import "./advancedSettings.css";

type Props = { hub: AdvancedHub; offline: boolean };

function NetworkStatus({ hub, offline }: Props) {
  const [phase, setPhase] = useState(hub.mode === "loading" || hub.mode === "unavailable" ? hub.mode : "ready");
  useEffect(() => {
    if (phase !== "loading" || offline) return;
    const timer = window.setTimeout(() => setPhase("ready"), 1800);
    return () => window.clearTimeout(timer);
  }, [phase, offline]);
  const loading = phase === "loading" && !offline;
  const rows = roles.map(role => ({
    role, item: phase === "ready" ? credentialFor(hub.credentials, role) : undefined,
  }));
  return <Card title="Network & Security" icon={<ShieldCheck aria-hidden="true" />}>
    <div className="adv-network">
      <dl className="ref-nc__rows" aria-live="polite">
        {rows.map(({ role, item }) => <div key={role}>
          <dt>{brokerCredentialLabel(role)}</dt>
          <dd className={item && !offline ? "adv-configured" : undefined}>
            {item && !offline && <CircleCheck aria-hidden="true" />}
            {loading ? "Loading…" : item === undefined ? "Unavailable" : brokerStatusLabel(item?.status ?? "")}
          </dd>
        </div>)}
      </dl>
      {phase === "unavailable" && !offline &&
        <button type="button" className="ref-sectionaction" onClick={() => setPhase("loading")}>Retry status</button>}
      <p className="ngds-helper">{offline && phase === "ready" && "Last known status. "}
        Configured means credentials are stored. It doesn’t confirm a live connection or successful authentication.</p>
      {rows.some(row => row.item) && <details className="ref-more">
        <summary>Technical details <ChevronDown className="ref-more__chev" aria-hidden="true" /></summary>
        {rows.map(({ role, item }) => item && <dl key={role} aria-label={brokerCredentialLabel(role)} className="ref-nc__rows">
          <div><dt>Role</dt><dd>{role}</dd></div>
          <div><dt>Username</dt><dd>{item.username}</dd></div>
          <div><dt>Created</dt><dd><time dateTime={item.created_at}>
            {item.created_at.replace("T", " ").replace("Z", " UTC")}
          </time></dd></div>
        </dl>)}
      </details>}
    </div>
  </Card>;
}

export function AdvancedSettings({ hub, offline }: Props) {
  const records = useSyncExternalStore(hub.subscribe, hub.read, hub.read);
  const count = records[missed.key], extra = records[grace.key];
  const summary = connectivitySummary(count.value, extra.value);
  const uncertain = [count, extra].some(field => field.outcome === "unknown");
  return <div className="ref-nc ms-workspace adv-workspace">
    {offline && <p role="status">Hub disconnected. Showing last known settings.</p>}
    <Card title="Node connectivity" icon={<Radio aria-hidden="true" />}>
      <div className="ms-fields">
        <Setting hub={hub} offline={offline} definition={missed} />
        <Setting hub={hub} offline={offline} definition={grace} />
        <div className="adv-explanation ngds-helper">
          <p aria-live="polite">{summary && uncertain && "Last confirmed · "}
            {summary ?? "Choose supported values to see the reporting window."}</p>
          <p>Each node has its own reporting interval. The hub doubles it for battery and backup nodes before adding grace.</p>
          <p>Changes apply at the next hub check. Reading frequency stays the same. Nothing is sent to nodes.</p>
        </div>
      </div>
    </Card>
    <Card title="Calibration" icon={<FlaskConical aria-hidden="true" />}>
      <div className="ms-fields">
        <Setting hub={hub} offline={offline} definition={warning} />
        <p className="ngds-helper">Hub warning only. Calibration continues with the same firmware behaviour and calculations.</p>
      </div>
    </Card>
    <NetworkStatus hub={hub} offline={offline} />
  </div>;
}
