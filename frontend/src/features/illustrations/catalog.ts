import type { NodeSnapshot } from "../../api/nodeDetail";

// Runtime subset of NodeGarden P6.4 catalog.json. Only local catalogue entries
// supply file names. An unknown stored ID is never rewritten on display.
export type Motif = { id: string; label: string; plants?: Motif[] };

export const gardens: Motif[] = [
  { id: "garden.home", label: "Home garden" },
  { id: "garden.balcony", label: "Balcony" },
  { id: "garden.terrace", label: "Terrace" },
  { id: "garden.greenhouse", label: "Greenhouse" },
  { id: "garden.vegetable-plot", label: "Vegetable garden" },
  { id: "garden.windowsill", label: "Windowsill" },
  { id: "garden.grow-tent", label: "Grow tent" },
  { id: "garden.grow-rack", label: "Grow rack" },
  { id: "garden.default", label: "Garden arch" },
];

export const systems: Motif[] = [
  {
    id: "system.ground-bed.neutral", label: "In-ground bed", plants: [
      { id: "system.ground-bed.mixed", label: "Mixed planting" },
      { id: "system.ground-bed.strawberry", label: "Strawberries" },
      { id: "system.ground-bed.lettuce", label: "Lettuce" },
      { id: "system.ground-bed.tomato", label: "Tomatoes" },
      { id: "system.ground-bed.carrot", label: "Carrots" },
    ],
  },
  {
    id: "system.raised-bed.neutral", label: "Raised bed", plants: [
      { id: "system.raised-bed.mixed", label: "Mixed planting" },
      { id: "system.raised-bed.herbs", label: "Herbs" },
      { id: "system.raised-bed.lettuce", label: "Lettuce" },
      { id: "system.raised-bed.strawberry", label: "Strawberries" },
      { id: "system.raised-bed.radish", label: "Radishes" },
    ],
  },
  {
    id: "system.pot.neutral", label: "Pot", plants: [
      { id: "system.pot.chili", label: "Chili" },
      { id: "system.pot.tomato", label: "Tomatoes" },
      { id: "system.pot.bell-pepper", label: "Bell pepper" },
      { id: "system.pot.strawberry", label: "Strawberries" },
      { id: "system.pot.herbs", label: "Herbs" },
    ],
  },
  {
    id: "system.planter-box.neutral", label: "Planter box", plants: [
      { id: "system.planter-box.herbs", label: "Herbs" },
      { id: "system.planter-box.strawberry", label: "Strawberries" },
      { id: "system.planter-box.lettuce", label: "Lettuce" },
      { id: "system.planter-box.chili", label: "Chili" },
      { id: "system.planter-box.radish", label: "Radishes" },
    ],
  },
  {
    id: "system.grow-tower.neutral", label: "Grow tower", plants: [
      { id: "system.grow-tower.strawberry", label: "Strawberries" },
      { id: "system.grow-tower.lettuce", label: "Lettuce" },
      { id: "system.grow-tower.herbs", label: "Herbs" },
      { id: "system.grow-tower.pak-choi", label: "Pak choi" },
    ],
  },
  {
    id: "system.nft-channel.neutral", label: "NFT channel", plants: [
      { id: "system.nft-channel.lettuce", label: "Lettuce" },
      { id: "system.nft-channel.basil", label: "Basil" },
      { id: "system.nft-channel.strawberry", label: "Strawberries" },
      { id: "system.nft-channel.pak-choi", label: "Pak choi" },
    ],
  },
  {
    id: "system.water-culture.neutral", label: "Water culture", plants: [
      { id: "system.water-culture.pak-choi", label: "Pak choi" },
      { id: "system.water-culture.lettuce", label: "Lettuce" },
      { id: "system.water-culture.basil", label: "Basil" },
      { id: "system.water-culture.strawberry", label: "Strawberries" },
    ],
  },
  {
    id: "system.dutch-buckets.neutral", label: "Dutch bucket", plants: [
      { id: "system.dutch-buckets.tomato", label: "Tomatoes" },
      { id: "system.dutch-buckets.bell-pepper", label: "Bell pepper" },
      { id: "system.dutch-buckets.cucumber", label: "Cucumber" },
      { id: "system.dutch-buckets.chili", label: "Chili" },
      { id: "system.dutch-buckets.eggplant", label: "Eggplant" },
    ],
  },
  { id: "system.default", label: "Leaves" },
];

const boards = new Map([
  ["bp_devkit30", { id: "board.esp32-devkit-30", label: "ESP32 DevKit · 30-pin" }],
  ["bp_devkit38", { id: "board.esp32-devkit-38", label: "ESP32 DevKit · 38-pin" }],
  ["bp_esp32cam", { id: "board.esp32-cam", label: "ESP32-CAM · AI-Thinker" }],
  ["bp_firebeetle", { id: "board.firebeetle-2-esp32-e", label: "FireBeetle 2 ESP32-E · DFRobot" }],
]);
const generic = { id: "board.default", label: "Generic board" };

export type BoardIdentity = Pick<NodeSnapshot, "board_profile_id" | "board_identity_source">;

export function boardMotif(node?: BoardIdentity): Motif {
  if (node?.board_identity_source !== "reported" && node?.board_identity_source !== "manual") return generic;
  return boardProfileMotif(node.board_profile_id);
}

// A catalogue entry illustrates a profile without asserting a node identity.
export function boardProfileMotif(profileId: string | null): Motif {
  return boards.get(profileId ?? "") ?? generic;
}

export function motif(kind: "garden" | "system", id?: string | null): Motif {
  if (kind === "garden") return gardens.find((g) => g.id === id) ?? gardens[0];
  for (const form of systems) {
    if (form.id === id) return form;
    const plant = form.plants?.find((p) => p.id === id);
    if (plant) return { id: plant.id, label: `${form.label} · ${plant.label}` };
  }
  return systems[0];
}
