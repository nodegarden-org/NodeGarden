/** In-memory Journal API double. The browser never calls the production API.
 * Wire projections and clock cases are bound in test_alpha_p4_journal*. */
import type {
  CreateJournalEntryRequest, JournalContextEntity, JournalEffective, JournalAlertItem, JournalItem, JournalItemDetail,
  JournalScope, PatchJournalEntryRequest,
} from "../../src/api/journal";
import { calendarRange, sortItems, subtypeAllowsFuture } from "../../src/features/journal/journalUtils";
import type { World } from "../daily/world";
import { journalFixture, readMonth, scopes } from "./model/journal";
import { scopeKey } from "./model/journalAuthor";
import history from "./fixtures/journal-hub.json";
import connected from "./fixtures/journal-connected.json";
import focus from "./fixtures/journal-focus.json";
import wire from "./fixtures/journal-authoring.json";

export type Zone = "Europe/Berlin" | "UTC";
export type JournalMode = "normal" | "lost" | "conflict" | "refused" | "offline";
export type JournalSettings = { book: JournalBook; zone: Zone; mode: JournalMode; world: World };
type Context = JournalItem["context"];
const globalContext: Context = { garden: null, system: null, node: null, related: [] };

export function destinations(world: World) {
  const targets = new Map<string, { label: string; context: Context }>();
  targets.set("global:", { label: "Global journal", context: globalContext });
  const entity = (entity_type: JournalContextEntity["entity_type"], entity_id: string, name: string): JournalContextEntity =>
    ({ entity_type, entity_id, current_name: name, snapshot_name: name, availability: "available" });
  for (const g of world.gardens) {
    targets.set("garden:" + g.id, { label: "Garden · " + g.name, context: { ...globalContext, garden: entity("garden", g.id, g.name) } });
  }
  for (const s of world.systems.values()) {
    const parent = targets.get("garden:" + s.gardenId)?.context;
    if (parent) targets.set("system:" + s.id, { label: "System · " + s.name + " · " + parent.garden?.current_name,
      context: { ...parent, system: entity("system", s.id, s.name) } });
  }
  for (const n of world.nodes.values()) {
    const parent = targets.get(n.systemId ? "system:" + n.systemId : "garden:" + n.gardenId)?.context;
    if (parent?.garden?.entity_id === n.gardenId) targets.set("node:" + n.hardwareId, {
      label: "Node · " + n.name + " · " + n.hardwareId,
      context: { ...parent, node: entity("node", n.hardwareId, n.name) },
    });
  }
  return targets;
}

export function hubDay(zone: Zone) {
  return zone === "UTC" ? wire.utc.today : history.history.state.today;
}

// The Journal state provides the day and zone. Only the scenario supplies now.
export function hubClock(zone: Zone) {
  return { zone, instant: history.instant };
}

// For the two simulated zones, use explicit IANA offsets, independent of
// browser time. ZoneInfo's default fold=0 takes the pre-transition offset
// in a gap or repeated hour. The Hub test binds both sides of each transition.
function effectiveAt({ date, time }: JournalEffective, zone: Zone) {
  if (!time) return null;
  const local = date + "T" + time;
  if (zone === "UTC") return local + "+00:00";
  const wall = Date.parse(local + "Z");
  const fmt = new Intl.DateTimeFormat("en", { timeZone: zone, timeZoneName: "longOffset" });
  const offset = (ms: number) => fmt.formatToParts(ms).find(p => p.type === "timeZoneName")!.value.slice(3);
  const prior = offset(wall - 86400000);
  const next = offset(wall + 86400000);
  const selected = offset(Date.parse(local + prior)) === prior || offset(Date.parse(local + next)) !== next ? prior : next;
  return local + selected;
}

export class JournalRefusal extends Error {
  readonly current?: JournalItemDetail;
  constructor(message: string, current?: JournalItemDetail) { super(message); this.current = current; }
}

export class JournalBook {
  private readonly fixture;
  private readonly entries = new Map<string, JournalItemDetail>();
  private readonly requests = new Map<string, { signature: string; id: string }>();
  private changed = false;
  private sequence = 0;

  private readonly connected: boolean;

  private readonly includeHistory: boolean;
  private readonly projected?: JournalAlertItem[];

  private readonly readOnly: boolean;

  constructor(scenario: string, projected?: JournalAlertItem[], readOnly = false) {
    this.readOnly = readOnly;
    // In the ordinary installation the recorded Journal history predates
    // the panel snapshot. Explicit attention scenarios supply their own
    // complete alert projection, independent of the panel's display limit.
    this.includeHistory = scenario === "history";
    this.projected = projected;
    this.connected = scenario === "connected";
    this.fixture = journalFixture(scenario);
    const details = { ...focus.details, [connected.moved.item_id]: connected.moved } as Record<string, JournalItemDetail>;
    for (const w of Object.values(this.fixture.windows)) {
      for (const row of w.items) {
        if (row.item_type !== "entry") continue;
        const detail = details[row.item_id];
        if (detail?.item_id === row.item_id && detail.revision === row.revision) this.entries.set(row.item_id, detail);
      }
    }
  }

  get hasHistory() {
    return this.entries.size > 0 || Object.values(this.fixture.windows).some(w => w.items.some(i => i.item_type === "alert"));
  }

  get(id: string) { return this.entries.get(id); }

  month(month: string, zone: Zone) {
    const result = readMonth(this.fixture, month);
    if (!this.projected && !this.changed && zone === "Europe/Berlin") return result;
    const { dateFrom, dateTo } = calendarRange(month);
    const manual = [...this.entries.values()].map(row => {
      const instant = row.time.effective_at;
      if (!instant || zone === row.time.timezone) return row;
      // Only the list is projected. Editing still uses the original detail,
      // so text-only changes cannot reinterpret the recorded instant.
      const date = new Date(instant);
      const local = new Intl.DateTimeFormat("sv-SE", { timeZone: zone, year: "numeric", month: "2-digit",
        day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit" }).format(date).replace(" ", "T");
      const offset = new Intl.DateTimeFormat("en", { timeZone: zone, timeZoneName: "longOffset" })
        .formatToParts(date).find(p => p.type === "timeZoneName")!.value.slice(3) || "+00:00";
      return { ...row, time: { ...row.time, timezone: zone, effective_date: local.slice(0, 10), effective_at: local + offset } };
    }).filter(({ time }) => dateFrom <= time.effective_date && time.effective_date <= dateTo);
    const historyRows = result.items.filter(i => i.item_type === "alert");
    const rows = !this.projected ? historyRows : this.includeHistory
      ? [...historyRows.filter(r => !this.projected?.some(p => p.item_id === r.item_id)), ...this.projected]
      : this.projected;
    const alerts = rows.map(row => {
      if (zone !== "UTC") return row;
      // The bounded connected fixture includes a midnight crossing.
      const projected = connected.utcAlerts.find(i => i.item_id === row.item_id);
      if (projected && this.connected) return projected as typeof row;
      const utc = (s: string) => new Date(s).toISOString().slice(0, 19) + "+00:00";
      const start = utc(row.alert_episode.triggered_at);
      return { ...row, time: { ...row.time, timezone: zone, effective_date: start.slice(0, 10),
        effective_at: start, end_at: row.time.end_at && utc(row.time.end_at) } };
    }).filter(row => dateFrom <= row.time.effective_date && row.time.effective_date <= dateTo);
    const items: JournalItem[] = [...manual, ...alerts];
    const optionsFor = (key: typeof scopes[number]) => {
      const unique = new Map<string, JournalContextEntity>();
      for (const item of [...alerts, ...manual.sort((a,b) => a.time.effective_date.localeCompare(b.time.effective_date) || sortItems(a,b))]) {
        const entity = item.context[key];
        if (entity) unique.set(entity.entity_id, entity);
      }
      return [...unique.values()].sort((a,b) => (a.current_name ?? a.snapshot_name ?? "").localeCompare(b.current_name ?? b.snapshot_name ?? ""));
    };
    return { items, sources: result.sources, options: {
      gardens: optionsFor("garden"), systems: optionsFor("system"), nodes: optionsFor("node"),
      sources: result.sources, subtypes: [...new Set(manual.map(row => row.subtype))],
    } };
  }

  private context(scope: JournalScope, targets: ReturnType<typeof destinations>) {
    const target = targets.get(scopeKey(scope));
    if (!target) throw new JournalRefusal("This context is no longer available. Choose another.");
    return target.context;
  }

  private validate(item: JournalItemDetail, zone: Zone) {
    if (!item.title.trim() || [...item.title.trim()].length > 160 || [...(item.body ?? "")].length > 20000)
      throw new JournalRefusal("Check your title and notes.");
    const { effective_date, effective_at } = item.time;
    const future = effective_at ? Date.parse(effective_at) > Date.parse(history.instant) : effective_date > hubDay(zone);
    if (future && !subtypeAllowsFuture(item.subtype))
      throw new JournalRefusal("Only expectations can be ahead of the hub clock. Choose an earlier date or time.");
    this.entries.set(item.item_id, item);
    this.changed = true;
    return item;
  }

  create(body: CreateJournalEntryRequest, zone: Zone, targets: ReturnType<typeof destinations>) {
    if (this.readOnly) throw new JournalRefusal("The demo is read only.");
    const { client_request_id, effective, title, subtype, scope } = body;
    const signature = JSON.stringify([title.trim(), body.body ?? null, subtype, effective.date, effective.time ?? null, scopeKey(scope)]);
    const replay = this.requests.get(client_request_id);
    if (replay) {
      if (signature !== replay.signature) throw new JournalRefusal("This request already saved different content.");
      const existing = this.entries.get(replay.id);
      if (!existing) throw new JournalRefusal("This entry was already deleted.");
      return existing;
    }
    const id = "je_" + (0x1000 + ++this.sequence).toString(16).padStart(16, "0");
    const item = this.validate({
      item_type: "entry", category: "activity", item_id: id, revision: 1, title: title.trim(), subtype,
      body: body.body ?? null, body_preview: preview(body.body), context: this.context(scope, targets),
      time: { ...timestamp(effective, zone), recorded_at: history.instant },
      allowed_actions: ["open", "edit", "delete"], grow: null, media: [],
    }, zone);
    this.requests.set(client_request_id, { signature, id });
    return item;
  }

  private current(id: string, revision: number) {
    const current = this.entries.get(id);
    if (!current) throw new JournalRefusal("Entry no longer available. Reload the journal.");
    if (current.revision !== revision) throw new JournalRefusal("This entry changed on the hub.", current);
    return current;
  }

  patch(id: string, request: PatchJournalEntryRequest, zone: Zone, targets: ReturnType<typeof destinations>) {
    if (this.readOnly) throw new JournalRefusal("The demo is read only.");
    const current = this.current(id, request.expected_revision);
    const body = request.body === undefined ? current.body : request.body;
    return this.validate({
      ...current, revision: current.revision + 1, subtype: request.subtype ?? current.subtype,
      title: request.title?.trim() ?? current.title, body, body_preview: preview(body),
      time: request.effective ? { ...current.time, ...timestamp(request.effective, zone) } : current.time,
      context: request.scope ? this.context(request.scope, targets) : current.context,
    }, zone);
  }

  remove(item: JournalItemDetail) {
    if (this.readOnly) throw new JournalRefusal("The demo is read only.");
    // Simulated GET guard. The actual DELETE takes only the ID and cannot
    // prevent another write between the GET and DELETE.
    this.current(item.item_id, item.revision);
    this.entries.delete(item.item_id);
    // Retain the request ID so a late replay cannot recreate a deleted entry.
    this.changed = true;
  }
}

function preview(body?: string | null) { return body == null ? null : [...body].slice(0, 240).join(""); }
function timestamp(effective: JournalEffective, zone: Zone): Omit<JournalItem["time"], "recorded_at"> {
  return { timezone: zone, effective_date: effective.date, effective_at: effectiveAt(effective, zone),
    precision: effective.time ? "datetime" : "date" };
}
