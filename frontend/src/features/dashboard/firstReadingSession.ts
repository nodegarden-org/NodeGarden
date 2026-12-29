import type {
  GardenHealthGarden,
  GardenHealthResponse,
} from "../../api/gardenHealth";
import {
  hasReportedExpectedMeasurement,
  isWaitingForFirstReading,
} from "./dashboardModels";

export type FirstReadingHandoff = {
  pendingFirstReadingGardenId: string;
  pendingFirstReadingNodeId: string;
};

export const FIRST_READING_REWARD_MS = 3_800;

type RewardTimerHandle = ReturnType<typeof globalThis.setTimeout>;

type RewardTimerScheduler = {
  now: () => number;
  set: (callback: () => void, delayMs: number) => RewardTimerHandle;
  clear: (handle: RewardTimerHandle) => void;
};

let pendingNavigationHandoff: FirstReadingHandoff | null = null;

export function registerFirstReadingHandoff(handoff: FirstReadingHandoff) {
  pendingNavigationHandoff = handoff;
}

export function confirmedFirstReadingHandoff(
  finishRequested: boolean,
  gardenWasDormantAtSelection: boolean,
  node: {
    node_id: string;
    garden_id: string | null;
    provisioning_state: string;
  } | null | undefined,
): FirstReadingHandoff | null {
  if (
    !finishRequested
    || !gardenWasDormantAtSelection
    || node?.provisioning_state !== "provisioned"
    || !node.node_id
    || !node.garden_id
  ) {
    return null;
  }
  return {
    pendingFirstReadingGardenId: node.garden_id,
    pendingFirstReadingNodeId: node.node_id,
  };
}

export function consumeFirstReadingHandoff(
  navigationState: unknown,
): FirstReadingHandoff | null {
  if (!pendingNavigationHandoff) return null;
  const handoff = pendingNavigationHandoff;
  pendingNavigationHandoff = null;
  if (!isHandoff(navigationState)) return null;
  if (
    navigationState.pendingFirstReadingGardenId
      !== handoff.pendingFirstReadingGardenId
    || navigationState.pendingFirstReadingNodeId
      !== handoff.pendingFirstReadingNodeId
  ) {
    return null;
  }
  return handoff;
}

export class FirstReadingSessionTracker {
  private readonly armedGardenIds = new Set<string>();
  private readonly rewardedGardenIds: Set<string>;

  constructor(rewardedGardenIds: Set<string> = new Set<string>()) {
    this.rewardedGardenIds = rewardedGardenIds;
  }

  observe(
    previous: GardenHealthResponse | null,
    current: GardenHealthResponse,
    handoff: FirstReadingHandoff | null = null,
  ): string[] {
    const newlyReportedGardenIds: string[] = [];
    if (handoff) {
      this.armedGardenIds.add(handoff.pendingFirstReadingGardenId);
    }

    for (const garden of previous?.gardens ?? []) {
      if (
        isWaitingForFirstReading(garden.completeness)
        && !this.rewardedGardenIds.has(garden.garden_id)
      ) {
        this.armedGardenIds.add(garden.garden_id);
      }
    }

    for (const garden of [...current.gardens].sort(compareGardenOrder)) {
      if (isWaitingForFirstReading(garden.completeness)) {
        this.arm(garden.garden_id);
        continue;
      }
      if (
        this.armedGardenIds.has(garden.garden_id)
        && !this.rewardedGardenIds.has(garden.garden_id)
        && hasReportedExpectedMeasurement(garden.completeness)
      ) {
        this.armedGardenIds.delete(garden.garden_id);
        this.rewardedGardenIds.add(garden.garden_id);
        newlyReportedGardenIds.push(garden.garden_id);
      }
    }
    return newlyReportedGardenIds;
  }

  private arm(gardenId: string) {
    this.armedGardenIds.add(gardenId);
  }
}

const sessionRewardedGardenIds = new Set<string>();

export function createOverviewFirstReadingTracker(): FirstReadingSessionTracker {
  return new FirstReadingSessionTracker(sessionRewardedGardenIds);
}

export function addFirstReadingRewardHolds(
  current: ReadonlyMap<string, number>,
  gardenIds: string[],
  now: number = Date.now(),
): ReadonlyMap<string, number> {
  const additions = gardenIds.filter((gardenId) => !current.has(gardenId));
  if (additions.length === 0) return current;
  const next = new Map(current);
  for (const gardenId of additions) {
    next.set(gardenId, now + FIRST_READING_REWARD_MS);
  }
  return next;
}

export function expireFirstReadingRewardHold(
  current: ReadonlyMap<string, number>,
  gardenId: string,
  expiresAt: number,
): ReadonlyMap<string, number> {
  if (current.get(gardenId) !== expiresAt) return current;
  const next = new Map(current);
  next.delete(gardenId);
  return next;
}

export function scheduleFirstReadingRewardExpirations(
  holds: ReadonlyMap<string, number>,
  onExpire: (gardenId: string, expiresAt: number) => void,
  scheduler: RewardTimerScheduler = {
    now: Date.now,
    set: (callback, delayMs) => globalThis.setTimeout(callback, delayMs),
    clear: (handle) => globalThis.clearTimeout(handle),
  },
): () => void {
  const handles = [...holds].map(([gardenId, expiresAt]) => scheduler.set(
    () => onExpire(gardenId, expiresAt),
    Math.max(0, expiresAt - scheduler.now()),
  ));
  return () => {
    for (const handle of handles) scheduler.clear(handle);
  };
}

function isHandoff(value: unknown): value is FirstReadingHandoff {
  if (!value || typeof value !== "object") return false;
  const candidate = value as Partial<FirstReadingHandoff>;
  return typeof candidate.pendingFirstReadingGardenId === "string"
    && typeof candidate.pendingFirstReadingNodeId === "string";
}

function compareGardenOrder(
  left: GardenHealthGarden,
  right: GardenHealthGarden,
): number {
  return left.display_order - right.display_order
    || timestamp(left.created_at) - timestamp(right.created_at)
    || left.garden_id.localeCompare(right.garden_id);
}

function timestamp(value: string): number {
  const parsed = Date.parse(value);
  return Number.isNaN(parsed) ? 0 : parsed;
}
