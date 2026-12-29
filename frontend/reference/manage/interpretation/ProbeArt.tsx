/** Instructional schematic, with no dimensions or immersion markings. */
export function ProbeArt({ point }: { point?: number }) {
  const prepare = point === undefined;
  return <svg className="ref-ip__art" viewBox="0 0 288 150" role="img"
    aria-label={prepare ? "Schematic probe and two reference solutions" : "Schematic probe in a reference solution"}>
    <ellipse className="ngds-art__shadow" cx="144" cy="136" rx={prepare ? 110 : 74} ry="8" />
    <circle cx="144" cy="77" r="68" fill="var(--info)" opacity=".07" />
    <g strokeLinecap="round" strokeLinejoin="round" strokeWidth="2">
      <g transform={prepare ? "translate(91 23) rotate(16)" : "translate(154 19) rotate(10)"}>
        <path d="M0 12V4Q0 -12 -18 -8T-50 14T-85 24" fill="none" stroke="var(--text-secondary)" strokeWidth="4" />
        <rect x="-6" y="35" width="12" height="61" rx="6" fill="var(--bg-surface)" stroke="var(--text-secondary)" />
        <rect x="-10" y="8" width="20" height="47" rx="6" fill="var(--info)" />
        <path d="M-6 16H6M-6 21H6M-6 26H6M-3 64V83" stroke="var(--bg-surface)" opacity=".72"/>
        <path d="M-4 91Q0 96 4 91" fill="none" stroke="var(--info)" strokeWidth="4"/>
      </g>
      {(prepare ? [137, 216] : [144]).map((x, i) =>
        <g key={x} transform={'translate(' + x + ' 0)'}>
          <Solution green={!!(i || point)} />
        </g>)}
    </g>
  </svg>;
}

function Solution({ green }: { green: boolean }) {
  const color = green ? "var(--assessment-ok)" : "var(--info)";
  return <g stroke={color}>
    <path d="M-32 65L-27 128Q-26 135 -20 135H20Q26 135 27 128L32 65" fill="var(--bg-surface)" fillOpacity=".18" />
    <path d="M-35 65H35" />
    <path d="M-29 87Q-19 83 0 87T29 87L25 128Q24 133 20 133H-20Q-25 133 -25 128Z"
      fill={color} fillOpacity=".22" strokeWidth="1.5"/>
    <path d="M-20 96H-14M-19 105H-10M-18 114H-12" />
    <circle cx="12" cy="110" r="2" fill="none" /><circle cx="18" cy="102" r="1" />
  </g>;
}

export function SolutionArt({ index }: { index: number }) {
  return <svg viewBox="-41 58 82 84" strokeWidth="4" strokeLinejoin="round" aria-hidden="true">
    <Solution green={index > 0} />
  </svg>;
}

export function ReviewArt() {
  return <svg className="ref-ip__art" viewBox="0 0 288 150" aria-hidden="true">
    <ellipse className="ngds-art__shadow" cx="144" cy="136" rx="92" ry="8" />
    <circle cx="144" cy="77" r="68" fill="var(--info)" opacity=".07" />
    <g strokeLinecap="round" strokeLinejoin="round" strokeWidth="2">
      <g transform="translate(104 0)"><Solution green={false} /></g>
      <g transform="translate(184 0)"><Solution green /></g>
      <g stroke="var(--assessment-ok)">
        <circle cx="144" cy="60" r="22" fill="var(--bg-surface)" />
        <path d="M134 60l7 7 13-15" fill="none" strokeWidth="3" />
      </g>
    </g>
  </svg>;
}

/** Schematic anchors. No assumed probe dimensions or measured quantity. */
export function RangeArt({ soil, index, small = false }: { soil: boolean; index?: number; small?: boolean }) {
  const positions = index == null ? [0,1] : [index];
  return <svg className={small ? undefined : "ref-ip__art"} viewBox={small ? "90 18 108 115" : "0 0 288 150"} aria-hidden="true">
    {!small && <circle cx="144" cy="76" r="68" opacity=".07" fill="var(--info)" />}
    {positions.map((i,j) => <g key={i} transform={"translate(" + (positions.length === 1 ? 144 : 89 + j * 110) + " 0)"}
      stroke={i ? "var(--info)" : "var(--text-secondary)"} strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" fill="none">
      {soil ? <>
        <path d="M-40 67L-31 124H31L40 67Z" fill="var(--bg-surface)" />
        <path d="M-40 69Q-12 59 0 68T40 69L31 124H-31Z" fill="currentColor" opacity=".14"/>
        <path d="M-42 67H42M-38 78H38M-23 91h3M15 104h3M-19 111h2M22 86h2" />
        <g transform="rotate(10) translate(13 -1)">
          <path d="M0 31Q-2 17 -30 26" />
          <path d="M-8 32H8V95L0 109L-8 95Z" fill="var(--bg-surface)" />
          <path d="M-8 52H8M-3 39h6M-3 45h6M0 62v30"/>
        </g>
        {!!i && <path d="M-26 44Q-42 63 -26 63Q-10 63 -26 44Z" fill="var(--info)" />}
      </> : <>
        <rect x="-42" y="32" width="84" height="88" rx="14" fill="var(--bg-surface)"/>
        <path d="M-27 54h54M-27 76h54M-27 98h54" />
        {[54,76,98].map((y,k) => <circle key={y} cy={y} cx={(i ? 1 : -1) * (k===1 ? -9 : 15)} r="6" fill="var(--bg-surface)" />)}
      </>}
    </g>)}
  </svg>;
}
