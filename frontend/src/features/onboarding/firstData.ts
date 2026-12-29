import { getSnapshotImageUrl, getSnapshots } from "../../api/camera";
import { getNodeMeasurementInventory, type MeasurementInventoryResponse, type NodeSnapshot } from "../../api/nodeDetail";
import { getNode } from "../../api/nodes";

export type FirstData = {text:string; kind:"waiting"|"problem"|"unknown"} |
  {text:string; kind:"snapshot"|"reading"|"raw"; id:string; timestamp:string};
export type Reward = {kind:"snapshot"|"reading"; raw:boolean; nodeId:string; id:string};
const unknown = {kind:"unknown", text:"Check the latest status on the Node page."} as const;

export function readingState(node:NodeSnapshot, inventory:MeasurementInventoryResponse, channel?:string): FirstData {
  if (inventory.node_id !== node.node_id || inventory.registration_id !== node.registration_id ||
      inventory.applied_revision_status !== "known" || inventory.applied_version !== node.config?.applied_version ||
      inventory.coverage.status !== "known" || !inventory.coverage.applied_config_loaded ||
      !inventory.items.length) return unknown;
  const item = inventory.items.find(x => (!channel || x.measurement_id === channel) &&
    x.has_reported && x.latest && !x.error && x.state !== "failed");
  if (item?.latest) {
    const raw = !item.semantically_assessable || item.latest.uncalibrated || item.latest.unscaled;
    if (raw ? item.latest.raw == null : item.latest.value == null) return unknown;
    return {id:item.measurement_id,timestamp:item.latest.timestamp,kind:raw ? "raw" : "reading",
      text:raw ? "Your first raw signal is in. Check calibration or scaling on the Node page." : "Your first reading is in."};
  }
  if (inventory.items.some(x => x.state === "failed" || x.error))
    return {kind:"problem",text:"A sensor reported a problem. Check the Node page."};
  if (inventory.items.some(x => x.has_reported || x.latest || x.last_reported_at) || node.connectivity_status !== "online")
    return unknown;
  return {kind:"waiting",text:"Waiting for your first reading."};
}

export async function readFirstData(node:NodeSnapshot, channel?:string):Promise<FirstData> {
  if (node.provisioning_state !== "provisioned" || !node.config?.applied_version) return unknown;
  if (!node.camera_configured)
    return readingState(node, await getNodeMeasurementInventory(node.node_id), channel);
  const snapshots = await getSnapshots(node.node_id,{registrationId:node.registration_id,fetchStatus:"stored",limit:1});
  const photo = snapshots.items[0];
  if (!photo) {
    if (node.camera_state === "failed") return {kind:"problem",text:"Your camera couldn’t start. Check the Node page."};
    return node.camera_state === "ready" ? {kind:"waiting",text:"Waiting for your first snapshot."} : unknown;
  }
  if (photo.before_last_reinstall !== false || photo.fetch_status !== "stored" || !photo.stored_at ||
      !photo.file_size || !photo.captured_at || !photo.capture_id || !photo.snapshot_id) return unknown;
  const result = await fetch(getSnapshotImageUrl(node.node_id,photo.snapshot_id),{cache:"no-store"});
  if (!result.ok || result.headers.get("content-type") !== "image/jpeg") return unknown;
  const bytes = new Uint8Array(await result.arrayBuffer());
  if (bytes.length !== photo.file_size || bytes[0] !== 255 || bytes[1] !== 216 ||
      bytes.at(-2) !== 255 || bytes.at(-1) !== 217) return unknown;
  return {kind:"snapshot",id:photo.snapshot_id,timestamp:photo.captured_at,text:"Your first snapshot is in."};
}

export function matchesFirst(node:NodeSnapshot, event:Record<string,unknown>, next:FirstData) {
  if (event.node_id !== node.node_id || event.registration_id !== node.registration_id || !("id" in next)) return false;
  if (node.camera_configured) return next.kind === "snapshot" && event.snapshot_id === next.id &&
    event.captured_at === next.timestamp;
  const time = event.reading_time ?? event.time;
  return next.kind !== "snapshot" && event.measurement_id === next.id && typeof time === "string" &&
    Date.parse(time) === Date.parse(next.timestamp) && fraction(time) === fraction(next.timestamp);
}

// The Hub can preserve nanoseconds that Date.parse alone discards.
function fraction(iso:string) {
  return (iso.match(/\.(\d+)(?:Z|[+-]\d\d:\d\d)$/)?.[1] ?? "").padEnd(9,"0");
}

// The pending attribution belongs to this navigation only. A reload, a link
// or a browser history entry cannot reconstruct it or replay a notification.
let pending: NodeSnapshot | undefined;
const seen = new Set<string>();
export function armFirstData(node:NodeSnapshot, state?:FirstData) {
  pending = (!state || state.kind === "waiting") && !seen.has(node.registration_id) ? node : undefined;
}
export function firstFor(gardenId:string) {
  return pending?.garden_id === gardenId ? pending : undefined;
}
export function consumeFirst(node:NodeSnapshot) {
  if (pending === node) pending = undefined;
}
export async function reconcileFirst(node:NodeSnapshot,event:Record<string,unknown>):Promise<Reward|null> {
  if (seen.has(node.registration_id) || event.node_id !== node.node_id || event.registration_id !== node.registration_id)
    return null;
  const state = await readFirstData(node,typeof event.measurement_id === "string" ? event.measurement_id : undefined);
  if (!matchesFirst(node,event,state) || !("id" in state)) return null;
  const fresh = await getNode(node.node_id);
  if (fresh.registration_id !== node.registration_id || fresh.garden_id !== node.garden_id ||
      fresh.provisioning_state !== "provisioned" || fresh.config?.applied_version !== node.config?.applied_version ||
      seen.has(node.registration_id)) return null;
  seen.add(node.registration_id);
  return {kind:state.kind === "snapshot" ? "snapshot" : "reading", raw:state.kind === "raw",nodeId:node.node_id,id:state.id};
}
