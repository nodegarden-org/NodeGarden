import type { SensorVisualFamily, VisualTerminal } from "./model";

type Props = {
  family: SensorVisualFamily;
  title: string;
  terminals: VisualTerminal[];
};

/**
 * Recognisable, vendor-neutral sensor silhouettes. Terminal text is always
 * supplied by the WiringPlan; artwork family selection changes shape only.
 */
export function SensorArtwork({ family, title, terminals }: Props) {
  return (
    <svg className="wg-sensor-svg" viewBox="0 0 180 116" role="img" aria-label={`${title} illustration`}>
      {family === "environment" && <Environment />}
      {family === "water-probe" && <WaterProbe />}
      {family === "ph-interface" && <InterfaceBoard bnc />}
      {family === "ec-budget" && <BudgetEc />}
      {family === "ec-bnc" && <InterfaceBoard bnc />}
      {family === "light" && <LightBoard />}
      {family === "soil" && <SoilProbe />}
      {family === "float" && <FloatSwitch />}
      {family === "fallback" && <FallbackBlock />}
      <g aria-hidden="true">
        {terminals.slice(0, 7).map((terminal, index) => (
          <g key={terminal.terminal} className={terminal.targetKind === "not_connected" ? "wg-sensor-pad wg-sensor-pad--unused" : "wg-sensor-pad"}>
            <circle cx={164} cy={18 + index * 13} r="4" />
            <text x="156" y={21 + index * 13} textAnchor="end">{terminal.terminal}</text>
          </g>
        ))}
      </g>
    </svg>
  );
}

function Environment() {
  return (
    <g className="wg-sensor-board">
      <rect x="18" y="16" width="126" height="84" rx="12" />
      <rect className="wg-sensor-chip" x="48" y="34" width="50" height="42" rx="6" />
      <circle cx="32" cy="31" r="5" /><circle cx="130" cy="31" r="5" />
      <circle cx="32" cy="85" r="5" /><circle cx="130" cy="85" r="5" />
      <path className="wg-sensor-trace" d="M98 45h22m-22 11h28m-28 11h18" />
    </g>
  );
}

function WaterProbe() {
  return (
    <g>
      <path className="wg-probe-cable" d="M26 58h34c18 0 18-24 36-24h28" />
      <rect className="wg-probe-metal" x="18" y="47" width="42" height="22" rx="10" />
      <rect className="wg-sensor-chip" x="118" y="23" width="24" height="24" rx="4" />
      <path className="wg-wire-mark wg-wire-mark--one" d="M124 47v54" />
      <path className="wg-wire-mark wg-wire-mark--two" d="M132 47v54" />
      <path className="wg-wire-mark wg-wire-mark--three" d="M140 47v54" />
    </g>
  );
}

function InterfaceBoard({ bnc }: { bnc: boolean }) {
  return (
    <g className="wg-sensor-board">
      <rect x="32" y="22" width="108" height="73" rx="12" />
      {bnc && <><circle className="wg-bnc" cx="34" cy="58" r="20" /><circle className="wg-bnc-core" cx="34" cy="58" r="8" /></>}
      <rect className="wg-sensor-chip" x="68" y="39" width="42" height="36" rx="5" />
      <circle cx="126" cy="36" r="4" /><circle cx="126" cy="82" r="4" />
    </g>
  );
}

function BudgetEc() {
  return (
    <g>
      <rect className="wg-sensor-board" x="54" y="22" width="88" height="72" rx="12" />
      <rect className="wg-sensor-chip" x="82" y="40" width="35" height="34" rx="5" />
      <path className="wg-probe-cable" d="M54 58H30v28" />
      <path className="wg-probe-metal" d="M20 82h20v22H20z" />
    </g>
  );
}

function LightBoard() {
  return (
    <g className="wg-sensor-board">
      <rect x="30" y="20" width="112" height="76" rx="10" />
      <rect className="wg-light-window" x="61" y="37" width="50" height="37" rx="5" />
      <path className="wg-sensor-trace" d="M50 29v58m75-58v58" />
    </g>
  );
}

function SoilProbe() {
  return (
    <g className="wg-sensor-board">
      <path d="M54 8h74v45l-13 53H68L54 53Z" />
      <rect className="wg-sensor-chip" x="75" y="25" width="34" height="24" rx="4" />
      <path className="wg-soil-slot" d="M78 61v35m16-35v35m16-35v35" />
    </g>
  );
}

function FloatSwitch() {
  return (
    <g>
      <path className="wg-probe-cable" d="M40 14v28m16-28v28" />
      <rect className="wg-float-stem" x="42" y="36" width="12" height="67" rx="6" />
      <rect className="wg-float-body" x="25" y="55" width="46" height="28" rx="12" />
      <circle className="wg-float-stop" cx="48" cy="96" r="8" />
    </g>
  );
}

function FallbackBlock() {
  return <rect className="wg-sensor-board" x="24" y="18" width="120" height="80" rx="14" />;
}
