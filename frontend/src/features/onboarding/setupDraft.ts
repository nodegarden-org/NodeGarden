import type { BoardProfileDetail } from "../../api/boardProfiles";
import type { NodeSnapshot } from "../../api/nodeDetail";
import type { GardenListItem, NodeListItem } from "../../api/types";
import { boardGate } from "./boardEligibility";
import { resolveOnboardingContext, resolveOnboardingContextFromSearch } from "./onboardingContext";
import type { WizardData } from "./OnboardingWizard";

type Identity = Pick<NodeSnapshot, "node_id" | "registration_id" | "board_profile_id" | "board_identity_source">;

export function boardKey(node: Identity) {
  return JSON.stringify([node.node_id, node.registration_id, node.board_profile_id, node.board_identity_source]);
}

/** A board illustration, legacy has_camera and an empty selection grant nothing. */
export function setupCapability(node: NodeSnapshot, profile?: BoardProfileDetail) {
  if (!node.registration_id || !profile || profile.board_profile_id !== node.board_profile_id) return null;
  const gate = boardGate({identitySource: node.board_identity_source, profile, profileLoading: false});
  if (gate.state === "not_plannable" && node.camera_capable === true &&
      profile.board_profile_id === "bp_esp32cam" && profile.has_camera) return "camera";
  if (gate.state === "ok" && profile.standard_planning?.enabled === true && !profile.has_camera &&
      !node.camera_capable) return "measure";
  return null;
}

export function proposedName(node: NodeSnapshot, nodes: NodeListItem[]) {
  if (node.name && node.name !== `NodeGarden-${node.node_id}`) return node.name;
  const base = node.camera_capable ? "Camera Node" : "Sensor Node";
  const taken = new Set(nodes.map(item => item.name));
  let name = base;
  for (let i = 2; taken.has(name); i++) name = `${base} ${i}`;
  return name;
}

// One tab, one history entry, one registration. Never accept a stored object as
// wizard state. Board checks, intent, physical matches, plans and commands live
// elsewhere and are deliberately outside this allowlist.
const KEY = "ng.setup.answers.v1";
type Answers = Pick<WizardData, "name" | "gardenId" | "systemId">;
export function saveAnswers(node: Identity, entry: string, {name, gardenId, systemId}: Answers) {
  try {
    sessionStorage.setItem(KEY, JSON.stringify({identity: boardKey(node), entry, name, gardenId, systemId}));
  } catch { /* Storage is optional. An inaccessible store never blocks setup. */ }
}
export function clearAnswers() {
  try { sessionStorage.removeItem(KEY); } catch { /* Storage is optional. */ }
}
export function readAnswers(node: Identity, entry: string, reload: boolean): Answers | null {
  if (!reload || !node.registration_id) return null;
  try {
    const saved = JSON.parse(sessionStorage.getItem(KEY) ?? "null");
    const id = (value: unknown) => typeof value === "string" && value.length > 0 ? value : null;
    if (saved?.entry !== entry || saved.identity !== boardKey(node) ||
        typeof saved.name !== "string" || saved.name.length > 100) return null;
    return {name:saved.name, gardenId:id(saved.gardenId), systemId:id(saved.systemId)};
  } catch { return null; }
}

export function initialPlacement(node: NodeSnapshot, gardens: GardenListItem[], params: URLSearchParams, saved: Answers | null) {
  if (saved) return resolveOnboardingContext(saved.gardenId, saved.systemId, gardens);
  if (params.has("garden_id") || params.has("system_id")) return resolveOnboardingContextFromSearch(params, gardens);
  return resolveOnboardingContext(node.garden_id ?? gardens[0]?.garden_id ?? null, node.system_id, gardens);
}
