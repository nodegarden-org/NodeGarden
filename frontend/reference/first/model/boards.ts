/**
 * Board selection presentation (owner revision P3-OE3). Pure.
 *
 * Every tile is a profile the hub's board catalog actually lists
 * (../fixtures/discovery.ts `BOARD_PROFILES`); nothing here adds a board
 * or a capability. Four families are shown first when the catalog has
 * them; any other catalog profile goes under "More options", so the grid
 * keeps working as the catalog grows. Art is a schematic placeholder for
 * recognition only: it never identifies hardware.
 */
import type { ArtKind } from "../../../src/design-system";
import { BOARD_PROFILES, type BoardProfileId } from "../fixtures/discovery";

export type BoardTile = {
  id: BoardProfileId;
  /** Catalog name, used wherever the board is named in full. */
  name: string;
  /** Short model name for the tile. */
  model: string;
  /** The board as the Node Visual Anchor names it (P3-OE6 identity polish), e.g. "ESP32-CAM · AI-Thinker". */
  label: string;
  /** Concise distinguishing variant information. */
  variant: string;
  art: ArtKind;
  /** Catalog facts for Board Focus. */
  traits: string[];
  /** How a person can tell this board from the others, from catalog facts. */
  identify: string[];
  /** Compact visual cues for Board Focus (OE3 refinement), each from a catalog fact. */
  cues: BoardCue[];
};

/** One glanceable identification cue; `kind` picks its icon. */
export type BoardCue = { kind: "name" | "pins" | "camera"; text: string };

/** Preferred families, in display order; absent ones are simply not shown. */
export const PROMINENT: readonly string[] = ["bp_devkit30", "bp_devkit38", "bp_esp32cam", "bp_firebeetle"];

/** Short tile wording for known profiles; unknown future profiles fall back to the catalog name. */
const SHORT: Partial<Record<string, { model: string; variant: string; label: string; art: ArtKind }>> = {
  bp_devkit30: { model: "ESP32 DevKit", variant: "30-pin", label: "ESP32 DevKit · 30-pin", art: "node" },
  bp_devkit38: { model: "ESP32 DevKit", variant: "38-pin", label: "ESP32 DevKit · 38-pin", art: "node_devkit38" },
  bp_esp32cam: { model: "ESP32-CAM", variant: "AI-Thinker, camera", label: "ESP32-CAM · AI-Thinker", art: "node_camera" },
  bp_firebeetle: { model: "FireBeetle ESP32", variant: "DFRobot FireBeetle 2 ESP32-E", label: "FireBeetle 2 ESP32-E · DFRobot", art: "node_firebeetle" },
};

const PIN_COUNT = /(\d+)-pin/;

export function boardTile(id: BoardProfileId): BoardTile {
  const p = BOARD_PROFILES[id];
  const short = SHORT[id];
  const traits = [`Layout: ${p.layout}`];
  if (p.sensorPlanning) traits.push("Guided sensor wiring");
  if (p.camera) traits.push("Takes photos for your Garden");
  if ("planningNote" in p) traits.push("Sensors aren't planned on this board");
  const pins = PIN_COUNT.exec(p.name);
  const identify = [`Look for the model name printed on the board, on its packaging or in the shop listing: it should read “${p.name}”.`];
  if (pins) identify.push(`Count the pins along one long edge: a ${pins[1]}-pin board has ${Number(pins[1]) / 2} on each side.`);
  if ("planningNote" in p) identify.push(p.planningNote);
  identify.push(`NodeGarden plans this board's pins for the ${p.layout} layout.`);
  // Concise cues (final polish): the full name is already the heading, and where to find it is in the help.
  const cues: BoardCue[] = [{ kind: "name", text: "Check the model name" }];
  if (pins) cues.push({ kind: "pins", text: `${Number(pins[1]) / 2} pins on each side` });
  if (p.camera) cues.push({ kind: "camera", text: "A camera module on the board" });
  return {
    id,
    name: p.name,
    model: short?.model ?? p.name,
    label: short?.label ?? p.name,
    variant: short?.variant ?? p.layout,
    art: short?.art ?? (p.camera ? "node_camera" : "node_generic"),
    traits,
    identify,
    cues,
  };
}

/** The catalog's boards: preferred families first, every other profile under "More options". */
export function boardChoices(): { prominent: BoardTile[]; more: BoardTile[] } {
  const ids = Object.keys(BOARD_PROFILES) as BoardProfileId[];
  return {
    prominent: PROMINENT.filter((id): id is BoardProfileId => ids.includes(id as BoardProfileId)).map(boardTile),
    more: ids.filter((id) => !PROMINENT.includes(id)).map(boardTile),
  };
}

/** Board art for a discovered node: its board family where known. */
export function boardArt(id: string | null | undefined): ArtKind {
  if (!id || !(id in BOARD_PROFILES)) return "node_generic";
  return boardTile(id as BoardProfileId).art;
}
