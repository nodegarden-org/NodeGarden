import { useDraftGuard } from "../../shared/useDraftGuard";
import { useRef, useState, useSyncExternalStore } from "react";
import { ChevronDown, ChevronLeft, ChevronRight, CircleCheck, KeyRound, Plus, Send, Trash2 } from "lucide-react";
import { Button, ConfirmDialog, StateNotice, SwitchField, TextField } from "../../../src/design-system";
import { channelDeliveryState, TEST_BYPASS_COPY } from "../../../src/features/settings/settingsModel";
import { Title } from "../../first/screens/common";
import { busy, notificationTime, type Channel, type NotificationHub } from "../notificationHub";
import { Card } from "./ConfigurationCard";
import "./notifications.css";

const root = "#/settings/notifications";
const detail = (id: string) => root + "/" + id;
type Props = { hub: NotificationHub; offline: boolean };

function Feedback({ hub, offline, slot }: Props & { slot: string }) {
  const result = hub.read().results[slot];
  if (!result) return null;
  const unknown = result.phase === "unknown";
  return <div className="nt-feedback" role={unknown || result.phase === "error" ? "alert" : "status"}>
    {result.message}
    {unknown && !offline && <button className="ref-sectionaction" type="button" onClick={() => {
      hub.check(slot);
      if (slot === "create" || result.kind === "delete") window.location.replace(root);
      if (result.kind === "replace") window.location.replace(detail(slot));
    }}>
      Check channels
    </button>}
  </div>;
}

function Back({ href, cancel }: { href: string; cancel?: () => void }) {
  return <a className="st-back" href={href} onClick={event => {
    if (!event.ctrlKey && !event.metaKey && !event.altKey && !event.shiftKey) cancel?.();
  }}>
    {!cancel && <ChevronLeft aria-hidden="true" />}
    {cancel ? "Cancel" : href === root ? "Notifications" : "Settings"}
  </a>;
}

// Match TelegramCredentialDialog's complete, write-only pair. Keep both
// inputs in the DOM only, without form names or browser history fields.
function Credentials({ hub, offline, channel }: Props & { channel?: Channel }) {
  const form = useRef<HTMLFormElement>(null);
  const token = useRef<HTMLInputElement>(null);
  const chat = useRef<HTMLInputElement>(null);
  const [label, setLabel] = useState("");
  const [enabled, setEnabled] = useState(true);
  const [error, setError] = useState("");
  const slot = channel?.channel_id ?? "create";
  const status = hub.read().results[slot];
  const locked = offline || busy(status);
  const back = channel ? detail(slot) : root;
  const [entered, setEntered] = useState(false);
  const guard = useDraftGuard(!busy(status) && (entered || label !== "" || !enabled));
  function trackEntry() {
    setEntered(!!token.current?.value || !!chat.current?.value);
  }

  function submit() {
    if (locked || !token.current || !chat.current) return;
    if (!channel && !label.trim()) {
      setError("Enter a channel name.");
      return;
    }
    const request = hub.credentials(channel ? { kind: "replace", id: slot } : { kind: "create", label, enabled },
      token.current.value, chat.current.value);
    if (typeof request === "string") {
      setError(request);
      return;
    }
    setError("");
    // No credential values enter the simulated mutation, even on failure.
    token.current.value = chat.current.value = "";
    setEntered(false);
    void request.then(result => {
      if (form.current && result?.phase === "done") {
        guard.finish();
        window.location.replace(result.created ? detail(result.created) : back);
      }
    });
  }

  return <>
    {busy(status) ? <Back href={root} /> : <Back href={back} cancel={guard.finish} />}
    <span className="nt-emblem"><Send aria-hidden="true" /></span>
    <Title lead={channel ? "Enter both new details for " + channel.label + ". The name, enabled state and history stay the same."
      : "Receive garden alerts in your Telegram chat."}>
      {channel ? "Replace credentials" : "Connect Telegram."}
    </Title>
    <p className="ngds-helper">Simulation only. Use made-up details.</p>
    {guard.decision}
    <form ref={form} className="nt-form" onFocusCapture={guard.remember} autoComplete="off" onSubmit={event => { event.preventDefault(); submit(); }}>
      {!channel && <TextField label="Channel name" placeholder="Garden alerts" value={label}
        onChange={event => setLabel(event.target.value)} disabled={locked} />}
      <div>
        <label className="ngds-field"><span className="ngds-field__label">Bot token</span>
          <input ref={token} onInput={trackEntry} className="ngds-input" type="password" autoComplete="off" spellCheck={false}
            placeholder="Enter a sample bot token" disabled={locked} />
        </label>
        <details><summary>How do I get a bot token?<ChevronDown aria-hidden="true" /></summary>
          <p>Open @BotFather in Telegram, send /newbot and follow the prompts. Keep the token private.
            Never use a real token in this preview.</p>
        </details>
      </div>
      <div>
        <label className="ngds-field"><span className="ngds-field__label">Chat ID</span>
          <input ref={chat} onInput={trackEntry} className="ngds-input" type="password" autoComplete="off" spellCheck={false}
            placeholder="Enter a sample chat ID" disabled={locked} />
        </label>
        <details><summary>How do I find my chat ID?<ChevronDown aria-hidden="true" /></summary>
          <p>The chat ID identifies the destination. Send your bot a message in that chat.
            In the update received by your bot, look for <code>message.chat.id</code>. Keep any leading minus sign.</p>
        </details>
      </div>
      {!channel && <div className="ref-nc__card"><SwitchField label="Enable channel" stateText="" checked={enabled}
        disabled={locked} onChange={setEnabled} /></div>}
      {error && <p role="alert" className="ngds-field__error">{error}</p>}
      {status?.kind === (channel ? "replace" : "create") && status.phase !== "done" &&
        <Feedback hub={hub} offline={offline} slot={slot} />}
      <Button block type="submit" variant="primary" disabled={locked}>
        {channel ? "Replace credentials" : "Add channel"}
      </Button>
    </form>
  </>;
}

function Facts({ channel }: { channel: Channel }) {
  const sent = notificationTime(channel.last_sent_at);
  return <dl className="ref-nc__rows">
    <div><dt>Credentials</dt><dd className={channel.configured ? "nt-configured" : undefined}>
      {channel.configured ? <><CircleCheck aria-hidden="true" /> Configured</> : "Not configured"}
    </dd></div>
    <div><dt>Last sent</dt><dd>{sent
      ? <time dateTime={sent}>{sent.replace("T", " ").replace("Z", " UTC")}</time> : "Never"}</dd></div>
  </dl>;
}

function Test({ hub, offline, channel, full }: Props & { channel: Channel; full?: boolean }) {
  const id = channel.channel_id;
  const state = hub.read().results[id];
  const locked = offline || busy(state) || !channel.configured;
  function send() { void hub.change({ kind: "test", id }); }
  return <>
    {full ? <Button variant="primary" block disabled={locked} onClick={send}>Send test message</Button>
      : <button className="ref-sectionaction" type="button" disabled={locked} onClick={send}>Send test</button>}
    {state?.kind === "test" && <Feedback hub={hub} offline={offline} slot={id} />}
  </>;
}

function Overview({ hub, offline }: Props) {
  const { items, global_notifications_enabled: global, results } = hub.read();
  return <>
    <Back href="#/settings" />
    <Title>Notifications</Title>
    <div className="ref-nc__card">
      <SwitchField label="Send notifications" stateText="" checked={global} disabled={offline || busy(results.global)}
        onChange={enabled => void hub.change({ kind: "global", enabled })} />
      <p className="ngds-helper">Turning this off stops automatic delivery. Alerts still trigger and appear inside NodeGarden.</p>
      <Feedback hub={hub} offline={offline} slot="global" />
    </div>
    <div className="nt-heading"><h2>Channels</h2>
      {!offline && !busy(results.create) && <a className="st-create" href={root + "/add"}><Plus aria-hidden="true" />Add channel</a>}
    </div>
    {results.create?.phase !== "done" && <Feedback hub={hub} offline={offline} slot="create" />}
    {results.list && <Feedback hub={hub} offline={offline} slot="list" />}
    {!items.length && !offline && <StateNotice title="No channels yet" kind="empty">
      Add a Telegram channel to receive alerts outside NodeGarden.
    </StateNotice>}
    {items.length === 1 && <p className="ngds-helper">{TEST_BYPASS_COPY} Tests are simulated here.</p>}
    {items.map(channel => {
      const id = channel.channel_id;
      return <article className="ref-nc__card nt-channel" key={id}>
        <a className="nt-link" href={detail(id)}><Send aria-hidden="true" />
          <span><strong>{channel.label}</strong><span className="st-description">
            Telegram · {channel.enabled ? "Enabled" : "Disabled"}
          </span></span><ChevronRight aria-hidden="true" />
        </a>
        <Facts channel={channel} />
        {items.length > 1 && <p className="ngds-helper">{TEST_BYPASS_COPY} Tests are simulated here.</p>}
        <Test hub={hub} offline={offline} channel={channel} />
        {results[id]?.kind !== "test" && <Feedback hub={hub} offline={offline} slot={id} />}
      </article>;
    })}
    {items.length > 0 && <p className="ngds-helper">Automatic delivery also needs a rule with notifications on and an enabled,
      configured channel. Last sent includes tests.</p>}
  </>;
}

function ChannelDetail({ hub, offline, channel }: Props & { channel: Channel }) {
  const [confirm, setConfirm] = useState(false);
  const [editing, setEditing] = useState(false);
  const [label, setLabel] = useState(channel.label);
  const id = channel.channel_id;
  const result = hub.read().results[id];
  const locked = offline || busy(result);
  const delivery = channelDeliveryState(hub.read().global_notifications_enabled,channel);

  return <>
    <Back href={root} />
    <Title>{channel.label}</Title>
    <div className="nt-heading"><span className="st-description">Telegram</span>
      {!editing && <button className="ref-sectionaction" disabled={locked} onClick={() => setEditing(true)}>Edit name</button>}
    </div>
    {editing && <form className="nt-form" onSubmit={event => {
      event.preventDefault();
      if (locked) return;
      void hub.change({ kind: "rename", id, label }).then(saved => {
        if (saved?.phase === "done") {
          setLabel(label.trim());
          setEditing(false);
        }
      });
    }}>
      <TextField label="Channel name" autoFocus disabled={locked} value={label} onChange={event => setLabel(event.target.value)} />
      <div className="ref-nc__buttons">
        <Button variant="ghost" onClick={() => { setLabel(channel.label); setEditing(false); }}>Cancel</Button>
        <Button type="submit" variant="primary" disabled={locked || !label.trim() || label.trim() === channel.label}>Save name</Button>
      </div>
    </form>}
    <div className="ref-nc__card nt-channel">
      <SwitchField label="Channel enabled" stateText="" checked={channel.enabled} disabled={locked || editing}
        onChange={enabled => void hub.change({ kind: "toggle", id, enabled })} />
      <Facts channel={channel} />
      <p className="ngds-helper">{delivery.tone !== "ok" && delivery.label + ". "}
        {channel.configured && "Configured means details are stored. "}Last sent includes tests.</p>
      {result?.kind !== "test" && <Feedback hub={hub} offline={offline} slot={id} />}
    </div>
    <Card title="Test delivery" icon={<Send aria-hidden="true" />}>
      <div><p>{TEST_BYPASS_COPY}</p>
        <p className="ngds-helper">Simulation only. No message leaves this page.</p>
        <Test full hub={hub} offline={offline || editing} channel={channel} />
      </div>
    </Card>
    {!locked && !editing && <a className="nt-link" href={detail(id) + "/replace"}>
      <KeyRound aria-hidden="true" />Replace credentials<ChevronRight aria-hidden="true" />
    </a>}
    <button className="ref-sectionaction nt-delete" disabled={locked || editing} onClick={() => setConfirm(true)}>
      <Trash2 aria-hidden="true" />Delete channel
    </button>
    {confirm && !locked && <ConfirmDialog destructive title={"Delete " + channel.label + "?"} confirmLabel="Delete channel"
      onCancel={() => setConfirm(false)} onConfirm={() => {
        setConfirm(false);
        void hub.change({ kind: "delete", id }).then(saved => {
          if (saved?.phase === "done" && window.location.hash === detail(id)) window.location.replace(root);
        });
      }}>
      <p>This removes the stored credentials and stops alerts to this destination. Alert rules and Journal history stay unchanged.</p>
    </ConfirmDialog>}
  </>;
}

export function Notifications({ path, ...props }: Props & { path: string }) {
  const state = useSyncExternalStore(props.hub.subscribe, props.hub.read, props.hub.read);
  const [id, step, extra] = path.split("/").slice(3);
  const channel = state.items.find(c => c.channel_id === id);
  const form = id === "add" && !step || channel && step === "replace";
  return <div className="ref-nc nt-workspace">
    {props.offline && <StateNotice kind="unavailable" title="Hub disconnected">Showing last known notification settings.</StateNotice>}
    {!id ? <Overview {...props} />
      : form && !extra ? <Credentials {...props} channel={channel} />
      : channel && !step ? <ChannelDetail {...props} channel={channel} />
      : <><Back href={root} /><Title>Channel unavailable</Title></>}
  </div>;
}
