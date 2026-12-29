/**
 * FIXTURE ADAPTER — appliance startup status (UX W09A).
 *
 * Stands in for the independent appliance status service: the D4.1
 * `/api/status` document (docs/distribution/APPLIANCE_STATUS_CONTRACT.md),
 * the auxiliary network observation (APPLIANCE_FIRST_BOOT_PRESENTATION.md
 * §3) and the retry bridge on 8091 (APPLIANCE_RETRY_BRIDGE.md). Each
 * scenario is an authored sequence of poll responses. The reference never
 * contacts a status service, never starts a retry, restarts a unit or
 * reboots anything.
 */

export const APPLIANCE_REASONS = [
  "storage_growth_failed",
  "storage_io_failed",
  "storage_readonly",
  "network_unavailable",
  "payload_invalid",
  "docker_unavailable",
  "service_convergence_failed",
  "interrupted_initialization",
] as const;
export type ApplianceReason = (typeof APPLIANCE_REASONS)[number];

export type ApplianceState = "unknown" | "preparing" | "waiting" | "starting" | "ready" | "failed";

/** One D4.1 status document, as the status service would serve it. */
export type ApplianceStatus = {
  schema: "nodegarden-appliance-status/1";
  state: ApplianceState;
  reason: ApplianceReason | null;
  /** "true" | "false"; carries no meaning for `unknown` (D-5). */
  retryable: "true" | "false" | null;
  action_required: "none" | "optional" | "required" | null;
  /** Must be "unknown" when state is unknown (D-6). */
  data_safe: "true" | "false" | "unknown";
  source: "converge" | "installer" | "bootstrap" | "recovery";
  boot_id: string;
  updated_utc: string;
};

/** Auxiliary installer observation; only refines an authoritative `starting`. */
export type NetworkObservation =
  | { state: "waiting_for_network"; reason: "no_lan_address" | "ambiguous_lan_address"; attempts: number; waiting_since: string }
  | { state: "ready"; reason: "resolved"; hub_address: string };

/** Unit facts for the Startup Service diagnostics section (recorded, not live). */
export type StartupService = {
  unit: string;
  active_state: "activating" | "active" | "failed" | "inactive";
  result: string;
  restart_policy: string;
  restarts_this_boot: number;
};

export type StatusPoll =
  | {
      ok: true;
      status: ApplianceStatus;
      network?: NetworkObservation;
      service: StartupService;
      /** The D4.3.1 helper's pure predicate over this evidence (advisory). */
      retryPredicate: "allow" | "deny";
    }
  | { ok: false; error: "timeout" | "connection_refused" };

/** Retry bridge answer: 202 accepted (not success), 409 not eligible, 429 rate limited. */
export type RetryResponse = { status: 202 } | { status: 409; error: "not_eligible" } | { status: 429; error: "rate_limited"; retryAfter?: number };

export type BootstrapScenario = {
  id: string;
  label: string;
  polls: readonly StatusPoll[];
  /** What the retry bridge answers to Try again, and the polls after it. */
  retry?: { response: RetryResponse; after: readonly StatusPoll[] };
};

const BOOT = "5f0c2a6e-3d41-4b8e-9a77-1c2e3f405162";
const SERVICE_RUNNING: StartupService = { unit: "nodegarden-converge.service", active_state: "activating", result: "success", restart_policy: "on-failure, 60 s", restarts_this_boot: 0 };
const SERVICE_DONE: StartupService = { ...SERVICE_RUNNING, active_state: "active" };
const SERVICE_FAILED: StartupService = { ...SERVICE_RUNNING, active_state: "failed", result: "exit-code", restarts_this_boot: 1 };
const SERVICE_STOPPED: StartupService = { ...SERVICE_RUNNING, active_state: "failed", result: "exit-code (RestartPreventExitStatus)", restarts_this_boot: 0 };

function poll(
  state: ApplianceState,
  at: string,
  extra: Partial<ApplianceStatus> = {},
  service: StartupService = SERVICE_RUNNING,
  more: { network?: NetworkObservation; retryPredicate?: "allow" | "deny" } = {},
): StatusPoll {
  const unknown = state === "unknown";
  return {
    ok: true,
    status: {
      schema: "nodegarden-appliance-status/1",
      state,
      reason: null,
      retryable: unknown ? null : "false",
      action_required: unknown ? null : "none",
      data_safe: unknown ? "unknown" : "true",
      source: state === "ready" || state === "starting" ? "installer" : "converge",
      boot_id: BOOT,
      updated_utc: `2026-12-09T08:${at}Z`,
      ...extra,
    },
    service,
    network: more.network,
    retryPredicate: more.retryPredicate ?? "deny",
  };
}

const FAIL: StatusPoll = { ok: false, error: "timeout" };
const READY = poll("ready", "06:40", {}, SERVICE_DONE);

export const BOOTSTRAP_SCENARIOS: readonly BootstrapScenario[] = [
  {
    id: "first_boot",
    label: "First boot: checking → preparing → starting → ready",
    polls: [
      poll("unknown", "00:05"),
      poll("preparing", "01:10", { reason: "interrupted_initialization" }),
      poll("preparing", "02:30"),
      poll("starting", "04:50"),
      READY,
    ],
  },
  { id: "unavailable", label: "Status unavailable (no record yet)", polls: [poll("unknown", "00:05")] },
  {
    id: "converging",
    label: "Convergence in progress (action optional)",
    polls: [poll("preparing", "01:10", { action_required: "optional" })],
  },
  {
    id: "waiting_network",
    label: "Waiting for network (starting + installer observation)",
    polls: [
      poll("starting", "03:00", {}, SERVICE_RUNNING, { network: { state: "waiting_for_network", reason: "no_lan_address", attempts: 3, waiting_since: "2026-12-09T08:02:40Z" } }),
      poll("starting", "03:20", {}, SERVICE_RUNNING, { network: { state: "waiting_for_network", reason: "no_lan_address", attempts: 5, waiting_since: "2026-12-09T08:02:40Z" } }),
      poll("starting", "04:00", {}, SERVICE_RUNNING, { network: { state: "ready", reason: "resolved", hub_address: "192.168.1.42" } }),
      READY,
    ],
  },
  { id: "starting", label: "Starting (container runtime not yet available)", polls: [poll("starting", "04:10", { reason: "docker_unavailable" })] },
  { id: "ready_later_boot", label: "Ready on a later boot (growth catch-up)", polls: [READY] },
  {
    id: "retryable_manual",
    label: "Retryable failure, Try again allowed (202 → ready)",
    polls: [poll("failed", "05:00", { reason: "service_convergence_failed", retryable: "true" }, SERVICE_FAILED, { retryPredicate: "allow" })],
    retry: { response: { status: 202 }, after: [poll("starting", "05:40"), READY] },
  },
  {
    id: "retryable_auto",
    label: "Retryable failure, automatic retry only (helper denies)",
    polls: [
      poll("failed", "05:00", { reason: "service_convergence_failed", retryable: "true" }, SERVICE_FAILED, { retryPredicate: "deny" }),
      poll("starting", "06:05", {}, { ...SERVICE_RUNNING, restarts_this_boot: 1 }),
      READY,
    ],
  },
  {
    id: "retry_rate_limited",
    label: "Retryable failure, Try again answered 429",
    polls: [poll("failed", "05:00", { reason: "service_convergence_failed", retryable: "true" }, SERVICE_FAILED, { retryPredicate: "allow" })],
    retry: { response: { status: 429, error: "rate_limited", retryAfter: 60 }, after: [poll("failed", "05:05", { reason: "service_convergence_failed", retryable: "true" }, SERVICE_FAILED, { retryPredicate: "deny" })] },
  },
  {
    id: "terminal_storage",
    label: "Terminal failure: storage read-only, data may not be safe",
    polls: [poll("failed", "02:10", { reason: "storage_readonly", retryable: "false", action_required: "required", data_safe: "false" }, SERVICE_STOPPED)],
  },
  {
    id: "terminal_unknown",
    label: "Failure without a known cause (no retry claim)",
    polls: [poll("failed", "02:10", { reason: null, retryable: null, action_required: null, data_safe: "unknown" }, SERVICE_STOPPED)],
  },
  {
    id: "stale",
    label: "Ready, then the status page loses contact (stale)",
    polls: [READY, FAIL, FAIL, FAIL],
  },
];

export const bootstrapScenario = (id: string | null | undefined) =>
  BOOTSTRAP_SCENARIOS.find((s) => s.id === id) ?? BOOTSTRAP_SCENARIOS[0];
