/** Presentation geometry only: printed board label → artwork coordinate. */

export type BoardAnchor = { x: number; y: number; side: "left" | "right" };
export type BoardArtworkDefinition = {
  title: string;
  variant: "devkit" | "firebeetle";
  anchors: Readonly<Record<string, BoardAnchor>>;
};

function sideAnchors(left: string[], right: string[]): Record<string, BoardAnchor> {
  const result: Record<string, BoardAnchor> = {};
  left.forEach((label, index) => { result[label] = { x: 20, y: 34 + index * 13.2, side: "left" }; });
  right.forEach((label, index) => { result[label] = { x: 180, y: 34 + index * 13.2, side: "right" }; });
  return result;
}

const DEVKIT30 = sideAnchors(
  ["3V3", "EN", "VP", "VN", "D34", "D35", "D32", "D33", "D25", "D26", "D27", "D14", "D12", "GND", "D13"],
  ["VIN", "GND", "D23", "D22", "TX0", "RX0", "D21", "GND", "D19", "D18", "D5", "TX2", "RX2", "D4", "D2"],
);

const DEVKIT38 = sideAnchors(
  ["3V3", "EN", "VP", "VN", "IO34", "IO35", "IO32", "IO33", "IO25", "IO26", "IO27", "IO14", "IO12", "GND", "IO13", "D2", "D3", "CMD", "5V"],
  ["GND", "IO23", "IO22", "TX0", "RX0", "IO21", "GND", "IO19", "IO18", "IO5", "IO17", "IO16", "IO4", "IO0", "IO2", "IO15", "D1", "D0", "CLK"],
);

const FIREBEETLE = sideAnchors(
  ["3V3", "EN", "A0", "A1", "A2", "A3", "A4", "D2", "D3", "D6", "D7", "D9", "D12", "GND"],
  ["VCC", "GND", "D5", "D13", "SDA", "SCL", "SCK", "MISO", "MOSI", "RXD", "TXD", "GND"],
);

export const BOARD_ARTWORKS: Readonly<Record<string, BoardArtworkDefinition>> = {
  "DOIT ESP32 DEVKIT V1 (30-pin)": { title: "DOIT ESP32 DEVKIT V1 · 30-pin", variant: "devkit", anchors: DEVKIT30 },
  "Espressif ESP32-DevKitC V4 (38-pin)": { title: "ESP32-DevKitC V4 · 38-pin", variant: "devkit", anchors: DEVKIT38 },
  "DFRobot FireBeetle 2 ESP32-E (DFR0654)": { title: "FireBeetle 2 ESP32-E", variant: "firebeetle", anchors: FIREBEETLE },
};

export function hasBoardArtwork(referenceLayout: string | null): boolean {
  return referenceLayout !== null && referenceLayout in BOARD_ARTWORKS;
}

export function boardAnchor(referenceLayout: string, label: string): BoardAnchor | null {
  return BOARD_ARTWORKS[referenceLayout]?.anchors[label] ?? null;
}
