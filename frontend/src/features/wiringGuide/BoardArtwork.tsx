/** Original NodeGarden board silhouettes. Geometry lives separately so this
 * component remains Fast Refresh compatible. */
import { BOARD_ARTWORKS } from "./boardGeometry";

type Props = {
  referenceLayout: string;
  displayName: string;
  connectedLabels: string[];
};

export function BoardArtwork({ referenceLayout, displayName, connectedLabels }: Props) {
  const artwork = BOARD_ARTWORKS[referenceLayout];
  if (!artwork) return null;
  const active = new Set(connectedLabels);
  const height = artwork.variant === "firebeetle" ? 225 : 245;
  const labelled = Object.entries(artwork.anchors).filter(([label]) => active.has(label));

  return (
    <svg
      className="wg-board-svg"
      viewBox={`0 0 200 ${height}`}
      role="img"
      aria-labelledby="wg-board-title wg-board-desc"
    >
      <title id="wg-board-title">{`${displayName} connection labels`}</title>
      <desc id="wg-board-desc">
        Original schematic board drawing. Highlighted labels are the exact printed labels used by this wiring plan.
      </desc>
      <rect className="wg-board-shadow" x="31" y="14" width="138" height={height - 25} rx="18" />
      <rect className="wg-board-pcb" x="27" y="10" width="138" height={height - 25} rx="18" />
      {artwork.variant === "devkit" ? (
        <>
          <rect className="wg-board-usb" x="76" y="4" width="40" height="25" rx="5" />
          <rect className="wg-board-module" x="58" y="48" width="76" height="84" rx="7" />
          <path className="wg-board-antenna" d="M68 57h56v9H78v9h46v9H78v9h46" />
          <circle className="wg-board-button" cx="55" cy={height - 43} r="8" />
          <circle className="wg-board-button" cx="137" cy={height - 43} r="8" />
        </>
      ) : (
        <>
          <rect className="wg-board-usb" x="76" y="3" width="40" height="24" rx="8" />
          <rect className="wg-board-module" x="55" y="48" width="82" height="76" rx="10" />
          <path className="wg-board-leaf" d="M92 145c24-25 43 3 16 21-18 12-31 5-31 5 0-11 4-20 15-26Z" />
          <path className="wg-board-leaf-line" d="M79 176c11-13 20-19 34-24" />
        </>
      )}
      <text className="wg-board-name" x="96" y={height - 16} textAnchor="middle">{artwork.title}</text>
      {Object.entries(artwork.anchors).map(([label, anchor]) => (
        <circle
          key={`${label}-${anchor.x}-${anchor.y}`}
          className={active.has(label) ? "wg-board-pin wg-board-pin--active" : "wg-board-pin"}
          cx={anchor.x}
          cy={anchor.y}
          r={active.has(label) ? 3.8 : 2.1}
        />
      ))}
      {labelled.map(([label, anchor]) => (
        <g key={label} className="wg-board-callout">
          <line
            x1={anchor.x}
            y1={anchor.y}
            x2={anchor.side === "left" ? 4 : 196}
            y2={anchor.y}
          />
          <text
            x={anchor.side === "left" ? 2 : 198}
            y={anchor.y - 3}
            textAnchor={anchor.side === "left" ? "start" : "end"}
          >
            {label}
          </text>
        </g>
      ))}
    </svg>
  );
}
