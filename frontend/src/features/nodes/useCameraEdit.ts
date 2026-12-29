import { useState } from "react";
import type { ConfigRevision, NodeSnapshot } from "../../api/nodeDetail";
import type { CameraBlock } from "./configurationModel";

export const CAMERA_CONFLICT = "Configuration changed. Cancel and reopen to review the latest settings.";

export function cameraBase(node?: NodeSnapshot, revision?: ConfigRevision | null) {
  const config = node?.config;
  if (!node?.registration_id || !revision?.body.camera || !config ||
      config.applied_revision_status !== "known" || config.applied_version !== revision.config_version) return null;
  return {
    registration_id: node.registration_id, applied_version: revision.config_version,
    desired_version: config.desired_version, section: "camera" as const,
  };
}

type Draft = {
  entry: string;
  guard: NonNullable<ReturnType<typeof cameraBase>>;
  base: string;
  initial: CameraBlock;
  draft: CameraBlock;
  paused: boolean;
};

// Reopening after a conflict is an explicit review of the latest settings.
// Only carry over the fields the user edited, never an old untouched interval.
export function resumeCamera(current: CameraBlock, previous?: Pick<Draft, "initial" | "draft">): CameraBlock {
  const next = { ...current, storage_mode: "hub" };
  if (previous) {
    const { initial, draft } = previous;
    if (draft.snapshot_interval !== initial.snapshot_interval) next.snapshot_interval = draft.snapshot_interval;
    if (draft.snapshot_resolution !== initial.snapshot_resolution) next.snapshot_resolution = draft.snapshot_resolution;
    if (draft.stream_resolution !== initial.stream_resolution) next.stream_resolution = draft.stream_resolution;
  }
  return next;
}

// The detail page survives the temporary loading state between two Applied
// revisions. Neither a new registration nor a different route inherits a draft.
export function useCameraEdit(entry: string, node?: NodeSnapshot, revision?: ConfigRevision | null) {
  const [saved, setSaved] = useState<Draft | null>(null);
  const guard = cameraBase(node, revision);
  const local = saved && saved.entry === entry && saved.guard.registration_id === node?.registration_id ? saved : null;
  const edit = local?.paused ? null : local;
  const stale = !!edit && (!guard || edit.guard.applied_version !== guard.applied_version ||
    edit.guard.desired_version !== guard.desired_version);

  function open() {
    const initial = revision?.body.camera;
    if (!guard || !initial) return;
    const base = [guard.registration_id, guard.applied_version, guard.desired_version].join("/");
    setSaved({ entry, guard, base, initial, draft: resumeCamera(initial, local?.paused ? local : undefined), paused: false });
  }
  function change(patch: Partial<CameraBlock>) {
    if (edit) setSaved({ ...edit, draft: { ...edit.draft, ...patch } });
  }
  function close(keep = false) {
    // A delayed response from a closed editor cannot clear a later draft.
    setSaved(value => value && value.guard === edit?.guard ? (keep ? { ...value, paused: true } : null) : value);
  }
  return { edit, stale, open, change, close };
}

export type CameraEditor = ReturnType<typeof useCameraEdit>;
