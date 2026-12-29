/*
  Schematic placeholder art, ported from the accepted A4.3 specimen.

  DOCUMENTED TOKEN EXCEPTION: illustration colours are artwork, not UI
  roles, so this is the one v2 file allowed raw colour literals
  (scripts/test-ds-v2-tokens.mjs). The art is representative only: never
  a pinout, a wiring reference or a claim about a real garden (DS-A02,
  UX V01). Final original or licensed 3D assets, provenance and file-size
  budgets replace it in a later packet (O11, Q-A4-12).
*/
import type { ArtKind } from "./types";

/**
 * Living Circuit state of a node illustration (DS-M01). "travel": a light
 * pulse travels the stylised trace from the board edge to the ESP32
 * module; "glow": the reduced-motion equivalent, a brief static
 * illumination of the same trace. It is decoration of a receipt event,
 * never a statement about a GPIO pin or a sensor wire.
 */
export type CircuitSignal = "idle" | "travel" | "glow";

const LEAF = ["#609259", "#83B77A", "#8EB77C", "#4B7A4B", "#6BA46B"];
const FRUIT = "#C44B43";
const SHELL = "#F4F5F0";
const SHELL_EDGE = "#B6C2B8";
const BASE = "#DDE3DD";
const BOARD = "#294A43";
const BOARD_GENERIC = "#526274";
const PIN = "#C5B481";
const CHIP = "#C0C9C4";
const CHIP_TEXT = "#182431";
const SOCKET = "#121820";
const TRACE = "#819A80";
const SIGNAL = "#9DDBCB";
const LENS = "#1C242E";
const LENS_RING = "#748294";
const SOIL = "#AD8967";
const SOIL_EDGE = "#715C48";
const SOIL_TOP = "#584939";

function Plant({ x, y, fruit = true }: { x: number; y: number; fruit?: boolean }) {
  return (
    <g transform={`translate(${x} ${y})`}>
      {[-60, -25, 25, 65, 125].map((angle, i) => (
        <ellipse key={angle} cy={-13} rx={9} ry={19} fill={LEAF[i]} transform={`rotate(${angle})`} />
      ))}
      {fruit && <path d="M-5 0Q-16 -2 -12 10Q-6 22 1 10Q5 1 -5 0" fill={FRUIT} />}
    </g>
  );
}

function Tower({ tray }: { tray: boolean }) {
  return (
    <>
      <rect x={87} y={25} width={46} height={137} rx={12} fill={SHELL} stroke={SHELL_EDGE} />
      <rect x={75} y={147} width={70} height={23} rx={9} fill={BASE} stroke={SHELL_EDGE} />
      {[0, 1, 2, 3].map((i) => <Plant key={i} x={i % 2 ? 124 : 96} y={43 + i * 31} />)}
      {tray && <path d="M137 142 191 132 202 144 148 156Z" fill={BASE} stroke={SHELL_EDGE} />}
    </>
  );
}

function Bed() {
  return (
    <>
      <path d="M33 105H187L171 158H49Z" fill={SOIL} stroke={SOIL_EDGE} />
      <path d="M37 106 54 88H170L183 106Z" fill={SOIL_TOP} />
      {[60, 90, 120, 150].map((x, i) => <Plant key={x} x={x} y={96 - (i % 2) * 9} />)}
    </>
  );
}

function Channel() {
  return (
    <>
      <path d="M40 150V112M180 150V96" stroke={SHELL_EDGE} strokeWidth={4} />
      <path d="M24 104 196 86 198 104 26 122Z" fill={SHELL} stroke={SHELL_EDGE} />
      {[52, 90, 128, 166].map((x, i) => <Plant key={x} x={x} y={100 - i * 4} fruit={false} />)}
    </>
  );
}

/** Stylised trace, board edge to module; not a pin or wire mapping. */
const CIRCUIT_TRACE = "M-34 3H-18V-4H-8V-12";

export function Circuit({ signal }: { signal: CircuitSignal }) {
  return (
    <g className="ngds-circuit" data-signal={signal} aria-hidden="true">
      <path className="ngds-circuit__glow" d={CIRCUIT_TRACE} stroke={SIGNAL} pathLength={100} />
      <path className="ngds-circuit__travel" d={CIRCUIT_TRACE} stroke={SIGNAL} pathLength={100} />
    </g>
  );
}

function CameraBoard() {
  return (
    <g transform="translate(110 100) rotate(-17)">
      <rect x={-36} y={-46} width={72} height={92} rx={6} fill={BOARD} />
      {Array.from({ length: 8 }, (_, i) => (
        <g key={i}>
          <rect x={-41} y={-38 + i * 10} width={8} height={4} rx={1} fill={PIN} />
          <rect x={33} y={-38 + i * 10} width={8} height={4} rx={1} fill={PIN} />
        </g>
      ))}
      <circle cx={0} cy={-14} r={19} fill={LENS_RING} />
      <circle cx={0} cy={-14} r={12} fill={LENS} />
      <circle cx={-4} cy={-18} r={3} fill={CHIP} />
      <rect x={-20} y={14} width={40} height={22} rx={3} fill={CHIP} />
      <text x={0} y={29} textAnchor="middle" fontSize={8} fill={CHIP_TEXT}>CAM</text>
    </g>
  );
}

/**
 * ESP32 board silhouette. `pins` per side (DevKit 30-pin: 15, 38-pin: 19)
 * only makes families tell apart at a glance; it is not a pinout.
 */
function Board({ generic, signal, pins = 15 }: { generic: boolean; signal?: CircuitSignal; pins?: number }) {
  const pitch = 124.5 / pins;
  return (
    <g transform="translate(110 100) rotate(-17)">
      <rect x={-34} y={-68} width={68} height={136} rx={6} fill={generic ? BOARD_GENERIC : BOARD} />
      {Array.from({ length: pins }, (_, i) => (
        <g key={i}>
          <rect x={-39} y={-60 + i * pitch} width={8} height={Math.min(4, pitch - 1.6)} rx={1} fill={PIN} />
          <rect x={31} y={-60 + i * pitch} width={8} height={Math.min(4, pitch - 1.6)} rx={1} fill={PIN} />
        </g>
      ))}
      <rect x={-23} y={-61} width={46} height={49} rx={3} fill={CHIP} />
      <text x={0} y={-35} textAnchor="middle" fontSize={10} fill={CHIP_TEXT}>{generic ? "MCU" : "ESP32"}</text>
      <rect x={-12} y={10} width={24} height={25} rx={2} fill={SOCKET} />
      <path d="M-28 3H-18V-4H-8V-12M28 24H19V5H8V-12" stroke={TRACE} strokeWidth={1.2} fill="none" />
      <rect x={-12} y={50} width={24} height={18} rx={2} fill={CHIP} />
      {signal && <Circuit signal={signal} />}
    </g>
  );
}

/** Compact rounded board with edge pads and a USB-C socket (FireBeetle family placeholder). */
function CompactBoard() {
  return (
    <g transform="translate(110 100) rotate(-17)">
      <rect x={-40} y={-56} width={80} height={112} rx={16} fill={BOARD} />
      {Array.from({ length: 12 }, (_, i) => (
        <g key={i}>
          <circle cx={-31} cy={-42 + i * 7.6} r={2.6} fill={PIN} />
          <circle cx={31} cy={-42 + i * 7.6} r={2.6} fill={PIN} />
        </g>
      ))}
      <rect x={-20} y={-46} width={40} height={42} rx={3} fill={CHIP} />
      <text x={0} y={-22} textAnchor="middle" fontSize={10} fill={CHIP_TEXT}>ESP32</text>
      <path d="M-14 6H-6V16M14 6H6V22" stroke={TRACE} strokeWidth={1.2} fill="none" />
      <rect x={-10} y={46} width={20} height={9} rx={4} fill={SOCKET} />
    </g>
  );
}

const ART_NAME: Record<ArtKind, string> = {
  garden_hydro: "hydroponic garden",
  garden_soil: "soil garden",
  tower: "tower system",
  nft: "NFT channel system",
  raised_bed: "raised bed",
  node: "ESP32 node",
  node_generic: "unknown board",
  node_devkit38: "38-pin ESP32 board",
  node_firebeetle: "compact ESP32 board",
  node_camera: "camera node",
  growth_seed: "seed in a pot",
  growth_roots: "germinating seed with first roots",
  growth_young: "young herb unfolding its first leaves",
  growth_established: "established herb",
  sensor_breakout: "small sensor breakout board",
  sensor_probe: "stainless temperature probe on a cable",
  sensor_blade: "long sensor blade",
  sensor_interface: "sensor interface board with a probe socket",
  sensor_switch: "float switch",
  sensor_generic: "sensor",
  part_resistor: "resistor",
  part_wires: "bundle of connecting wires",
  part_junction: "shared connection point joining several wires",
};

/* ---------- P3: Living Bootstrap growth (UX W09A.2) ----------
   One botanical identity (a basil-like herb in one pot) at four stages.
   The stage illustrates startup evidence; it is never a progress bar. */
const POT = "#B5704F";
const POT_RIM = "#9A5B3F";
const SEED = "#7A5A3A";
const ROOT = "#C9B48E";
const STEM = "#4B7A4B";

const GROWTH_STAGE: Partial<Record<ArtKind, 0 | 1 | 2 | 3>> = {
  growth_seed: 0,
  growth_roots: 1,
  growth_young: 2,
  growth_established: 3,
};

/** Pose of the growth art: a temporary setback droops, an interruption kinks. */
export type GrowthPose = "upright" | "droop" | "kink";

function Pot({ cutaway }: { cutaway: boolean }) {
  return (
    <>
      <path d="M72 112H148L138 170H82Z" fill={POT} />
      <rect x={66} y={104} width={88} height={14} rx={4} fill={POT_RIM} />
      {cutaway && <path d="M84 118H136L130 160H90Z" fill={SOIL_TOP} opacity={0.85} />}
      <path d="M70 106Q110 96 150 106" stroke={SOIL_EDGE} strokeWidth={3} fill="none" />
    </>
  );
}

function Leaf({ x, y, angle, size = 1, tone = 0 }: { x: number; y: number; angle: number; size?: number; tone?: number }) {
  return <ellipse cx={x} cy={y} rx={7 * size} ry={14 * size} fill={LEAF[tone % LEAF.length]} transform={`rotate(${angle} ${x} ${y})`} />;
}

const ESTABLISHED_LEAVES: ReadonlyArray<readonly [number, number, number]> = [
  [96, 88, -60], [124, 86, 60], [94, 64, -50], [126, 60, 50], [98, 42, -35], [122, 40, 35],
];

function Growth({ stage, pose }: { stage: 0 | 1 | 2 | 3; pose: GrowthPose }) {
  const lean = pose === "droop" ? 16 : 0;
  const stemPath = pose === "kink"
    ? (stage >= 3 ? "M110 104V78L124 66V34" : "M110 104V84L120 74V60")
    : stage >= 3 ? "M110 104V32" : "M110 104V62";
  return (
    <g className="ngds-growth" data-stage={stage} data-pose={pose}>
      <Pot cutaway={stage <= 1} />
      {stage === 0 && <ellipse cx={110} cy={128} rx={7} ry={5} fill={SEED} />}
      {stage === 1 && (
        <>
          <ellipse cx={110} cy={124} rx={6} ry={4} fill={SEED} />
          <path d="M110 128Q104 138 100 148M110 128Q114 140 120 150M110 128V144" stroke={ROOT} strokeWidth={2} fill="none" />
          <path d={pose === "kink" ? "M110 120V112L116 106" : "M110 120Q109 110 112 100"} stroke={STEM} strokeWidth={3} fill="none" />
          <g transform={`rotate(${lean} 110 120)`}><Leaf x={116} y={98} angle={60} size={0.5} /></g>
        </>
      )}
      {stage >= 2 && (
        <g transform={`rotate(${lean} 110 104)`}>
          <path d={stemPath} stroke={STEM} strokeWidth={stage >= 3 ? 5 : 4} fill="none" strokeLinejoin="round" />
          {stage === 2 && (
            <>
              <Leaf x={100} y={72} angle={pose === "droop" ? -110 : -55} size={0.9} tone={1} />
              <Leaf x={120} y={70} angle={pose === "droop" ? 110 : 55} size={0.9} tone={2} />
              <Leaf x={pose === "kink" ? 120 : 110} y={56} angle={0} size={0.6} tone={0} />
            </>
          )}
          {stage === 3 && (
            <>
              {ESTABLISHED_LEAVES.map(([x, y, a], i) => (
                <Leaf key={i} x={x} y={y} angle={pose === "droop" ? a * 2 : a} size={1.15 - i * 0.06} tone={i} />
              ))}
              <Leaf x={pose === "kink" ? 124 : 110} y={26} angle={0} size={0.8} tone={3} />
            </>
          )}
        </g>
      )}
    </g>
  );
}

/* ---------- P3: sensor forms (Select & Resolve, Guided Wiring) ----------
   Recognisable silhouettes per recipe visual family, never a pinout: the
   authoritative terminal labels are rendered as text beside the art. */
const PCB_BLUE = "#2E4F8C";
const PCB_DARK = "#1E2C3E";
const STEEL = "#B7BEC6";
const STEEL_EDGE = "#7C8791";
const CABLE = "#2A2F35";
const FLOAT_BODY = "#E7E2D6";

function Breakout() {
  return (
    <g transform="translate(110 98)">
      <rect x={-34} y={-30} width={68} height={60} rx={4} fill={PCB_BLUE} />
      <rect x={6} y={-20} width={16} height={16} rx={2} fill={STEEL} stroke={STEEL_EDGE} />
      {[0, 1, 2, 3].map((i) => <rect key={i} x={-26 + i * 15} y={22} width={8} height={12} rx={1} fill={PIN} />)}
    </g>
  );
}

function Probe() {
  return (
    <g>
      <rect x={70} y={60} width={22} height={70} rx={10} fill={STEEL} stroke={STEEL_EDGE} />
      <path d="M81 60C81 40 120 40 140 50S170 70 178 84" stroke={CABLE} strokeWidth={6} fill="none" />
    </g>
  );
}

function Blade() {
  return (
    <g transform="translate(110 100) rotate(-12)">
      <path d="M-16 -62H16V40L0 66L-16 40Z" fill={PCB_DARK} />
      <rect x={-12} y={-58} width={24} height={20} rx={2} fill={CHIP} />
      {[0, 1, 2].map((i) => <rect key={i} x={-10 + i * 8} y={-70} width={4} height={10} fill={PIN} />)}
    </g>
  );
}

function InterfaceBoard() {
  return (
    <g transform="translate(104 104)">
      <rect x={-36} y={-26} width={72} height={52} rx={4} fill={PCB_BLUE} />
      <circle cx={-14} cy={0} r={13} fill={STEEL} stroke={STEEL_EDGE} />
      <circle cx={-14} cy={0} r={6} fill={PCB_DARK} />
      {[0, 1, 2].map((i) => <rect key={i} x={14 + i * 7} y={18} width={5} height={10} rx={1} fill={PIN} />)}
      <path d="M-14 13V40Q-14 60 6 64" stroke={CABLE} strokeWidth={5} fill="none" />
    </g>
  );
}

function FloatSwitch() {
  return (
    <g>
      <rect x={104} y={44} width={12} height={90} rx={4} fill={STEEL} stroke={STEEL_EDGE} />
      <rect x={92} y={96} width={36} height={22} rx={8} fill={FLOAT_BODY} stroke={STEEL_EDGE} />
      <path d="M110 44V30Q110 20 130 20H170" stroke={CABLE} strokeWidth={5} fill="none" />
    </g>
  );
}

function GenericSensor() {
  return (
    <g transform="translate(110 98)">
      <rect x={-30} y={-30} width={60} height={60} rx={8} fill={BOARD_GENERIC} />
      <text x={0} y={6} textAnchor="middle" fontSize={16} fill={CHIP}>?</text>
    </g>
  );
}

/* ---------- P3-OE4 wiring materials (placeholders) ---------- */
const RES_BODY = "#D9B98C";
const RES_EDGE = "#A88A62";
const BAND = ["#C99A2E", "#7D5BA6", "#C0392B", "#A88A62"];
const LEAD = "#9AA4AE";
const WIRE = ["#8E9BAA", "#7FBF7A", "#D9A23A"];
const JUNCTION = "#3A4656";
const HOLE = "#C9D1DA";

function Resistor() {
  return (
    <g>
      <line x1={36} y1={98} x2={184} y2={98} stroke={LEAD} strokeWidth={4} strokeLinecap="round" />
      <rect x={78} y={80} width={64} height={36} rx={18} fill={RES_BODY} stroke={RES_EDGE} />
      {BAND.map((c, i) => <rect key={i} x={90 + i * 12} y={81} width={6} height={34} fill={c} />)}
    </g>
  );
}

function Wires() {
  return (
    <g fill="none" strokeWidth={6} strokeLinecap="round">
      {WIRE.map((c, i) => <path key={i} d={`M44 ${70 + i * 14}C110 ${40 + i * 10} 186 ${70 + i * 12} 150 ${112 + i * 8}S72 ${132 + i * 6} 120 ${146 - i * 4}`} stroke={c} />)}
    </g>
  );
}

function Junction() {
  return (
    <g>
      <line x1={110} y1={40} x2={110} y2={78} stroke={TRACE} strokeWidth={4} />
      {[70, 110, 150].map((x) => <line key={x} x1={x} y1={118} x2={x} y2={150} stroke={TRACE} strokeWidth={4} />)}
      <rect x={50} y={76} width={120} height={44} rx={8} fill={JUNCTION} />
      {[0, 1, 2, 3, 4].map((i) => <circle key={i} cx={70 + i * 20} cy={98} r={6} fill={HOLE} />)}
    </g>
  );
}

/**
 * @param decorative Hide from assistive technology when the surrounding
 *   text already names the object (object cards).
 * @param signal Living Circuit overlay. A camera board has no circuit:
 *   camera media events need their own qualified motion (DS-M01).
 * @param pose Growth art only (Living Bootstrap): droop or kink.
 */
export function SchematicArt({
  art,
  decorative = false,
  signal,
  pose = "upright",
}: {
  art: ArtKind;
  decorative?: boolean;
  /** Living Circuit overlay; sensor node boards only (DS-M01). */
  signal?: CircuitSignal;
  pose?: GrowthPose;
}) {
  const label = `Schematic ${ART_NAME[art]} illustration, not a physical reference`;
  const stage = GROWTH_STAGE[art];
  return (
    <svg
      className="ngds-art"
      viewBox="0 0 220 195"
      role={decorative ? undefined : "img"}
      aria-label={decorative ? undefined : label}
      aria-hidden={decorative || undefined}
      focusable="false"
    >
      <ellipse className="ngds-art__shadow" cx={110} cy={177} rx={56} ry={5} />
      {art === "garden_hydro" && <Tower tray />}
      {art === "tower" && <Tower tray={false} />}
      {(art === "garden_soil" || art === "raised_bed") && <Bed />}
      {art === "nft" && <Channel />}
      {(art === "node" || art === "node_generic") && <Board generic={art === "node_generic"} signal={signal} />}
      {art === "node_devkit38" && <Board generic={false} pins={19} />}
      {art === "node_firebeetle" && <CompactBoard />}
      {art === "node_camera" && <CameraBoard />}
      {stage !== undefined && <Growth stage={stage} pose={pose} />}
      {art === "sensor_breakout" && <Breakout />}
      {art === "sensor_probe" && <Probe />}
      {art === "sensor_blade" && <Blade />}
      {art === "sensor_interface" && <InterfaceBoard />}
      {art === "sensor_switch" && <FloatSwitch />}
      {art === "sensor_generic" && <GenericSensor />}
      {art === "part_resistor" && <Resistor />}
      {art === "part_wires" && <Wires />}
      {art === "part_junction" && <Junction />}
    </svg>
  );
}
