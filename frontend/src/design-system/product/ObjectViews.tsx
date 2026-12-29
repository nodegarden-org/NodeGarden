import { useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { Camera, CameraOff, Expand, Hourglass } from "lucide-react";
import { Dialog } from "../primitives/Dialog";
import { AssessmentLine } from "./Assessment";
import { Circuit, SchematicArt, type CircuitSignal } from "./SchematicArt";
import { assessmentStyle } from "./presentation";
import type {
  AnchorOperation,
  ArtKind,
  AssessmentPresentation,
  CameraPresentation,
  ObjectCardPresentation,
  TechnicalFact,
} from "./types";
import "./product.css";

const KIND_LABEL = { garden: "Garden", system: "System", node: "Node" } as const;

/**
 * Shared ObjectCard grammar for Garden, System and Node (DS-C06). Identity,
 * actual context, supplied assessment and reason, one relevant preview,
 * and a real link to the canonical destination when one is supplied. The
 * card is a presentation, not a data authority.
 */
export function ObjectCard({
  object,
  illustration,
  headingLevel = 3,
  layout = "stacked",
}: {
  object: ObjectCardPresentation;
  illustration?: ReactNode;
  headingLevel?: 2 | 3 | 4;
  /** row: compact illustration beside the information (P2 Garden Overview). */
  layout?: "stacked" | "row";
}) {
  const Heading = `h${headingLevel}` as const;
  return (
    <article className="ngds-object-card" data-kind={object.kind} data-layout={layout}>
      <div className="ngds-object-card__art">{illustration ?? <SchematicArt art={object.art} decorative />}</div>
      <span className="ngds-eyebrow">{KIND_LABEL[object.kind]}</span>
      <Heading className="ngds-object-card__name">
        {object.href
          ? <a className="ngds-object-card__link" href={object.href}>{object.name}</a>
          : object.name}
      </Heading>
      <p className="ngds-helper">{object.context}</p>
      <AssessmentLine assessment={object.assessment} />
      {object.preview && (
        <p className="ngds-object-card__preview">
          <span className="ngds-helper">{object.preview.label}</span>
          <strong>{object.preview.value}</strong>
        </p>
      )}
    </article>
  );
}

/**
 * Persistent visual anchor (DS-C07, UX V02/N03, DS-L02): the same object
 * identity, illustration and assessment wherever the object is in focus.
 * The aura is a static, subtle wash of the supplied assessment colour; it
 * never animates and never replaces the textual reason. The Living
 * Circuit `signal` (node art only) is independent of the aura.
 *
 * `size="hero"` is the free-standing Home/Garden anchor (DS-L03); its art
 * keeps the same geometry in both views. With `href`, the name is the
 * accessible link and the art is a pointer-only duplicate of it.
 */
export function VisualAnchor({
  name,
  art,
  illustration,
  assessment,
  description,
  href,
  historical = false,
  size = "standard",
  signal,
  showAssessment = true,
  headingLevel = 2,
  nameId,
  operation,
  children,
}: {
  name: string;
  art: ArtKind;
  illustration?: ReactNode;
  assessment: AssessmentPresentation;
  description?: string;
  /** Canonical destination when the anchor is an entry point. */
  href?: string;
  historical?: boolean;
  size?: "standard" | "hero";
  signal?: CircuitSignal;
  /** Home shows the judgment in its copy column; the aura stays. */
  showAssessment?: boolean;
  headingLevel?: 1 | 2;
  /** Id of the name heading, e.g. for focus on route entry. */
  nameId?: string;
  /**
   * Operation aura (DS-M02): replaces the assessment wash while a task
   * runs on this object. Calm blue while working, green only for a
   * supplied confirmed result, neutral when the outcome is unknown.
   */
  operation?: AnchorOperation;
  children?: ReactNode;
}) {
  const Heading = `h${headingLevel}` as const;
  return (
    <section
      className="ngds-anchor"
      aria-label={name}
      style={assessmentStyle(assessment.state)}
      data-state={assessment.state}
      data-size={size}
      data-signal={signal}
      data-operation={operation}
    >
      <div className="ngds-anchor__art">
        <span className="ngds-anchor__aura" aria-hidden="true" />
        {illustration ?? <SchematicArt art={art} signal={signal} decorative={!!href} />}
        {illustration && signal && (
          <svg className="ngds-anchor__circuit" aria-hidden="true" viewBox="0 0 220 195">
            <g transform="translate(110 100) rotate(-17)"><Circuit signal={signal} /></g>
          </svg>
        )}
        {/* Pointer-only duplicate of the name link; the name is the accessible entry. */}
        {href && <a className="ngds-anchor__hit" href={href} tabIndex={-1} aria-hidden="true" />}
      </div>
      <Heading className="ngds-anchor__name" id={nameId} tabIndex={nameId ? -1 : undefined}>
        {href ? <a className="ngds-object-card__link" href={href}>{name}</a> : name}
      </Heading>
      {description && <p className="ngds-helper">{description}</p>}
      {showAssessment && <AssessmentLine assessment={assessment} historical={historical} />}
      {children}
    </section>
  );
}

/**
 * Backend-provided technical facts, kept separate from assessment
 * (DS-C07). An online node may still carry a critical reading. Only the
 * supplied facts render; nothing is estimated.
 */
function FactList({ facts }: { facts: readonly TechnicalFact[] }) {
  return (
    <dl className="ngds-facts__list">
      {facts.map((fact) => (
        <div key={fact.label} className="ngds-facts__row">
          <dt>{fact.label}</dt>
          <dd className={fact.mono ? "ngds-facts__mono" : undefined}>{fact.value}</dd>
        </div>
      ))}
    </dl>
  );
}

export function TechnicalFacts({
  title,
  facts,
  note,
  details,
  detailsLabel = "Technical details",
}: {
  title: string;
  facts: readonly TechnicalFact[];
  note?: string;
  /** Diagnostic facts behind a collapsed disclosure; every value is kept. */
  details?: readonly TechnicalFact[];
  detailsLabel?: string;
}) {
  return (
    <section className="ngds-panel ngds-facts" aria-label={title}>
      <h3 className="ngds-panel__title">{title}</h3>
      {note && <p className="ngds-helper">{note}</p>}
      <FactList facts={facts} />
      {details && details.length > 0 && (
        <details className="ngds-facts__details">
          <summary>{detailsLabel}</summary>
          <FactList facts={details} />
        </details>
      )}
    </section>
  );
}

/**
 * Camera card (DS-C08). Media is not a numeric measurement and a stored
 * snapshot is not a live view. Only a stored resource shows an image;
 * waiting and unavailable are explicit, never a placeholder photo.
 */
export function CameraCard({ camera }: { camera: CameraPresentation }) {
  const [expanded, setExpanded] = useState(false);
  const opener = useRef<HTMLButtonElement>(null);
  const [failed, setFailed] = useState<string>();
  const state = camera.state.status === "stored" && (!camera.state.src || camera.state.src === failed)
    ? { status: "unavailable", reason: "The stored snapshot could not be loaded." } as const
    : camera.state;
  const open = expanded && state.status === "stored";
  // Match the journal dialog's scroll lock for the lifetime of the modal.
  // A swipe across a short image otherwise scrolls the page underneath.
  useLayoutEffect(() => {
    if (!open) return;
    const previous = document.body.style.overflowY;
    document.body.style.overflowY = "hidden";
    return () => { document.body.style.overflowY = previous; };
  }, [open]);
  const caption = state.status === "stored" ? `Stored snapshot · ${state.capturedLabel} · Not a live view` : "";
  return (
    <section className="ngds-panel ngds-camera" aria-label={camera.name} data-camera={state.status}>
      <div className="ngds-camera__head">
        <h3 className="ngds-panel__title">{camera.name}</h3>
        <span className="ngds-helper">{camera.context}</span>
      </div>
      {state.status === "stored" ? (
        <>
          <figure className="ngds-camera__figure">
            <button
              type="button"
              ref={opener}
              className="ngds-camera__open"
              aria-label={`View stored snapshot from ${camera.name}`}
              aria-haspopup="dialog"
              onFocus={(event) => {
                // A partly visible preview can be tapped above the dock. Keep
                // the shell's focus adjustment for keyboard entry only.
                if (open || !event.currentTarget.matches(":focus-visible")) event.stopPropagation();
              }}
              onClick={(event) => {
                event.currentTarget.focus({ preventScroll: true });
                setExpanded(true);
              }}
            >
              <img className="ngds-camera__image" src={state.src} alt={state.alt} onError={() => setFailed(state.src)} />
              <Expand aria-hidden="true" />
            </button>
            <figcaption className="ngds-helper">{caption}</figcaption>
          </figure>
          {open && (
            <Dialog
              size="wide"
              title={camera.name}
              description={camera.context}
              onClose={() => {
                // Restore without the browser scrolling a clipped preview.
                opener.current?.focus({ preventScroll: true });
                setExpanded(false);
              }}
            >
              <figure className="ngds-camera__figure">
                <img className="ngds-camera__full" src={state.src} alt={state.alt} />
                <figcaption className="ngds-helper">{caption}</figcaption>
              </figure>
            </Dialog>
          )}
        </>
      ) : (
        <div className="ngds-camera__placeholder" role="status">
          {state.status === "waiting" ? <Hourglass aria-hidden="true" /> : <CameraOff aria-hidden="true" />}
          <strong>{state.status === "waiting" ? "Waiting for first snapshot" : "Camera unavailable"}</strong>
          <span className="ngds-helper">
            {state.status === "waiting" ? "No stored image yet." : state.reason}
          </span>
        </div>
      )}
      <p className="ngds-helper ngds-camera__note"><Camera aria-hidden="true" />Media evidence, not a measurement.</p>
    </section>
  );
}
