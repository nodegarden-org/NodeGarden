/**
 * Hub truth for one apply attempt, refreshed until it resolves.
 *
 * The three facts that decide the phase come from three existing endpoints —
 * the command, the node's config state, and the node itself. None of them is
 * cached a second time here and none is patched locally: the lifecycle events
 * the hub already emits (`command_status_changed`, `config_sync_changed`,
 * `node_provisioned`) invalidate exactly these query keys, so a change reaches
 * the screen the same way every other change in the product does.
 *
 *     event -> query invalidation -> REST refetch -> presentation
 *
 * Polling sits underneath that as a floor, not as the mechanism. It runs only
 * while the command is one the hub is still working on, and stops the moment
 * the command is terminal — so a finished setup does not keep asking, and a
 * socket that dropped mid-wait still resolves.
 */

import { useEffect, useMemo, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useNodeCommandDetail, useNodeCommands, commandKeys } from "../../hooks/useCommands";
import { useNodeConfigState, configStateKeys } from "../../hooks/useAnalogScaling";
import { useNode, nodeKeys } from "../../hooks/useNodes";
import {
  applyPhase,
  applyPresentation,
  isRunning,
  type ApplyAttempt,
  type ApplyPhase,
} from "./applyModel";

/** Slow enough not to hammer the hub, quick enough to feel alive. */
const POLL_MS = 3_000;

/** How often the "this is taking a while" copy is allowed to re-evaluate. */
const TICK_MS = 1_000;

/** The statuses the hub is still working on. Mirrors `ACTIVE_STATUSES`. */
const ACTIVE_DELIVERY: ReadonlySet<string> = new Set(["pending", "sent"]);

type Options = {
  nodeId: string;
  attempt: ApplyAttempt | null;
  localFailure?: Extract<
    ApplyPhase,
    { kind: "failed" } | { kind: "plan_changed" }
  > | null;
  /** False on steps that are not watching an operation. */
  enabled?: boolean;
};

export function useOnboardingApply({
  nodeId,
  attempt,
  localFailure = null,
  enabled = true,
}: Options) {
  const qc = useQueryClient();
  const node = useNode(nodeId);
  const configState = useNodeConfigState(nodeId);

  const command = useNodeCommandDetail(
    nodeId,
    enabled ? attempt?.commandId ?? null : null,
    // Derived from the command itself rather than from a phase computed later,
    // so there is no render-time state to keep in step. A command the hub has
    // finished with is never polled again.
    (loaded) =>
      !loaded || ACTIVE_DELIVERY.has(loaded.delivery_status) ? POLL_MS : false,
  );

  // A 404 here is a fact, not a transport failure: commands are scoped to the
  // node's registration generation, so the hub can only answer "not for this
  // node any more".
  const attemptGone = isNotFound(command.error);

  const phase = useMemo(
    () =>
      applyPhase({
        attempt,
        command: command.data,
        configState: configState.data,
        provisioningState: node.data?.provisioning_state,
        localFailure,
        attemptGone,
      }),
    [
      attempt,
      command.data,
      configState.data,
      node.data?.provisioning_state,
      localFailure,
      attemptGone,
    ],
  );

  // The command answering is what makes the other two facts stale. Normally
  // the hub's own `config_sync_changed` and `node_provisioned` events do this;
  // doing it here as well is what makes the flow resolve when the socket is
  // down, without either path holding its own copy of the state.
  const deliveryStatus = command.data?.delivery_status;
  useEffect(() => {
    if (!enabled || !deliveryStatus || ACTIVE_DELIVERY.has(deliveryStatus)) return;
    qc.invalidateQueries({ queryKey: configStateKeys.detail(nodeId) });
    qc.invalidateQueries({ queryKey: nodeKeys.detail(nodeId) });
  }, [enabled, deliveryStatus, nodeId, qc]);

  const elapsedMs = useElapsed(command.data?.created_at ?? null, isRunning(phase));

  return {
    phase,
    command, configState, node,
    presentation: applyPresentation(phase, elapsedMs),
    elapsedMs,
    /** True once the hub has answered about this command at least once. */
    loaded: !attempt || command.isFetched,
  };
}

function isNotFound(error: unknown): boolean {
  return Boolean(
    error
      && typeof error === "object"
      && (error as { status?: unknown }).status === 404,
  );
}

/**
 * How long this attempt has been waiting, measured from the hub's own
 * `created_at` rather than from when this component mounted.
 *
 * That distinction is the reason it is written this way: a browser refreshed
 * thirty seconds into a pending config must not restart the clock and tell the
 * user it has only just begun. It is used solely to widen the copy after a
 * while — never to fake progress, and never to decide anything has failed.
 */
function useElapsed(createdAt: string | null, active: boolean): number {
  const [now, setNow] = useState(() => Date.now());

  useEffect(() => {
    if (!active) return;
    const handle = globalThis.setInterval(() => setNow(Date.now()), TICK_MS);
    return () => globalThis.clearInterval(handle);
  }, [active]);

  if (!createdAt) return 0;
  const started = Date.parse(createdAt);
  if (Number.isNaN(started)) return 0;
  return Math.max(0, now - started);
}

/**
 * The config command this node already has in flight, if any.
 *
 * Two situations need it and neither is an edge case. A browser refreshed
 * between the push and the URL update has a running operation and no id for
 * it. And a user who walks back to Review and presses Apply again is answered
 * by the hub with 409 rather than a second command — the right screen to show
 * them is the one for the command that is already running.
 *
 * Only ACTIVE commands are recovered, and the endpoint scopes them to the
 * node's current generation. An older completed one is not this attempt, and
 * adopting it is exactly how a finished setup would vouch for a new one.
 */
export function useActiveConfigCommand(nodeId: string, enabled = true) {
  const query = useNodeCommands(
    nodeId,
    { cmdType: "config", active: true, limit: 1 },
    enabled,
  );
  const command = query.data?.items?.[0] ?? null;
  return {
    ...query,
    command,
    attempt:
      command && command.config_version !== null
        ? { commandId: command.command_id, configVersion: command.config_version }
        : null,
  };
}

export { commandKeys };
