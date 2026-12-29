import { ChevronDown, CircleCheck, FlaskConical, Radio, ShieldCheck } from "lucide-react";
import { useBrokerCredentials } from "../../hooks/useSettings";
import { Card } from "../nodes/ConfigurationCard";
import { Setting, SettingsStatus } from "./Setting";
import { CALIBRATION_TIMEOUT_KEY, MULTIPLIER_KEY, OFFLINE_GRACE_KEY, numberSetting } from "./settingsInventory";
import {
  LIVENESS_RELATIVITY_NOTE, brokerCredentialLabel, brokerStatusLabel, credentialFor, livenessSentence,
} from "./settingsModel";
import { useSettingFields } from "./useSettingFields";
import "./advancedSettings.css";

const missed = numberSetting(MULTIPLIER_KEY);
const grace = numberSetting(OFFLINE_GRACE_KEY);
const warning = numberSetting(CALIBRATION_TIMEOUT_KEY);
const roles = ["hub_internal", "node_shared"] as const;

function NetworkStatus({ offline }: { offline: boolean }) {
  const { data, isLoading, isError, isPaused, refetch } = useBrokerCredentials(offline);
  const stale = offline || isError || isPaused;
  const loading = isLoading && !offline;
  const rows = roles.map(role => ({ role, item: credentialFor(data?.items, role) }));
  return <Card title="Network & Security" icon={<ShieldCheck aria-hidden="true" />}>
    <div className="adv-network">
      <dl className="nc-nc__rows" aria-live="polite">
        {rows.map(({ role, item }) => <div key={role}>
          <dt>{brokerCredentialLabel(role)}</dt>
          <dd className={item && !stale ? "adv-configured" : undefined}>
            {item && !stale && <CircleCheck aria-hidden="true" />}
            {loading ? "Loading…" : item === undefined ? "Unavailable" : brokerStatusLabel(item?.status ?? "")}
          </dd>
        </div>)}
      </dl>
      {!offline && !loading && (isError || rows.some(row => row.item === undefined)) &&
        <button type="button" className="nc-sectionaction" onClick={() => refetch()}>Retry status</button>}
      <p className="ngds-helper">{stale && data && "Last known status. "}
        Configured means credentials are stored. It doesn’t confirm a live connection or successful authentication.</p>
      {rows.some(row => row.item) && <details className="nc-more">
        <summary>Technical details <ChevronDown className="nc-more__chev" aria-hidden="true" /></summary>
        {rows.map(({ role, item }) => item && <dl key={role} aria-label={brokerCredentialLabel(role)} className="nc-nc__rows">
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

export function AdvancedSettings({ offline }: { offline: boolean }) {
  const fields = useSettingFields(offline);
  const count = fields.field(missed.key);
  const extra = fields.field(grace.key);
  const summary = count.current?.unsupported_value || extra.current?.unsupported_value
    ? null : livenessSentence(count.current?.value, extra.current?.value);
  const uncertain = fields.locked || [count, extra].some(field => field.pending || field.kind === "unknown");
  return <div className="nc-nc ms-workspace adv-workspace">
    <SettingsStatus fields={fields} />
    <Card title="Node connectivity" icon={<Radio aria-hidden="true" />}>
      <div className="ms-fields">
        <Setting fields={fields} definition={missed} />
        <Setting fields={fields} definition={grace} />
        <div className="adv-explanation ngds-helper">
          <p aria-live="polite">{summary && uncertain && "Last confirmed · "}
            {summary ?? (count.current && extra.current ? "Choose supported values to see the reporting window." : "Reporting window unavailable.")}</p>
          <p>{LIVENESS_RELATIVITY_NOTE}</p>
          <p>Changes apply at the next hub check. Reading frequency stays the same. Nothing is sent to nodes.</p>
        </div>
      </div>
    </Card>
    <Card title="Calibration" icon={<FlaskConical aria-hidden="true" />}>
      <div className="ms-fields">
        <Setting fields={fields} definition={warning} />
        <p className="ngds-helper">Hub warning only. Calibration continues with the same firmware behaviour and calculations.</p>
      </div>
    </Card>
    <NetworkStatus offline={offline} />
  </div>;
}
