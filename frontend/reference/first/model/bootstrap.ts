/**
 * Living Bootstrap presentation (UX W09A, DS-M02). Pure.
 *
 * The precedence is the D4.4.1 contract, in its exact order
 * (APPLIANCE_FIRST_BOOT_PRESENTATION.md §2); copy follows
 * `scripts/appliance/bootstrap/service.py` `presentation()` in meaning.
 * Growth stage and pose only illustrate the supplied evidence: nothing
 * here estimates progress, time, or a cause the record does not state.
 */
import type { GrowthPose, GrowthStage } from "../../../src/design-system";
import type { ApplianceReason, ApplianceStatus, NetworkObservation, StatusPoll } from "../fixtures/bootstrap";

export type PresentationKey =
  | "status_unavailable"
  | "convergence_in_progress"
  | "waiting_for_network"
  | "starting"
  | "ready"
  | "retryable_failure"
  | "terminal_failure";

/** §2 precedence, verbatim order. The observation refines only `starting`. */
export function presentationKey(status: ApplianceStatus | null, network?: NetworkObservation): PresentationKey {
  if (!status) return "status_unavailable";
  switch (status.state) {
    case "ready":
      return "ready";
    case "failed":
      return status.retryable === "true" && status.action_required === "none" ? "retryable_failure" : "terminal_failure";
    case "preparing":
    case "waiting":
      return "convergence_in_progress";
    case "starting":
      return network?.state === "waiting_for_network" ? "waiting_for_network" : "starting";
    default:
      return "status_unavailable";
  }
}

export const LABEL: Record<PresentationKey, string> = {
  status_unavailable: "Checking",
  convergence_in_progress: "Preparing",
  waiting_for_network: "Waiting for network",
  starting: "Starting",
  ready: "Setup complete",
  retryable_failure: "Couldn't finish",
  terminal_failure: "Needs attention",
};

const REASON_HUMAN: Record<ApplianceReason, string> = {
  storage_growth_failed: "Your hub couldn't finish setting up its storage card.",
  storage_io_failed: "Your hub had trouble reading from or writing to its storage card.",
  storage_readonly: "Your hub's storage card stopped accepting changes.",
  network_unavailable: "Your hub doesn't have a usable network connection.",
  payload_invalid: "The NodeGarden software on the storage card didn't pass its integrity check.",
  docker_unavailable: "A system component that NodeGarden runs on isn't available.",
  service_convergence_failed: "NodeGarden's services couldn't be started.",
  interrupted_initialization: "An earlier setup attempt was interrupted.",
};

/** The precise technical sentence per reason, for diagnostics. */
export const REASON_TEXT: Record<ApplianceReason, string> = {
  storage_growth_failed: "The root filesystem did not finish growing to fill the storage card.",
  storage_io_failed: "Reading from or writing to the storage card failed.",
  storage_readonly: "The storage card could not be written to.",
  network_unavailable: "No usable network connection was available.",
  payload_invalid: "The NodeGarden software on the storage card failed verification.",
  docker_unavailable: "The container runtime was not available.",
  service_convergence_failed: "NodeGarden's services could not be brought up.",
  interrupted_initialization: "An earlier setup attempt was interrupted.",
};

/** Approved conservative guidance, verbatim (service.py TERMINAL_GUIDANCE). */
const TERMINAL_GUIDANCE: Partial<Record<ApplianceReason, string>> = {
  payload_invalid:
    "NodeGarden couldn't verify the software on the storage card. Automatic retry is disabled. For a fresh installation, recreating the installation media from a verified NodeGarden release may be appropriate. If data on the storage card matters, preserve the storage card rather than blindly reflashing it.",
  storage_growth_failed:
    "NodeGarden could not complete first-boot storage expansion. Automatic retry is disabled. Check the storage capacity and health. For a fresh installation, recreating the appliance on supported storage may be appropriate.",
  storage_readonly:
    "The system storage became read-only. NodeGarden deliberately stopped recovery attempts that could cause more writes. Preserve important data and inspect or replace the storage before continuing.",
};
const TERMINAL_FALLBACK =
  "Don't erase or reflash the storage card yet; it may hold data you want to keep. Technical details below show what NodeGarden recorded. Review them before you decide what to do.";
export const DATA_NOT_SAFE = "NodeGarden reported that data on the storage card may not be safe.";
const KEEP_POWERED = "Keep your hub powered on.";

export type BootstrapView = {
  key: PresentationKey;
  label: string;
  headline: string;
  /**
   * The one supporting line under the headline. In states that need the
   * person it carries the actionable reason; otherwise a concise
   * instruction or explanation (owner revision P3-OE1).
   */
  explanation: string;
  /** What to do. Shown prominently only when `intervention`; otherwise in Technical details. */
  next: string;
  /** Supplementary startup history or technical explanation: Technical details only. */
  history?: string;
  caution?: string;
  /** Aura tone: neutral/active breathe; done/attention are steady. */
  tone: "neutral" | "active" | "done" | "attention";
  /** True when the record says the hub retries by itself. */
  automaticRetry: boolean;
  /**
   * Presentation only (owner revision P3-OE1): the guidance asks the
   * person to do something (a failure, a network to connect, an action the
   * record requires). It is then shown as prominent guidance; otherwise it
   * stays in Technical details.
   */
  intervention: boolean;
};

const join = (...parts: Array<string | undefined>) => parts.filter(Boolean).join(" ");
const hhmm = (iso: string | undefined) => (iso ? `${iso.slice(11, 16)} UTC` : undefined);

/*
 * Copy (owner revision P3-OE1, OPEN): one human headline and one supporting
 * line per state. Language candidates only; the state, precedence, retry
 * and readiness facts are the record's, unchanged.
 */
export function bootstrapView(status: ApplianceStatus | null, network?: NetworkObservation): BootstrapView {
  const key = presentationKey(status, network);
  const happened = status?.reason ? REASON_HUMAN[status.reason] : "";
  const base = { key, label: LABEL[key], automaticRetry: false, intervention: false };
  switch (key) {
    case "ready": {
      const at = hhmm(status?.updated_utc);
      return { ...base, tone: "done", headline: "You're ready to grow", explanation: at ? `Your hub finished starting up at ${at}.` : "Your hub finished starting up.", next: "Continue in the NodeGarden app." };
    }
    case "retryable_failure":
      return {
        ...base,
        tone: "attention",
        automaticRetry: true,
        intervention: true,
        headline: "Startup didn't finish this time",
        explanation: join(happened || "NodeGarden's setup stopped with an error.", "NodeGarden will try again by itself."),
        next: KEEP_POWERED,
        caution: status?.data_safe === "false" ? DATA_NOT_SAFE : undefined,
      };
    case "terminal_failure":
      return {
        ...base,
        tone: "attention",
        intervention: true,
        headline: "Something needs your attention",
        explanation: join(happened || "NodeGarden's setup stopped with an error, and the cause is not known.", "Setup has stopped."),
        next: (status?.reason && TERMINAL_GUIDANCE[status.reason]) || TERMINAL_FALLBACK,
        caution: status?.data_safe === "false" ? DATA_NOT_SAFE : undefined,
      };
    case "convergence_in_progress": {
      if (status?.reason === "network_unavailable") {
        return { ...base, label: LABEL.waiting_for_network, tone: "active", intervention: true, headline: "Waiting for a connection", explanation: happened, next: "Check that your hub is plugged into your router with an Ethernet cable. Keep it powered on while NodeGarden waits." };
      }
      const action = status?.action_required;
      if (action === "required") {
        return {
          ...base,
          tone: "active",
          intervention: true,
          headline: "Something needs your attention",
          explanation: join(happened, "NodeGarden is getting ready and reported that it needs something from you."),
          next: "Open Technical details to see what NodeGarden recorded.",
        };
      }
      return {
        ...base,
        tone: "active",
        headline: "Getting things ready",
        explanation: "Keep your hub powered on. This can take a while.",
        next: action === "none" ? join(KEEP_POWERED, "NodeGarden doesn't need anything else from you right now.")
          : action === "optional" ? join(KEEP_POWERED, "Technical details show what NodeGarden is waiting for.")
            : KEEP_POWERED,
        history: join(happened, "Your hub is getting ready."),
      };
    }
    case "waiting_for_network": {
      const ambiguous = network?.state === "waiting_for_network" && network.reason === "ambiguous_lan_address";
      return {
        ...base,
        tone: "active",
        intervention: true,
        headline: "Waiting for a connection",
        explanation: ambiguous ? "Your hub is connected to more than one network and can't tell which one to use." : "Your hub needs a network address from your router.",
        next: ambiguous
          ? "Leave just one network connection plugged in. Setup continues by itself once there is only one."
          : "Connect your hub to your router with an Ethernet cable, or check that the router is on. Setup continues by itself. Wi-Fi setup isn't available here yet.",
      };
    }
    case "starting":
      return { ...base, tone: "active", headline: "Bringing NodeGarden to life", explanation: "Keep your hub powered on while NodeGarden starts.", next: KEEP_POWERED, history: join("NodeGarden's services are starting.", happened) };
    default:
      return { ...base, tone: "neutral", headline: "Checking in with your hub", explanation: "No startup status yet. Keep your hub powered on.", next: "Keep your hub powered on; this page keeps checking.", history: "NodeGarden hasn't reported its startup state yet." };
  }
}

/** Stage reached by the supplied evidence (illustration, not progress). */
export function evidenceStage(key: PresentationKey): GrowthStage | null {
  switch (key) {
    case "status_unavailable": return 0;
    case "convergence_in_progress": return 1;
    case "starting":
    case "waiting_for_network": return 2;
    case "ready": return 3;
    default: return null; // failures keep the stage last reached
  }
}

/**
 * Growth art for a view: failures keep the stage last reached in this page
 * session (an unknown preceding stage deviates directly from the seed),
 * drooping for a retryable setback, kinked for an interruption.
 */
export function growthFor(key: PresentationKey, lastStage: GrowthStage): { stage: GrowthStage; pose: GrowthPose } {
  const stage = evidenceStage(key);
  if (stage !== null) return { stage, pose: "upright" };
  return { stage: lastStage, pose: key === "retryable_failure" ? "droop" : "kink" };
}

/** Poll state of the page: two consecutive failures make the view stale. */
export type PollState = {
  last: Extract<StatusPoll, { ok: true }> | null;
  consecutiveFailures: number;
  lastSuccessAt: number | null;
};

export const STALE_AFTER_FAILURES = 2;

export function pollReducer(state: PollState, response: StatusPoll, at: number): PollState {
  if (!response.ok) return { ...state, consecutiveFailures: state.consecutiveFailures + 1 };
  return { last: response, consecutiveFailures: 0, lastSuccessAt: at };
}

export const isStale = (s: PollState) => s.consecutiveFailures >= STALE_AFTER_FAILURES;

/**
 * The page's polling session for ONE fixture scenario. A different
 * scenario is a new session (new sequence, no verdict, no stage); an
 * answer that belongs to an earlier scenario is ignored, so it can never
 * restore that scenario's verdict.
 */
export type BootSession = {
  scenarioId: string;
  sequence: readonly StatusPoll[];
  index: number;
  poll: PollState;
  count: number;
  /** Stage last reached by evidence on this page (failures keep it). */
  lastStage: GrowthStage;
};

export function bootReceive(s: BootSession, from: string, sequence: readonly StatusPoll[], index: number): BootSession {
  if (from !== s.scenarioId) return s;
  const poll = pollReducer(s.poll, sequence[index], index);
  const stage = poll.last ? evidenceStage(bootstrapView(poll.last.status, poll.last.network).key) : null;
  return { ...s, sequence, index, poll, count: s.count + 1, lastStage: stage ?? s.lastStage };
}

export function startBoot(scenarioId: string, sequence: readonly StatusPoll[]): BootSession {
  const empty: BootSession = { scenarioId, sequence, index: 0, poll: { last: null, consecutiveFailures: 0, lastSuccessAt: null }, count: 0, lastStage: 0 };
  return bootReceive(empty, scenarioId, sequence, 0);
}

/**
 * Manual retry only when the record is a retryable failure AND the
 * helper's own predicate allows it, never while a request is in flight,
 * and never while the view is stale. Automatic retry is a separate fact.
 */
export function manualRetryOffered(view: BootstrapView, poll: PollState["last"], inFlight: boolean, stale: boolean): boolean {
  return view.key === "retryable_failure" && poll?.retryPredicate === "allow" && !inFlight && !stale;
}

/** Browser-local copy for retry bridge answers (APPLIANCE_RETRY_BRIDGE.md). */
export function retryNote(status: 202 | 409 | 429): string | null {
  if (status === 202) return "Trying again…";
  if (status === 429) return "NodeGarden is already trying again.";
  return null; // 409: silent reconcile with an immediate re-read
}

/* ---------------- Diagnostics ---------------- */

const SECRET_KEY = /pass|psk|ssid|secret|token|credential|key/i;

/**
 * Sanitised diagnostics text for Copy diagnostics: recorded facts only, no
 * secrets, no invented root cause. Keys that could carry credentials are
 * dropped rather than masked, so a copied report never contains them.
 */
export function diagnosticsText(input: {
  view: BootstrapView;
  poll: PollState;
  stale: boolean;
  extra?: Record<string, string>;
}): string {
  const { view, poll, stale } = input;
  const s = poll.last?.status;
  const rows: Array<[string, string]> = [
    ["presentation", view.key],
    ["stale", stale ? `yes (${poll.consecutiveFailures} failed polls)` : "no"],
    ["state", s?.state ?? "none"],
    ["reason", s?.reason ?? "none"],
    ["reason_text", s?.reason ? REASON_TEXT[s.reason] : "none"],
    ["retryable", s?.retryable ?? "not known"],
    ["action_required", s?.action_required ?? "not known"],
    ["data_safe", s?.data_safe ?? "unknown"],
    ["source", s?.source ?? "none"],
    ["boot_id", s?.boot_id ?? "none"],
    ["updated_utc", s?.updated_utc ?? "none"],
    ["unit", poll.last?.service.unit ?? "none"],
    ["unit_state", poll.last ? `${poll.last.service.active_state} (${poll.last.service.result})` : "none"],
    ["restart_policy", poll.last?.service.restart_policy ?? "none"],
    ["network_observation", poll.last?.network ? `${poll.last.network.state} (${poll.last.network.reason})` : "none"],
    ["live_check", "not performed; recorded evidence only"],
    ...Object.entries(input.extra ?? {}),
  ];
  return rows
    .filter(([k]) => !SECRET_KEY.test(k))
    .map(([k, v]) => `${k}: ${v}`)
    .join("\n");
}
