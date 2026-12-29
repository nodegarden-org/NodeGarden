import type { MediaStorageSummary } from "../../src/api/settings";
import { choiceSetting, numberSetting } from "../../src/features/settings/settingsInventory";
import { SettingsHub } from "./settingsHub";
import fixture from "./fixtures/media-hub.json";

export const snapshots = numberSetting("snapshot_retention_days");
export const videos = numberSetting("timelapse_retention_days");
export const fps = numberSetting("timelapse_fps");
export const resolution = choiceSetting("timelapse_resolution");

export function validSummary(data: MediaStorageSummary) {
  const { snapshot_count, snapshot_storage_bytes, timelapse_count, timelapse_storage_bytes, total_media_bytes } = data;
  return [snapshot_count, snapshot_storage_bytes, timelapse_count, timelapse_storage_bytes, total_media_bytes]
    .every(value => Number.isSafeInteger(value) && value >= 0)
    && total_media_bytes === snapshot_storage_bytes + timelapse_storage_bytes
    && (snapshot_count > 0 || snapshot_storage_bytes === 0)
    && (timelapse_count > 0 || timelapse_storage_bytes === 0);
}

export class MediaHub extends SettingsHub {
  readonly summary: MediaStorageSummary;

  constructor(mode = "typical", online = () => true) {
    const initial = { ...(mode === "custom" ? fixture.custom : fixture.defaults) };
    if (mode === "legacy") initial.timelapse_resolution = fixture.legacy.value;
    super(mode, online, initial);
    this.summary = mode === "empty" ? fixture.empty : fixture.typical;
  }
}
