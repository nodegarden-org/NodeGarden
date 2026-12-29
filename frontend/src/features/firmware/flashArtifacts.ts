import type { FlashPlan, FlashPlanStep } from "../../api/firmware";

/**
 * Everything Web Serial writes, fetched and verified against the hub's plan
 * BEFORE the chip is touched (issue #48, R4 F1).
 *
 * A static release artifact is cacheable, and a browser that cached one from
 * an earlier hub may hand back those old bytes (the historical otadata seed
 * was an UNDEFINED select entry that leaves a node unable to take an OTA
 * baseline). The plan names each static step's exact length and SHA-256 and
 * a URL bound to that digest; the bytes in hand must match both, whatever
 * cache or proxy they came through. The per-device provisioning image has no
 * digest in the plan (it is generated on request and never cached): its
 * length must be the plan's NVS partition size.
 *
 * Any missing, truncated, oversized, mismatched or unverifiable artifact,
 * and any plan that is not a complete node (requireCompletePlan), throws
 * FlashArtifactError, and nothing has been erased at that point.
 */
export class FlashArtifactError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "FlashArtifactError";
  }
}

export type FlashImage = { data: Uint8Array; address: number };

export type FlashFetchers = {
  /** Bytes of one static plan step, fetched by its plan URL. */
  fetchStatic: (step: FlashPlanStep) => Promise<Uint8Array>;
  /** The per-device provisioning image for the plan's generated step. */
  fetchGenerated: (step: FlashPlanStep) => Promise<Uint8Array>;
};

const SHA256_HEX = /^[0-9a-f]{64}$/;

/**
 * The roles every factory flash writes, each exactly once, and where each
 * one's bytes come from (issue #48, R4c F1). The hub stays the authority for
 * offsets, sizes and artifact identities; this only refuses a plan that is
 * not a complete node (a step missing, repeated, unknown, or of the wrong
 * origin) before anything is erased.
 */
const REQUIRED_ROLES = new Map<string, FlashPlanStep["origin"]>([
  ["bootloader", "static"],
  ["partition_table", "static"],
  ["nvs", "generated"],
  ["ota_data_initial", "static"],
  ["application", "static"],
]);

function requireCompletePlan(plan: FlashPlan): void {
  const seen = new Map<string, number>();
  for (const step of plan.steps) {
    const origin = REQUIRED_ROLES.get(step.role);
    if (origin === undefined) {
      throw new FlashArtifactError(`The flash plan has a '${step.role}' step this flasher does not write. Nothing was erased.`);
    }
    if (step.origin !== origin) {
      throw new FlashArtifactError(`The flash plan's '${step.role}' step is not ${origin}. Nothing was erased.`);
    }
    if (!Number.isInteger(step.offset) || step.offset < 0) {
      throw new FlashArtifactError(`The flash plan gives no address for '${step.role}'. Nothing was erased.`);
    }
    seen.set(step.role, (seen.get(step.role) ?? 0) + 1);
  }
  for (const role of REQUIRED_ROLES.keys()) {
    const count = seen.get(role) ?? 0;
    if (count !== 1) {
      throw new FlashArtifactError(
        count === 0
          ? `The hub returned a flash plan without its '${role}' step. Nothing was erased.`
          : `The hub returned a flash plan with ${count} '${role}' steps. Nothing was erased.`,
      );
    }
  }
}

export async function sha256Hex(data: Uint8Array): Promise<string> {
  // Fetched bytes are always backed by a plain ArrayBuffer.
  const digest = await crypto.subtle.digest("SHA-256", data as Uint8Array<ArrayBuffer>);
  return Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, "0")).join("");
}

/** A static step the plan can vouch for: exact size, digest, digest-bound URL. */
function requireVerifiable(step: FlashPlanStep): string {
  if (!Number.isInteger(step.size) || step.size <= 0) {
    throw new FlashArtifactError(`The flash plan gives no size for '${step.role}'. Nothing was erased.`);
  }
  const digest = step.sha256 ?? "";
  if (!SHA256_HEX.test(digest)) {
    throw new FlashArtifactError(`The flash plan gives no checksum for '${step.role}'. Nothing was erased.`);
  }
  const bound = new URL(step.url, "http://plan.invalid").searchParams.get("sha256");
  if (bound !== digest) {
    throw new FlashArtifactError(
      `The flash plan's address for '${step.role}' is not bound to its checksum. Nothing was erased.`,
    );
  }
  return digest;
}

/** The bytes of one step, held against the plan. Throws on any mismatch. */
export async function verifyFlashArtifact(step: FlashPlanStep, data: Uint8Array): Promise<void> {
  if (data.length !== step.size) {
    throw new FlashArtifactError(
      `'${step.role}' is ${data.length} bytes; the flash plan says ${step.size}. Nothing was erased.`,
    );
  }
  if (step.origin !== "static") return;
  const expected = requireVerifiable(step);
  const actual = await sha256Hex(data);
  if (actual !== expected) {
    throw new FlashArtifactError(
      `'${step.role}' does not match the flash plan (checksum ${actual.slice(0, 12)}…, ` +
        `expected ${expected.slice(0, 12)}…). It may be a stale cached copy. Nothing was erased.`,
    );
  }
}

/**
 * Fetch and verify the plan's complete artifact set, in plan order. Returns
 * the images to write only when every step verified.
 */
export async function prepareFlashImages(plan: FlashPlan, fetchers: FlashFetchers): Promise<FlashImage[]> {
  requireCompletePlan(plan);
  const generated = plan.steps.filter((step) => step.origin === "generated");
  const images: FlashImage[] = [];
  for (const step of plan.steps) {
    if (step.origin !== "static") continue;
    requireVerifiable(step);
    let data: Uint8Array;
    try {
      data = await fetchers.fetchStatic(step);
    } catch (err) {
      const why = err instanceof Error ? err.message : String(err);
      throw new FlashArtifactError(`Could not fetch '${step.role}' (${why}). Nothing was erased.`);
    }
    await verifyFlashArtifact(step, data);
    images.push({ data, address: step.offset });
  }
  const nvsStep = generated[0];
  const nvs = await fetchers.fetchGenerated(nvsStep);
  await verifyFlashArtifact(nvsStep, nvs);
  images.push({ data: nvs, address: nvsStep.offset });
  return images;
}
