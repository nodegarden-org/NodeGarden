import type { CSSProperties } from "react";
import "./BandStrip.css";

export type BandStripZone = {
  from: number;
  to: number;
  tone: "warning" | "danger";
};

type BandStripProps = {
  min: number;
  max: number;
  value?: number | null;
  zones?: readonly BandStripZone[];
  label?: string;
};

type BandStyle = CSSProperties & Record<"--band-start" | "--band-size" | "--band-marker", string>;

export function BandStrip({
  min,
  max,
  value,
  zones = [],
  label = "Value within configured range",
}: BandStripProps) {
  const validDomain = Number.isFinite(min) && Number.isFinite(max) && max > min;
  const marker = validDomain && value !== null && value !== undefined && Number.isFinite(value)
    ? position(value, min, max)
    : null;

  return (
    <div
      className={`ng-band-strip ${validDomain ? "" : "ng-band-strip--empty"}`}
      role="meter"
      aria-label={label}
      aria-valuemin={validDomain ? min : undefined}
      aria-valuemax={validDomain ? max : undefined}
      aria-valuenow={marker === null ? undefined : value ?? undefined}
    >
      {validDomain && zones.map((zone, index) => {
        const start = position(Math.min(zone.from, zone.to), min, max);
        const end = position(Math.max(zone.from, zone.to), min, max);
        const style = {
          "--band-start": `${start}%`,
          "--band-size": `${Math.max(0, end - start)}%`,
          "--band-marker": "0%",
        } as BandStyle;
        return (
          <span
            key={`${zone.tone}-${zone.from}-${zone.to}-${index}`}
            className={`ng-band-strip__zone ng-band-strip__zone--${zone.tone}`}
            style={style}
          />
        );
      })}
      {marker !== null && (
        <span
          className="ng-band-strip__marker"
          style={{
            "--band-start": "0%",
            "--band-size": "0%",
            "--band-marker": `${marker}%`,
          } as BandStyle}
        />
      )}
    </div>
  );
}

function position(value: number, min: number, max: number): number {
  return Math.min(100, Math.max(0, ((value - min) / (max - min)) * 100));
}
