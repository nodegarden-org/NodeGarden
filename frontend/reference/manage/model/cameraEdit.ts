import { LIVE_SIZES, SNAPSHOT_SIZES } from "../../first/model/camera";
import { SNAPSHOT_INTERVAL_PRESETS } from "../../first/session";
import type { CameraBlock } from "./configuration";

export function sameSettings(a: CameraBlock, b: CameraBlock) {
  return a.snapshot_interval === b.snapshot_interval && a.snapshot_resolution === b.snapshot_resolution &&
    a.stream_resolution === b.stream_resolution;
}

export function validCameraChange(base: CameraBlock, next: CameraBlock) {
  return next.storage_mode === "hub" &&
    !sameSettings(base, next) &&
    Number.isSafeInteger(next.snapshot_interval) && next.snapshot_interval > 0 &&
    (next.snapshot_interval === base.snapshot_interval || SNAPSHOT_INTERVAL_PRESETS.some(v => v === next.snapshot_interval)) &&
    (next.snapshot_resolution === base.snapshot_resolution || SNAPSHOT_SIZES.some(v => v.value === next.snapshot_resolution)) &&
    (next.stream_resolution === base.stream_resolution || LIVE_SIZES.some(v => v.value === next.stream_resolution));
}