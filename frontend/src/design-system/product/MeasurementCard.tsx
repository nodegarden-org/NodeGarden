import type { ReactNode } from "react";
import {
  Activity,
  ArrowUpRight,
  Clock,
  Cpu,
  Droplet,
  Droplets,
  FlaskConical,
  Sprout,
  Thermometer,
  Zap,
} from "lucide-react";
import { AssessmentStatus } from "./Assessment";
import { HumidityInstrument, RangeInstrument, Sparkline } from "./Instruments";
import {
  assessmentStyle,
  encodingFor,
  hasSamples,
  isCurrent,
  lastKnownOf,
  type Treatment,
} from "./presentation";
import type { MeasurementKind, MeasurementPresentation } from "./types";
import "./product.css";

const KIND_ICON: Record<MeasurementKind, ReactNode> = {
  air_temperature: <Thermometer aria-hidden="true" />,
  water_temperature: <Thermometer aria-hidden="true" />,
  soil_temperature: <Thermometer aria-hidden="true" />,
  relative_humidity: <Droplet aria-hidden="true" />,
  ph: <FlaskConical aria-hidden="true" />,
  ec: <Zap aria-hidden="true" />,
  water_level_switch: <Droplets aria-hidden="true" />,
  soil_moisture: <Sprout aria-hidden="true" />,
  generic: <Activity aria-hidden="true" />,
};

export type CardPresentationDensity = "standard" | "compact" | "expanded";

/**
 * Living Instrument (DS-C01–C04, A4.3 rev 0.3). One model and renderer at
 * every density; each density keeps identity, value and unit, assessment
 * and reason, provenance and freshness. Nothing here is derived: a
 * missing value renders as an em dash with its supplied reason, a
 * retained value is labelled "Last known", and history is drawn only from
 * supplied samples.
 */
export function MeasurementCard({
  measurement,
  density,
  treatment,
  onExpand,
  controls,
  openHref,
  headingLevel = 3,
}: {
  measurement: MeasurementPresentation;
  density: CardPresentationDensity;
  treatment: Treatment;
  /** Present only when the board can show the Expanded presentation. */
  onExpand?: () => void;
  controls?: string;
  /**
   * Summary elsewhere (e.g. an Overview): the card links to this channel's
   * Focus on its Measurements board instead of expanding in place.
   */
  openHref?: string;
  headingLevel?: 2 | 3 | 4;
}) {
  const m = measurement;
  const current = isCurrent(m.reading);
  const lastKnown = lastKnownOf(m.reading);
  const expanded = density === "expanded";
  const encoding = !expanded && treatment === "context" ? encodingFor(m) : { type: "none" as const };
  const showHistory = !expanded && hasSamples(m.history?.points);
  const Heading = `h${headingLevel}` as const;
  const unitText = m.unit ? ` ${m.unit}` : "";
  const historyDescription = `${m.name}${current ? "" : ", historical"} ${m.history?.resolution === "15m" ? "interval means" : "samples"}, ${m.history?.label ?? ""}`
    + `${m.history?.points.some((p) => p.v === null || p.breakBefore) ? ", with gaps in the readings" : ""}.`;

  return (
    <article
      className="ngds-mc"
      data-density={density}
      data-treatment={treatment}
      data-state={m.assessment.state}
      data-reading={m.reading.status}
      data-textual={m.reading.status === "current" && m.reading.value === undefined ? "true" : undefined}
      data-linked={openHref ? "true" : undefined}
      style={assessmentStyle(m.assessment.state)}
    >
      {!expanded && (
        <div className="ngds-mc__title">
          <span className="ngds-mc__kind">{KIND_ICON[m.kind]}</span>
          <Heading className="ngds-mc__name">{m.name}</Heading>
          {openHref && !onExpand && (
            <a className="ngds-mc__expand ngds-mc__open" href={openHref} data-open-id={m.id}>
              <ArrowUpRight aria-hidden="true" />
              <span className="ngds-sr-only">Open {m.name} in Measurements</span>
            </a>
          )}
          {onExpand && (
            <button
              type="button"
              className="ngds-mc__expand"
              aria-label={`Expand ${m.name} · ${m.source}`}
              aria-expanded={controls ? false : undefined}
              aria-controls={controls}
              data-expand-id={m.id}
              onClick={onExpand}
            >
              <ArrowUpRight aria-hidden="true" />
            </button>
          )}
        </div>
      )}

      <div className="ngds-mc__reading">
        <p className="ngds-mc__metric">
          {current && m.reading.status === "current" ? (
            <>
              <span>{m.reading.display}</span>
              {m.unit && <small>{m.unit}</small>}
            </>
          ) : (
            <>
              <span aria-hidden="true">—</span>
              <span className="ngds-sr-only">No current value</span>
            </>
          )}
        </p>
        {lastKnown && <p className="ngds-mc__last-known">Last known: {lastKnown}{unitText}</p>}
        {encoding.type === "humidity" && <HumidityInstrument percent={encoding.percent} />}
        {encoding.type === "range" && m.limits && (
          <RangeInstrument
            value={encoding.value}
            low={encoding.low}
            high={encoding.high}
            unit={m.unit}
            display={m.limits.display}
          />
        )}
        {showHistory && m.history && (
          <div className="ngds-mc__history">
            <Sparkline points={m.history.points} start={m.history.start} end={m.history.end} description={historyDescription} />
            <span className="ngds-mc__history-label">
              {current ? m.history.label : `Historical · ${m.history.label}`}
            </span>
          </div>
        )}
      </div>

      <div className="ngds-mc__assessment">
        <AssessmentStatus assessment={m.assessment} />
        {m.assessment.state !== "ok" && <p className="ngds-mc__reason">{m.assessment.reason}</p>}
      </div>

      <div className="ngds-mc__meta">
        <p className="ngds-mc__source">
          <Cpu aria-hidden="true" />
          <span><span className="ngds-sr-only">Source: </span>{m.source}</span>
        </p>
        <p className="ngds-mc__fresh">
          <Clock aria-hidden="true" />
          <span><span className="ngds-sr-only">Freshness: </span>{m.freshness}</span>
        </p>
      </div>
    </article>
  );
}
