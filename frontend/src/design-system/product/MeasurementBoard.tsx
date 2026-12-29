import { revealAction } from "../layout/clearance";
import { useId, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { SelectField } from "../primitives/Field";
import { Checkbox } from "../primitives/Choice";
import { buttonClass } from "../primitives/buttonClass";
import { StateNotice } from "../primitives/StateNotice";
import { CompareChart, CompareSummary } from "./CompareChart";
import { HistoryChart } from "./HistoryChart";
import { MeasurementCard } from "./MeasurementCard";
import {
  QUANTITY_LABEL,
  QUANTITY_OF,
  resolveDensity,
  resolveTreatment,
  type DensityPreference,
  type TreatmentPreference,
} from "./presentation";
import type { MeasurementPresentation } from "./types";
import "./product.css";

/** Display grouping supplied by the adapter, e.g. per System (UX W04.1). */
export type BoardGroup = { id: string; label: string; measurementIds: readonly string[] };

/**
 * Board view state. A page may own it (controlled) so that Focus,
 * Compare and filters survive navigation and deep links; otherwise the
 * board keeps it itself.
 */
export type BoardView = {
  focusId?: string;
  compareId?: string;
  /** Quantity filter (see QUANTITY_OF); undefined shows all. */
  quantity?: string;
  /** Show only channels whose SUPPLIED assessment asks for action. */
  needsAction?: boolean;
};

/** Board shows filters only when there is something to narrow (UX W04.1). */
export const FILTER_ABOVE = 4;

type Saved = { opener: string; scroll: Array<[Element | Window, number]> };

function scrollPositions(from: Element | null): Array<[Element | Window, number]> {
  const out: Array<[Element | Window, number]> = [];
  for (let el = from?.parentElement; el; el = el.parentElement) {
    if (el.scrollHeight > el.clientHeight && /(auto|scroll)/.test(getComputedStyle(el).overflowY)) out.push([el, el.scrollTop]);
  }
  out.push([window, window.scrollY]);
  return out;
}

/**
 * The shared Measurement Board (UX W04.1, DS-C01). The same component
 * serves Garden, System and Node scope; the adapter decides which
 * measurements belong to the scope and how they are grouped. Nothing is
 * averaged or merged: two channels of one type stay two cards.
 *
 * Expanded Focus opens inside the board, not on a separate page (UX
 * W05.1). Closing restores the board's filters (they never left), the
 * scroll position of every scrolling ancestor, and keyboard focus on the
 * card that opened it. With `compare`, Focus offers an explicit second
 * channel from the same scope (UX W06.1, DS-C05). The parent owns any supported
 * export action outside the cards.
 */
export function MeasurementBoard({
  label,
  measurements,
  density = "auto",
  treatment = "auto",
  timeZone,
  empty,
  groups,
  filters = false,
  compare = false,
  view: controlledView,
  onViewChange,
  historyContent,
  historyPending,
  headingLevel = 3,
}: {
  /** Accessible name of the board region. */
  label: string;
  measurements: readonly MeasurementPresentation[];
  density?: DensityPreference;
  treatment?: TreatmentPreference;
  timeZone?: string;
  /** Shown when the scope has no measurements. */
  empty?: ReactNode;
  groups?: readonly BoardGroup[];
  /** Offer quantity and needs-action filters when the board is large enough. */
  filters?: boolean;
  /** Offer explicit two-channel Compare from Focus. */
  compare?: boolean;
  view?: BoardView;
  onViewChange?: (view: BoardView) => void;
  /** Alternate single-channel evidence (loading, failure or heatmap). */
  historyContent?: ReactNode;
  historyPending?: boolean;
  /** Heading level of group titles; cards sit one level below when grouped. */
  headingLevel?: 2 | 3;
}) {
  const [internalView, setInternalView] = useState<BoardView>({});
  const view = controlledView ?? internalView;
  const setView = (next: BoardView) => {
    if (!controlledView) setInternalView(next);
    onViewChange?.(next);
  };

  const saved = useRef<Saved | null>(null);
  const boardRef = useRef<HTMLDivElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);
  const focusTitleId = useId();
  const boardId = useId();
  const groupId = useId();

  const byId = new Map(measurements.map((m) => [m.id, m]));
  const focused = view.focusId ? byId.get(view.focusId) : undefined;
  const second = focused && compare && view.compareId && view.compareId !== focused.id ? byId.get(view.compareId) : undefined;
  const mode = !focused ? "grid" : second ? "compare" : "focus";

  const quantities = [...new Set(measurements.map((m) => (m.quantity ?? QUANTITY_OF[m.kind])))];
  const showFilters = filters && measurements.length > FILTER_ABOVE;
  const visible = measurements.filter((m) =>
    (!showFilters || !view.quantity || (m.quantity ?? QUANTITY_OF[m.kind]) === view.quantity)
    && (!showFilters || !view.needsAction || m.assessment.state === "attention" || m.assessment.state === "critical"));

  const resolvedDensity = resolveDensity(density, visible.length);
  const resolvedTreatment = resolveTreatment(treatment, resolvedDensity);

  // Focus moves to Close when Focus/Compare opens; when the grid returns,
  // scroll positions are restored and focus goes back to the opener.
  useLayoutEffect(() => {
    if (mode !== "grid") {
      // Deep links and Forward have no grid click. Keep a fallback even
      // if a configuration change removes the focused channel.
      if (!saved.current && focused?.id) saved.current = { opener: focused.id, scroll: [] };
      const close = closeRef.current;
      const card = close?.closest<HTMLElement>(".ngds-focus");
      if (!close || !card) return;
      close.focus({ preventScroll: true });
      // Reveal the first channel picker on pointer entry. Once comparing,
      // keep the heading and focused Close in view even on a tall chart.
      const picker = mode === "focus" && !close.matches(":focus-visible") ? card.querySelector("select") : null;
      return revealAction(picker ?? close, card, close);
    }
    const restore = saved.current;
    if (!restore) return;
    saved.current = null;
    for (const [target, top] of restore.scroll) {
      if (target === window) window.scrollTo({ top });
      else (target as Element).scrollTop = top;
    }
    const opener = [...(boardRef.current?.querySelectorAll<HTMLElement>("[data-expand-id]") ?? [])]
      .find((element) => element.dataset.expandId === restore.opener);
    if (opener) opener.focus({ preventScroll: restore.scroll.length > 0 });
    else boardRef.current?.focus();
  }, [mode, focused?.id]);

  function open(id: string) {
    saved.current = { opener: id, scroll: scrollPositions(boardRef.current) };
    setView({ ...view, focusId: id, compareId: undefined });
  }

  function close() {
    setView({ ...view, focusId: undefined, compareId: undefined });
  }

  const card = (measurement: MeasurementPresentation, level: 3 | 4) => (
    <MeasurementCard
      key={measurement.id}
      measurement={measurement}
      density={resolvedDensity}
      treatment={resolvedTreatment}
      controls={boardId}
      onExpand={() => open(measurement.id)}
      headingLevel={level}
    />
  );

  function grid() {
    if (visible.length === 0) {
      return (
        <StateNotice kind="empty" title="No channels match these filters">
          {measurements.length} {measurements.length === 1 ? "channel is" : "channels are"} in this scope; change or clear the filters.
        </StateNotice>
      );
    }
    if (!groups) return <div className="ngds-board__grid">{visible.map((m) => card(m, 3))}</div>;
    const Heading = `h${headingLevel}` as const;
    const grouped = new Set(groups.flatMap((g) => g.measurementIds));
    const all = [...groups, { id: "other", label: "Other channels", measurementIds: measurements.filter((m) => !grouped.has(m.id)).map((m) => m.id) }];
    return all.map((group) => {
      const items = visible.filter((m) => group.measurementIds.includes(m.id));
      if (items.length === 0) return null;
      const titleId = `${groupId}-${group.id}`;
      return (
        <section key={group.id} className="ngds-board__group" aria-labelledby={titleId}>
          <Heading id={titleId} className="ngds-board__group-title">{group.label}</Heading>
          <div className="ngds-board__grid">{items.map((m) => card(m, headingLevel === 2 ? 3 : 4))}</div>
        </section>
      );
    });
  }

  const candidates = focused ? measurements.filter((m) => m.id !== focused.id) : [];
  const compareSelect = focused && compare && candidates.length > 0 && (
    <SelectField
      label={second ? "Second channel" : "Compare with"}
      value={second?.id ?? ""}
      onChange={(event) => setView({ ...view, compareId: event.target.value || undefined })}
      options={[
        ...(second ? [] : [{ value: "", label: "Choose a second channel…" }]),
        ...candidates.map((m) => ({ value: m.id, label: `${m.name} · ${m.source}` })),
      ]}
    />
  );

  return (
    <div
      tabIndex={-1}
      id={boardId}
      ref={boardRef}
      className="ngds-board"
      role="region"
      aria-label={label}
      data-density={resolvedDensity}
      data-treatment={resolvedTreatment}
      data-mode={mode}
    >
      {measurements.length === 0 ? (
        empty ?? <StateNotice kind="empty" title="No measurements here yet">No measurement channels belong to this scope.</StateNotice>
      ) : focused ? (
        <section
          className="ngds-focus"
          aria-busy={mode === "focus" && historyPending || undefined}
          aria-labelledby={focusTitleId}
          data-focus-id={focused.id}
          data-compare-id={second?.id}
          onKeyDown={(event) => {
            if (event.key === "Escape") {
              event.preventDefault();
              close();
            }
          }}
        >
          <div className="ngds-focus__head">
            <div>
              <span className="ngds-eyebrow">{second ? "Comparing two channels" : "Expanded measurement"}</span>
              <h3 id={focusTitleId} className="ngds-focus__title" tabIndex={-1}>
                {second ? `${focused.name} and ${second.name}` : focused.name}
              </h3>
            </div>
            <div className="ngds-focus__actions">
              {second && (
                <button type="button" className={buttonClass("ghost")} onClick={() => setView({ ...view, compareId: undefined })}>
                  Stop comparing
                </button>
              )}
              <button ref={closeRef} type="button" className={buttonClass("secondary")} onClick={close}>
                Close
              </button>
            </div>
          </div>
          {second ? (
            <>
              <CompareSummary first={focused} second={second} />
              <CompareChart first={focused} second={second} timeZone={timeZone} />
              <div className="ngds-focus__tools">{compareSelect}</div>
            </>
          ) : (
            <>
              <MeasurementCard measurement={focused} density="expanded" treatment={resolvedTreatment} />
              {historyContent ?? (focused.history ? (
                <HistoryChart
                  name={focused.name}
                  unit={focused.unit}
                  precision={focused.precision}
                  history={focused.history}
                  limits={focused.limits}
                  timeZone={timeZone}
                />
              ) : (
                <p className="ngds-helper">No interpreted history available.</p>
              ))}
              {compareSelect && <div className="ngds-focus__tools">{compareSelect}</div>}
            </>
          )}
        </section>
      ) : (
        <>
          {showFilters && (
            <div className="ngds-board__filters" role="group" aria-label={`Filter ${label}`}>
              <SelectField
                label="Quantity"
                value={view.quantity ?? ""}
                onChange={(event) => setView({ ...view, quantity: event.target.value || undefined })}
                options={[{ value: "", label: "All quantities" }, ...quantities.map((q) => ({ value: q, label: QUANTITY_LABEL[q] }))]}
              />
              <Checkbox
                label="Only channels that need action"
                checked={!!view.needsAction}
                onChange={(event) => setView({ ...view, needsAction: event.target.checked || undefined })}
              />
              <p className="ngds-helper" aria-live="polite">
                {visible.length === measurements.length ? `${measurements.length} channels` : `${visible.length} of ${measurements.length} channels`}
              </p>
            </div>
          )}
          {grid()}
        </>
      )}
    </div>
  );
}
