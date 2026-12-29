import type { ReactNode, Ref } from "react";
import { CircleCheck, CircleSlash, History } from "lucide-react";
import { AssessmentIcon } from "../product/Assessment";
import { ASSESSMENT_LABEL, assessmentStyle } from "../product/presentation";
import type { AttentionItemPresentation, HubConnectivity } from "../product/types";
import { buttonClass } from "../primitives/buttonClass";
import { StateNotice } from "../primitives/StateNotice";
import "./layout.css";

const CLOSURE_LABEL = {
  recovered: "Recovered",
  rule_disabled: "Closed: rule disabled, not a recovery",
  rule_changed: "Closed: rule changed, not a recovery",
} as const;

type EvidenceHandler = (item: AttentionItemPresentation) => void;

function EvidenceLink({ item, onEvidence, quiet = false }: { item: AttentionItemPresentation; onEvidence?: EvidenceHandler; quiet?: boolean }) {
  if (!item.evidenceHref) return null;
  return (
    <a className={quiet ? "ngds-attention__link" : buttonClass("secondary")} href={item.evidenceHref} onClick={() => onEvidence?.(item)}>
      Show evidence<span className="ngds-sr-only">: {item.title}</span>
    </a>
  );
}

/** Measurement provenance, thresholds, timestamps and closure, on request. */
function Details({ item }: { item: AttentionItemPresentation }) {
  return (
    <details className="ngds-attention__details">
      <summary>Details<span className="ngds-sr-only">: {item.title}</span></summary>
      <dl>
        <div><dt>Reason</dt><dd>{item.reason}</dd></div>
        {item.evidence && <div><dt>Evidence</dt><dd className="ngds-attention__evidence">{item.evidence}</dd></div>}
        <div><dt>Source</dt><dd>{item.context}</dd></div>
        <div><dt>Time</dt><dd>{item.timeLabel}</dd></div>
        {item.closure && <div><dt>Closure</dt><dd>{item.closure}</dd></div>}
      </dl>
    </details>
  );
}

/** Open or last-known episode: what, where, since when, and the way to its evidence. */
function OpenItem({ item, onEvidence }: { item: AttentionItemPresentation; onEvidence?: EvidenceHandler }) {
  const lastKnown = item.status === "last_known";
  return (
    <li className="ngds-attention__item" data-status={item.status} data-severity={item.severity} style={assessmentStyle(item.severity)}>
      <p className="ngds-attention__severity">
        {lastKnown ? <History aria-hidden="true" /> : <AssessmentIcon state={item.severity} />}
        <span>
          {lastKnown ? "Last known, unresolved" : ASSESSMENT_LABEL[item.severity]}
          {lastKnown && <span className="ngds-sr-only"> ({ASSESSMENT_LABEL[item.severity]} when open)</span>}
        </span>
        {item.when && <span className="ngds-attention__when">· {item.when}</span>}
      </p>
      <h4 className="ngds-attention__title">{item.title}</h4>
      <p className="ngds-helper">{item.affected ?? item.context}</p>
      <div className="ngds-attention__actions">
        <EvidenceLink item={item} onEvidence={onEvidence} />
        <Details item={item} />
      </div>
    </li>
  );
}

/** Recently closed episode, compact: how it ended comes first. */
function ClosedItem({ item, onEvidence }: { item: AttentionItemPresentation; onEvidence?: EvidenceHandler }) {
  const recovered = item.closureKind === "recovered";
  return (
    <li className="ngds-attention__item" data-status="closed" data-closure={item.closureKind}>
      <p className="ngds-attention__severity">
        {recovered ? <CircleCheck aria-hidden="true" /> : <CircleSlash aria-hidden="true" />}
        <span>{item.closureKind ? CLOSURE_LABEL[item.closureKind] : "Closed"}</span>
        {item.when && <span className="ngds-attention__when">· {item.when}</span>}
        <span className="ngds-sr-only"> ({ASSESSMENT_LABEL[item.severity]} when open)</span>
      </p>
      <h4 className="ngds-attention__title">{item.title}</h4>
      <p className="ngds-helper">{item.affected ?? item.context}</p>
      <div className="ngds-attention__actions">
        <EvidenceLink item={item} onEvidence={onEvidence} quiet />
        <Details item={item} />
      </div>
    </li>
  );
}

/**
 * Global Attention Panel, daily-experience portion (UX W10C, DS-L05). A
 * floating, non-modal panel beneath the bell: it never reflows the page
 * and is independent of the selected Garden. The overview is short —
 * current attention first, each with its affected object, time and a way
 * to the evidence, then compact recently closed episodes — and the
 * measurement provenance, thresholds, timestamps and closure details sit
 * in a Details disclosure per episode. A recovery and a closure by a
 * disabled or changed rule read differently. Opening, reading or closing
 * the panel changes no episode and no assessment; there is no unread
 * count, read, acknowledge or snooze.
 */
export function AttentionPanel({
  id,
  open,
  hub,
  items,
  coverage = [],
  unconfirmed,
  onClose,
  onEvidence,
  headingRef,
  footer,
}: {
  id: string;
  open: boolean;
  hub: HubConnectivity | null;
  items: readonly AttentionItemPresentation[];
  /** Supplied gaps in alerting, e.g. a Garden still waiting for first readings. */
  coverage?: readonly string[];
  unconfirmed?: string;
  onClose: () => void;
  /**
   * Called when Show evidence is activated, before the link navigates. The
   * page closes the panel and moves focus to the evidence, also when the
   * link points at the route that is already open.
   */
  onEvidence?: EvidenceHandler;
  headingRef?: Ref<HTMLHeadingElement>;
  /** Further destinations, e.g. Journal alert history and delivery settings. */
  footer?: ReactNode;
}) {
  const active = items.filter((i) => i.status === "active");
  const lastKnown = items.filter((i) => i.status === "last_known");
  const closed = items.filter((i) => i.status === "closed");
  const connected = hub === "connected";
  return (
    <section
      id={id}
      className="ngds-attention"
      aria-labelledby={`${id}-title`}
      hidden={!open}
      onKeyDown={(event) => {
        if (event.key === "Escape") {
          event.preventDefault();
          onClose();
        }
      }}
    >
      <div className="ngds-attention__head">
        <h2 id={`${id}-title`} ref={headingRef} tabIndex={-1} className="ngds-attention__heading">Attention</h2>
        <button type="button" className={buttonClass("ghost")} onClick={onClose}>Close</button>
      </div>

      {hub === "unavailable" && (
        <StateNotice kind="unavailable" title="Hub unavailable" live={false}>
          Current alerts can't be confirmed. Below is what was open at last contact.
        </StateNotice>
      )}

      {connected && (
        <div className="ngds-attention__section">
          <h3 className="ngds-eyebrow">Needs action now</h3>
          {active.length > 0
            ? <ul className="ngds-attention__list">{active.map((i) => <OpenItem key={i.id} item={i} onEvidence={onEvidence} />)}</ul>
            : (
              <p className="ngds-attention__empty">
                {unconfirmed ?? "Nothing needs action right now."}
                <span className="ngds-helper"> Alerts follow your configured rules; this is not a statement about plant health.</span>
              </p>
            )}
          {coverage.map((note) => <p key={note} className="ngds-helper ngds-attention__coverage">{note}</p>)}
        </div>
      )}

      {lastKnown.length > 0 && (
        <div className="ngds-attention__section">
          <h3 className="ngds-eyebrow">Open at last contact</h3>
          <ul className="ngds-attention__list">{lastKnown.map((i) => <OpenItem key={i.id} item={i} onEvidence={onEvidence} />)}</ul>
        </div>
      )}

      {closed.length > 0 && (
        <div className="ngds-attention__section">
          <h3 className="ngds-eyebrow">Recently closed</h3>
          <ul className="ngds-attention__list" data-compact="true">{closed.map((i) => <ClosedItem key={i.id} item={i} onEvidence={onEvidence} />)}</ul>
        </div>
      )}

      {footer && <div className="ngds-attention__footer">{footer}</div>}
    </section>
  );
}
