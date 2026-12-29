import { useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore, type ReactNode } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import { ChevronDown, ChevronLeft, ChevronRight, CircleCheck, KeyRound, Plus, Send, Trash2 } from "lucide-react";
import type { NotificationChannel as Channel, NotificationChannelsResponse } from "../../api/settings";
import { Button } from "../../design-system/primitives/Button";
import { SwitchField } from "../../design-system/primitives/Choice";
import { ConfirmDialog } from "../../design-system/primitives/Dialog";
import { TextField } from "../../design-system/primitives/Field";
import { StateNotice } from "../../design-system/primitives/StateNotice";
import { useDraftGuard } from "../../hooks/useDraftGuard";
import { useNotificationChannels } from "../../hooks/useSettings";
import { Card } from "../nodes/ConfigurationCard";
import { Title } from "../onboarding/hardware/common";
import { busy, credentialError, NotificationOperations, visibleResults, type Result } from "./notificationsOperations";
import { channelDeliveryState, TEST_BYPASS_COPY } from "./settingsModel";
import "./notifications.css";

const root = "/settings/notifications";
const detail = (id: string) => root + "/" + encodeURIComponent(id);
const operations = new NotificationOperations();
type Props = { offline: boolean; results: Map<string, Result>; returnTo: (path: string) => void };
type ChannelProps = Props & { channel: Channel };
type ChannelList = Props & NotificationChannelsResponse;

// Duplicate labels are legal. Preserve the public ID on every decision
// about those channels, including the destructive confirmation.
function displayName(item: Channel, items: Channel[]) {
  return items.some(other => other.channel_id !== item.channel_id && other.label === item.label)
    ? item.label + " · " + item.channel_id : item.label;
}

function Feedback({ offline, results, slot, onChecked, returnTo }: Props & { slot: string; onChecked?: () => void }) {
  const cache = useQueryClient();
  const result = results.get(slot);
  if (!result) return null;
  const unknown = result.phase === "unknown";
  return <div className="nt-feedback" role={unknown || result.phase === "error" ? "alert" : "status"}>
    {result.message}
    {unknown && !offline && <button className="nc-sectionaction" type="button" onClick={async () => {
      const checked = await operations.check(cache, slot);
      if (checked?.phase !== "done") return;
      onChecked?.();
      if (slot === "create" || result.kind === "delete") returnTo(root);
      else if (result.kind === "replace") returnTo(detail(slot));
    }}>Check channels</button>}
  </div>;
}

function Back({ href, cancel }: { href: string; cancel?: () => void }) {
  return <Link className="st-back" to={href} onClick={event => {
    if (!event.ctrlKey && !event.metaKey && !event.altKey && !event.shiftKey) cancel?.();
  }}>
    {!cancel && <ChevronLeft aria-hidden="true" />}
    {cancel ? "Cancel" : href === root ? "Notifications" : "Settings"}
  </Link>;
}

function Credentials({ channel, ...props }: Props & { channel?: Channel }) {
  const cache = useQueryClient();
  const form = useRef<HTMLFormElement>(null);
  const token = useRef<HTMLInputElement>(null);
  const chat = useRef<HTMLInputElement>(null);
  const [label, setLabel] = useState("");
  const [enabled, setEnabled] = useState(true);
  const [error, setError] = useState("");
  const slot = channel?.channel_id ?? "create";
  const status = props.results.get(slot);
  const locked = props.offline || busy(status);
  const back = channel ? detail(slot) : root;
  const [entered, setEntered] = useState(false);
  const leaving = useRef(false);
  const [decision, decide] = useState<{ proceed: () => void; stay: () => void }>();
  useDraftGuard(!busy(status) && (entered || label !== "" || !enabled), (proceed, stay) => {
    if (leaving.current) proceed();
    else decide({ proceed, stay });
  });

  // The pair is held only in unnamed, masked DOM controls. Also clear it
  // before the browser freezes a page for its back/forward cache.
  useEffect(() => {
    const first = token.current!;
    const second = chat.current!;
    function clear() { first.value = second.value = ""; }
    window.addEventListener("pagehide", clear);
    return () => { window.removeEventListener("pagehide", clear); clear(); };
  }, []);

  function trackEntry() {
    setEntered(!!token.current?.value || !!chat.current?.value);
  }

  function submit() {
    if (locked || !token.current || !chat.current) return;
    if (!channel && !label.trim()) return setError("Enter a channel name.");
    const invalid = credentialError(token.current.value, chat.current.value);
    if (invalid) return setError(invalid);
    const request = operations.change(cache, channel ? { kind: "replace", id: slot }
      : { kind: "create", label: label.trim(), enabled },
      { bot_token: token.current.value.trim(), chat_id: chat.current.value.trim() });
    token.current.value = chat.current.value = "";
    setEntered(false);
    setError("");
    void request?.then(result => {
      if (form.current && result.phase === "done") {
        leaving.current = true;
        props.returnTo(result.created ? detail(result.created) : back);
      }
    });
  }

  return <>
    {busy(status) ? <Back href={root} /> : <Back href={back} cancel={() => { leaving.current = true; }} />}
    <span className="nt-emblem"><Send aria-hidden="true" /></span>
    <Title lead={channel ? "Enter both new details for " + channel.label + ". The name, enabled state and history stay the same."
      : "Receive garden alerts in your Telegram chat."}>
      {channel ? "Replace credentials" : "Connect Telegram."}
    </Title>
    <p className="ngds-helper">Use Send test after saving to check the connection.</p>
    {decision && <ConfirmDialog destructive title="Discard unsaved changes?" cancelLabel="Keep editing" confirmLabel="Discard"
      onCancel={() => { decision.stay(); decide(undefined); }}
      onConfirm={() => { decision.proceed(); decide(undefined); }} />}
    <form ref={form} className="nt-form" autoComplete="off" onSubmit={event => { event.preventDefault(); submit(); }}>
      {!channel && <TextField label="Channel name" placeholder="Garden alerts" value={label} autoComplete="off"
        onChange={event => setLabel(event.target.value)} disabled={locked} />}
      <div>
        <label className="ngds-field"><span className="ngds-field__label">Bot token</span>
          <input ref={token} onInput={trackEntry} className="ngds-input" type="password" autoComplete="new-password" spellCheck={false}
            placeholder="Enter your bot token" disabled={locked} />
        </label>
        <details><summary>How do I get a bot token?<ChevronDown aria-hidden="true" /></summary>
          <p>Open @BotFather in Telegram, send /newbot and follow the prompts. Keep the token private.</p>
        </details>
      </div>
      <div>
        <label className="ngds-field"><span className="ngds-field__label">Chat ID</span>
          <input ref={chat} onInput={trackEntry} className="ngds-input" type="password" autoComplete="new-password" spellCheck={false}
            placeholder="Enter your chat ID" disabled={locked} />
        </label>
        <details><summary>How do I find my chat ID?<ChevronDown aria-hidden="true" /></summary>
          <p>The chat ID identifies the destination. Send your bot a message in that chat.
            In the update received by your bot, look for <code>message.chat.id</code>. Keep any leading minus sign.</p>
        </details>
      </div>
      {!channel && <div className="nc-nc__card"><SwitchField label="Enable channel" stateText="" checked={enabled}
        disabled={locked} onChange={setEnabled} /></div>}
      {error && <p role="alert" className="ngds-field__error">{error}</p>}
      {status?.phase !== "done" && <Feedback {...props} slot={slot} onChecked={() => { leaving.current = true; }} />}
      <Button block type="submit" variant="primary" disabled={locked}>
        {channel ? "Replace credentials" : "Add channel"}
      </Button>
    </form>
  </>;
}

function Facts({ channel }: { channel: Channel }) {
  const value = channel.last_sent_at;
  const sent = value && /(?:Z|[+-]\d\d:\d\d)$/.test(value) && Number.isFinite(Date.parse(value))
    ? new Date(value).toISOString().replace(/\.\d{3}Z$/, "Z") : null;
  return <dl className="nc-nc__rows">
    <div><dt>Credentials</dt><dd className={channel.configured ? "nt-configured" : undefined}>
      {channel.configured ? <><CircleCheck aria-hidden="true" /> Configured</> : "Not configured"}
    </dd></div>
    <div><dt>Last sent</dt><dd>{sent
      ? <><time dateTime={sent}>{sent.replace("T", " ").replace("Z", " UTC")}</time>{!channel.last_sent_current && " (channel history)"}</>
      : value === null ? "Never" : "Unknown"}</dd></div>
  </dl>;
}

function Test({ channel, full, ...props }: ChannelProps & { full?: boolean }) {
  const cache = useQueryClient();
  const id = channel.channel_id;
  const state = props.results.get(id);
  const locked = props.offline || busy(state) || !channel.configured;
  function send() { void operations.change(cache, { kind: "test", id, configVersion: channel.config_version }); }
  return <>
    {full ? <Button variant="primary" block disabled={locked} onClick={send}>Send test message</Button>
      : <button className="nc-sectionaction" type="button" disabled={locked} onClick={send}>Send test</button>}
    {state?.kind === "test" && <Feedback {...props} slot={id} />}
  </>;
}

function Overview({ rules, global_notifications_enabled: global, items, ...props }: ChannelList & { rules: ReactNode }) {
  const cache = useQueryClient();
  const { offline, results } = props;
  return <>
    <Back href="/settings" />
    <Title>Notifications</Title>
    <div className="nc-nc__card">
      <SwitchField label="Send notifications" stateText="" checked={global} disabled={offline || busy(results.get("global"))}
        onChange={enabled => void operations.change(cache, { kind: "global", enabled })} />
      <p className="ngds-helper">Turning this off stops automatic delivery. Alerts still trigger and appear inside NodeGarden.</p>
      <Feedback {...props} slot="global" />
    </div>
    <div className="nt-heading"><h2>Channels</h2>
      {!offline && !busy(results.get("create")) && <Link className="st-create" to={root + "/add"}><Plus aria-hidden="true" />Add channel</Link>}
    </div>
    {!results.get("create")?.created && <Feedback {...props} slot="create" />}
    {[...results].map(([id, state]) => id !== "global" && id !== "create" && !items.some(c => c.channel_id === id)
      && (busy(state) || state.kind === "delete") && <Feedback key={id} {...props} slot={id} />)}
    {!items.length && !offline && <StateNotice title="No channels yet" kind="empty">
      Add a Telegram channel to receive alerts outside NodeGarden.
    </StateNotice>}
    {items.length === 1 && <p className="ngds-helper">{TEST_BYPASS_COPY}</p>}
    {items.map(channel => {
      const id = channel.channel_id;
      return <article className="nc-nc__card nt-channel" key={id}>
        <Link className="nt-link" to={detail(id)}><Send aria-hidden="true" />
          <span><strong>{displayName(channel, items)}</strong><span className="st-description">
            Telegram · {channel.enabled ? "Enabled" : "Disabled"}
          </span></span><ChevronRight aria-hidden="true" />
        </Link>
        <Facts channel={channel} />
        {items.length > 1 && <p className="ngds-helper">{TEST_BYPASS_COPY}</p>}
        <Test {...props} channel={channel} />
        {results.get(id)?.kind !== "test" && <Feedback {...props} slot={id} />}
      </article>;
    })}
    {items.length > 0 && <p className="ngds-helper">Automatic delivery also needs a rule with notifications on and an enabled,
      configured channel. Last sent includes tests.</p>}
    {rules}
  </>;
}

function ChannelDetail({ channel, name, global, ...props }: ChannelProps & { name: string; global: boolean }) {
  const cache = useQueryClient();
  const [confirm, setConfirm] = useState(false);
  const [editing, setEditing] = useState(false);
  const [label, setLabel] = useState(channel.label);
  const id = channel.channel_id;
  const result = props.results.get(id);
  const locked = props.offline || busy(result);
  const delivery = channelDeliveryState(global, channel);

  return <>
    <Back href={root} />
    <Title>{name}</Title>
    <div className="nt-heading"><span className="st-description">Telegram</span>
      {!editing && <button className="nc-sectionaction" disabled={locked} onClick={() => {
        setLabel(channel.label);
        setEditing(true);
      }}>Edit name</button>}
    </div>
    {editing && <form className="nt-form" onSubmit={event => {
      event.preventDefault();
      if (locked || !label.trim() || label.trim() === channel.label) return;
      void operations.change(cache, { kind: "rename", id, label: label.trim() })?.then(saved => {
        if (saved.phase === "done") setEditing(false);
      });
    }}>
      <TextField label="Channel name" autoFocus disabled={locked} value={label} onChange={event => setLabel(event.target.value)} />
      <div className="nc-nc__buttons">
        <Button variant="ghost" onClick={() => setEditing(false)}>Cancel</Button>
        <Button type="submit" variant="primary" disabled={locked || !label.trim() || label.trim() === channel.label}>Save name</Button>
      </div>
    </form>}
    <div className="nc-nc__card nt-channel">
      <SwitchField label="Channel enabled" stateText="" checked={channel.enabled} disabled={locked || editing}
        onChange={enabled => void operations.change(cache, { kind: "toggle", id, enabled })} />
      <Facts channel={channel} />
      <p className="ngds-helper">{delivery.tone !== "ok" && delivery.label + ". "}
        {channel.configured && "Configured means details are stored. "}Last sent includes tests.</p>
      {result?.kind !== "test" && <Feedback {...props} slot={id} />}
    </div>
    <Card title="Test delivery" icon={<Send aria-hidden="true" />}>
      <div><p>{TEST_BYPASS_COPY}</p>
        <p className="ngds-helper">A test checks the connection. Automatic alerts also need a rule with notifications on.</p>
        <Test full {...props} offline={props.offline || editing} channel={channel} />
      </div>
    </Card>
    {!locked && !editing && <Link className="nt-link" to={detail(id) + "/replace"}>
      <KeyRound aria-hidden="true" />Replace credentials<ChevronRight aria-hidden="true" />
    </Link>}
    <button className="nc-sectionaction nt-delete" disabled={locked || editing} onClick={() => setConfirm(true)}>
      <Trash2 aria-hidden="true" />Delete channel
    </button>
    {confirm && !locked && <ConfirmDialog destructive title={"Delete " + name + "?"} confirmLabel="Delete channel"
      onCancel={() => setConfirm(false)} onConfirm={() => {
        setConfirm(false);
        void operations.change(cache, { kind: "delete", id })?.then(saved => {
          if (saved.phase === "done") props.returnTo(root);
        });
      }}>
      <p>This removes the stored credentials and stops alerts to this destination. Alert rules and Journal history stay unchanged.</p>
    </ConfirmDialog>}
  </>;
}

export function Notifications({ path, offline, rules }: { path: string; offline: boolean; rules: ReactNode }) {
  const query = useNotificationChannels();
  const data = query.data;
  const results = visibleResults(useSyncExternalStore(operations.subscribe, operations.read, operations.read), data);
  const navigate = useNavigate();
  const { key } = useLocation();
  // The detail may unmount when its deletion becomes visible in a fresh
  // list. Only its original route visit may still return to the overview.
  const visit = useRef<string | null>(null);
  useLayoutEffect(() => {
    visit.current = key;
    return () => { visit.current = null; };
  }, [key]);
  function returnTo(target: string) {
    if (visit.current === key && target !== path) void navigate(target, { replace: true });
  }
  const unavailable = offline || query.isError || query.isPaused;
  const props = { results, returnTo, offline: unavailable };
  const channel = data?.items.find(row => [detail(row.channel_id), detail(row.channel_id) + "/replace"].includes(path));
  const selected = channel && data && { ...channel, label: displayName(channel, data.items) };
  const add = path === root + "/add";
  return <div className="nc-nc nt-workspace" key={path}>
    {unavailable && <StateNotice kind="unavailable" title={offline ? "Hub disconnected" : "Channels unavailable"}
      action={!offline && <Button onClick={() => void query.refetch()}>Check channels</Button>}>
      {data ? "Showing last known notification settings." : "Notification settings are unavailable."}
    </StateNotice>}
    {path === root && data ? <Overview {...props} {...data} rules={rules} />
      : add || (selected && path.endsWith("/replace")) ? <Credentials {...props} offline={unavailable || !data} channel={selected} />
      : selected && data && channel ? <ChannelDetail {...props} name={selected.label} channel={channel} global={data.global_notifications_enabled} />
      : <>
        <Back href={path === root ? "/settings" : root} />
        <Title>{path === root ? "Notifications" : data && !unavailable ? "Channel unavailable" : "Channel"}</Title>
        {query.isPending && !offline && <p role="status">Loading notification settings…</p>}
        {[...results.keys()].map(id => path === detail(id) && <Feedback key={id} {...props} slot={id} />)}
        {path === root && rules}
      </>}
  </div>;
}
