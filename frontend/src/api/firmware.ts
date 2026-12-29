import { apiJsonRequest, apiUploadRequest, apiBlobRequest } from "./client";

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

/**
 * A serial device the hub can see, described by what udev actually knows.
 *
 * `likely_esp32` means the USB-serial bridge chip is one ESP32 boards
 * commonly use — not that the board was identified. Nothing here names a
 * board profile; that choice stays with the user.
 */
export type SerialDevice = {
  port: string;
  description: string;
  vendor: string | null;
  model: string | null;
  serial: string | null;
  vid: string | null;
  pid: string | null;
  likely_esp32: boolean;
};

export type FlashContext = {
  hub_usb_devices: SerialDevice[];
  firmware_version: string;
  firmware_build_hash: string;
  board_profiles: {
    board_profile_id: string;
    profile_key?: string;
    display_name: string;
    has_camera: boolean;
    /** Which firmware target this board is flashed from ("esp32"). */
    firmware_target?: string | null;
  }[];
  /** Firmware targets these boards use, with their released flash layout. */
  firmware_targets?: FlashTargetSummary[];
  wifi_ssid: string;
  wifi_password_cached: boolean;
  hub_address: string;
  /**
   * Canonical flash layout, served by the hub so no client hardcodes it.
   * app_partition_offset is null when installed targets disagree — read
   * firmware_targets, or the flash plan, in that case.
   */
  app_partition_offset: number | null;
  nvs_partition_offset: number;
  nvs_partition_size: number;
};

export type FlashTargetSummary = {
  target_id: string;
  available: boolean;
  error?: string;
  mcu_family?: string;
  chip?: string;
  application_offset?: number;
  nvs_partition_offset?: number;
  nvs_partition_size?: number;
  artifacts?: {
    role: string;
    offset: number;
    size: number | null;
    sha256: string | null;
    source: string;
  }[];
};

/**
 * One write in the canonical flash plan.
 *
 * `origin: "static"` is a released target artifact — not secret, fetched from
 * `url` and safe to cache. `origin: "generated"` is this node's provisioning
 * image, POSTed for on demand and never cached.
 */
export type FlashPlanStep = {
  role: string;
  offset: number;
  size: number;
  origin: "static" | "generated";
  filename: string;
  sha256: string | null;
  url: string;
};

/**
 * The plan every flash path executes: hub-direct, Web Serial and the offline
 * download package all write exactly these roles at exactly these offsets.
 * A flash starts from an erased chip, so the plan includes the boot artifacts
 * (bootloader, partition table, otadata) as well as the application and NVS.
 */
export type FlashPlan = {
  board_profile_id: string;
  target_id: string;
  mcu_family: string;
  chip: string;
  flash_size: string;
  flash_mode: string;
  flash_freq: string;
  erase_before_write: boolean;
  steps: FlashPlanStep[];
};

export type OtaFirmwareManifest = {
  version: string;
  build_hash: string;
  sha256: string;
  file_size: number;
  uploaded_at: string;
  changelog: string | null;
};

/**
 * Whether an artifact can be installed over the air (OTA v1): the hub's
 * binding check, decided on the artifact's bytes. An incompatible artifact
 * is still stored and still installs over USB.
 */
export type OtaV1Verdict = {
  compatible: boolean;
  reason_code: string | null;
};

export type OtaSupport = {
  /** The hub-wide OTA gate. False on every production hub today. */
  enabled: boolean;
  reason_code: string | null;
};

/** Lifecycle states, as `docs/OTA_HUB_PRODUCT_INTEGRATION.md` §4.7 lists them. */
export type OtaOperationState =
  | "queued"
  | "dispatched"
  | "downloading"
  | "installed"
  | "verifying"
  | "unknown"
  | "succeeded"
  | "failed"
  | "rolled_back"
  | "declined"
  | "expired"
  | "cancelled"
  | "abandoned";

export type OtaStateClass = "active" | "unresolved" | "terminal";

export type OtaInstallationOutcome =
  | "pending"
  | "unknown"
  | "installed_and_verified"
  | "not_installed"
  | "rolled_back";

/**
 * One operation, flat. `delivery_status` is the MQTT transport only and never
 * an installation result; `state` and `installation_outcome` are.
 */
export type OtaOperationSummary = {
  operation_id: string;
  command_id: string | null;
  node_generation: string | null;
  protocol_v: 1 | null;
  delivery_status: string | null;
  state: OtaOperationState;
  state_class: OtaStateClass;
  installation_outcome: OtaInstallationOutcome;
  explanation: string;
  outcome_class: string | null;
  outcome_reason: string | null;
  unknown_reason: string | null;
  artifact_sha256: string;
  target_version: string;
  target_build_hash: string;
  created_at: string;
  phase_deadline_at: string | null;
  terminal_at: string | null;
};

/** One operation, nested, from `GET /api/ota/operations/{id}`. */
export type OtaOperationDetail = {
  operation_id: string;
  node_id: string;
  node_generation: string | null;
  command_id: string | null;
  request_key: string | null;
  protocol: { protocol_v: 1 | null; op_seq: number | null; fingerprint: string | null };
  artifact: {
    sha256: string;
    size: number;
    version: string;
    build_hash: string;
    download_path: string;
  };
  target_policy: Record<string, unknown>;
  from_firmware: { version: string | null; build_hash: string | null };
  state: OtaOperationState;
  state_class: OtaStateClass;
  installation_outcome: OtaInstallationOutcome;
  explanation: string;
  outcome: { class: string | null; reason: string | null; source: string | null };
  unknown_reason: string | null;
  transport: Record<string, unknown>;
  timestamps: Record<string, string | null>;
  evidence: Record<string, unknown>;
  events: {
    seq: number;
    recorded_at: string;
    source: string;
    event: string;
    disposition: string;
    from_state: string | null;
    to_state: string | null;
  }[];
  events_truncated: boolean;
};

/** The optional projection is evaluated for a single selected SHA per read.
 * Listing alone does not check a stored file's bytes. */
export type OtaLibraryEntry = Omit<OtaFirmwareManifest, "uploaded_at" | "file_size"> & {
  current: boolean;
  uploaded_at: string | null;
  file_size: number | null;
  verdict: OtaV1Verdict | null;
};

export type OtaLibrary = {
  listable: boolean;
  entries: OtaLibraryEntry[];
  selected_sha256: string | null;
  ready_node_ids: string[];
  current_node_ids: string[];
  config_unconfirmed_node_ids: string[];
  blocked_reason: string | null;
};

export type OtaStatus = {
  library?: OtaLibrary;
  /** Null when no firmware is available (see current_firmware_state). */
  current_firmware: OtaFirmwareManifest | null;
  current_firmware_state: "available" | "absent" | "unavailable";
  current_firmware_integrity?: "not_established" | "not_applicable";
  /** The current artifact's binding check; null when none is available. */
  current_firmware_ota_v1: OtaV1Verdict | null;
  ota_support: OtaSupport;
  artifact_store?: { state: string; conflicts: unknown[] };
  nodes: OtaNodeStatus[];
};

export type OtaNodeStatus = {
  node_id: string;
  name: string | null;
  fw_version: string | null;
  fw_build_hash: string | null;
  is_current: boolean;
  connectivity_status: string;
  power_policy: string | null;
  battery_percent: number | null;
  /** The hub's assessment: whether an operation could be created now. */
  ota_eligible: boolean;
  ota_blocked_reason: string | null;
  ota_capability: {
    capable: boolean;
    reason_code: string | null;
    protocol_v: 1 | null;
    executor: string | null;
  };
  ota_eligibility: { eligible: boolean; reason_codes: string[] };
  /** The node's unresolved operation (an unknown outcome included). */
  pending_ota: OtaOperationSummary | null;
  /** The newest finished operation, independent of pending_ota. */
  latest_terminal_ota: OtaOperationSummary | null;
  held_commands: {
    command_id: string;
    cmd_type: string;
    created_at: string;
    hold_reason: string;
  }[];
  /** The node's own report, not a verification. */
  ota_session: {
    session_v: number;
    ota_v: number;
    executor: string;
    journal_state: string | null;
    journal_problem: string | null;
    running: Record<string, unknown> | null;
    last_seen_at: string | null;
  } | null;
  ota_authority: { fenced: boolean; fence: string | null };
  ota_recovery: { reanchor: { available: boolean; reason_code: string | null } };
};

export type OtaUploadResponse = {
  version: string;
  build_hash: string;
  sha256: string;
  file_size: number;
  previous_version: string | null;
  nodes_outdated: number;
  ota_v1: OtaV1Verdict & {
    identity: Record<string, unknown> | null;
  };
};

/**
 * One confirmed update request. Built once when the person confirms and sent
 * unchanged on every retry, so the hub can recognise the retry (`replayed`)
 * instead of creating a second operation. The artifact is the one shown in
 * the confirmation, never "whatever is current when the request arrives".
 */
export type OtaUpdateRequest = {
  node_ids: string[];
  artifact_sha256: string;
  request_key: string;
};

export type OtaUpdateResultStatus =
  | "created"
  | "replayed"
  | "already_current"
  | "rejected";

export type OtaUpdateResult = {
  node_id: string;
  status: OtaUpdateResultStatus;
  reason_code: string | null;
  reason: string | null;
  operation_id: string | null;
  operation: OtaOperationSummary | null;
};

export type OtaUpdateResponse = {
  artifact_sha256: string;
  ota_support: OtaSupport;
  results: OtaUpdateResult[];
};

export type OtaReanchorResponse = {
  node_id: string;
  reanchored: true;
  generation: string;
  generation_number: number;
  op_seq_last: number;
  config_version: number;
  config_command_id: string | null;
};

// ---------------------------------------------------------------------------
// Flash
// ---------------------------------------------------------------------------

export function getFlashContext() {
  return apiJsonRequest<FlashContext>("/flash");
}

export type FlashConfigRequest = {
  /** Firmware-facing board id ("bp_devkit38") — not profile_key. */
  board_profile_id: string;
  wifi_ssid: string;
  wifi_password: string;
  hub_address?: string;
};

export function downloadFirmwareBinary() {
  return apiBlobRequest("/flash/firmware");
}

/**
 * The canonical flash plan for a board. Executing it writes a complete,
 * bootable node — the client never decides an offset for itself.
 */
export function getFlashPlan(boardProfileId: string) {
  return apiJsonRequest<FlashPlan>(
    `/flash/plan?board_profile_id=${encodeURIComponent(boardProfileId)}`,
  );
}

/**
 * Fetch one artifact named by a plan step. `url` comes from the plan, so a
 * new firmware target or a changed layout needs no frontend change.
 */
export function downloadFlashArtifact(step: FlashPlanStep) {
  // Plan URLs are absolute API paths ("/api/flash/..."); apiBlobRequest
  // prefixes the API base itself, so strip it back off.
  return apiBlobRequest(step.url.replace(/^\/api/, ""));
}

/**
 * Fetch this node's factory provisioning image: a real ESP-IDF NVS partition
 * to be written at the hub-reported nvs_partition_offset. It contains live
 * credentials — never log it or persist it.
 */
export function downloadNvsImage(data: FlashConfigRequest) {
  return apiBlobRequest("/flash/nvs-image", {
    method: "POST",
    body: data,
  });
}

export function startHubDirectFlash(data: {
  port: string;
  board_profile_id: string;
  wifi_ssid: string;
  wifi_password: string;
} & ({ intent: "install" } | { intent: "reinstall"; node_id: string })) {
  // The hub answers a start with the same session document a poll returns, so
  // the UI has one shape to render from the first frame onwards.
  return apiJsonRequest<HubDirectFlashStatus>("/flash/hub-direct", {
    method: "POST",
    body: data,
  });
}

// ---------------------------------------------------------------------------
// OTA
// ---------------------------------------------------------------------------

export function getOtaStatus(signal?: AbortSignal) {
  return apiJsonRequest<OtaStatus>("/ota", { signal });
}

export function getFirmwareLibrary(selected: string | null, signal?: AbortSignal) {
  return apiJsonRequest<OtaStatus>("/ota", {
    params: { library: true, artifact_sha256: selected },
    signal,
  });
}

export function uploadFirmware(
  file: File,
  metadata: { version: string; build_hash: string; changelog?: string },
) {
  const formData = new FormData();
  formData.append("firmware", file);
  formData.append("version", metadata.version);
  formData.append("build_hash", metadata.build_hash);
  if (metadata.changelog) {
    formData.append("changelog", metadata.changelog);
  }
  return apiUploadRequest<OtaUploadResponse>("/ota/upload", formData);
}

/**
 * Ask the hub to create update operations. Send the same request object on a
 * retry: its key and artifact are what make the retry safe.
 */
export function triggerOtaUpdate(request: OtaUpdateRequest) {
  return apiJsonRequest<OtaUpdateResponse>("/ota/update", {
    method: "POST",
    body: {
      node_ids: request.node_ids,
      artifact_sha256: request.artifact_sha256,
      request_key: request.request_key,
    },
  });
}

/** Read-only identity of a request that produced at least one operation.
 * The Hub does not persist a refusal as an operation. */
export type OtaRequestBinding = OtaUpdateRequest & {
  operations: Array<{ node_id: string; operation_id: string }>;
};

export function getOtaRequest(requestKey: string, signal?: AbortSignal) {
  return apiJsonRequest<OtaRequestBinding>(
    `/ota/requests/${encodeURIComponent(requestKey)}`, { signal },
  );
}

export function getOtaOperation(operationId: string, signal?: AbortSignal) {
  return apiJsonRequest<OtaOperationDetail>(
    `/ota/operations/${encodeURIComponent(operationId)}`, { signal },
  );
}

/** Recovery for a fenced node; offered only when the status says available. */
export function reanchorOtaNode(nodeId: string) {
  return apiJsonRequest<OtaReanchorResponse>(
    `/ota/nodes/${encodeURIComponent(nodeId)}/reanchor`,
    { method: "POST" },
  );
}

/**
 * The phases a flash actually goes through, as the hub reports them.
 *
 * Only `writing` measures itself. Everything else either works or does not,
 * so the hub sends no percentage for it and the UI must not invent one.
 */
export type FlashStage =
  | "preparing"
  | "connecting"
  | "erasing"
  | "writing"
  | "verifying"
  | "restarting"
  | "completed"
  | "failed";

/** A classified failure: what happened, and what to do about it. */
export type FlashFailure = {
  code: string;
  message: string;
  next_action: string;
  /** The erase completed, so the node will not boot until a flash succeeds. */
  node_needs_reflash: boolean;
};

export type HubDirectFlashStatus = {
  session_id: string;
  port: string;
  status: "running" | "completed" | "failed";
  stage: FlashStage;
  /**
   * The furthest phase actually entered. `stage` becomes "completed" or
   * "failed" at the end, so this is what says how far a failed flash got.
   */
  reached_stage: FlashStage;
  /**
   * Null whenever the current stage measures nothing. Rendering 0 in its
   * place would be a fabricated number, which is the defect this replaced.
   */
  progress_percent: number | null;
  elapsed_seconds: number;
  board_profile_id: string;
  firmware_target: string;
  firmware_version: string | null;
  firmware_build_hash: string | null;
  /** "install" for a new board, "reinstall" when repairing a known node. */
  intent: "install" | "reinstall";
  /** Known up front only for a reinstall. */
  node_id: string | null;
  /** Derived from the MAC esptool read during the handshake. */
  detected_node_id: string | null;
  chip: string | null;
  started_at: string;
  finished_at: string | null;
  /** Bounded tail of esptool output, for the Technical details disclosure. */
  technical_log: string[];
  error: FlashFailure | null;
};

export function getHubDirectFlashStatus(sessionId: string) {
  return apiJsonRequest<HubDirectFlashStatus>(
    `/flash/hub-direct/${encodeURIComponent(sessionId)}`,
  );
}
