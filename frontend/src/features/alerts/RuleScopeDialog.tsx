import { useDraftGuard } from "../../hooks/useDraftGuard";
import { useCallback, useContext, useEffect, useEffectEvent, useMemo, useRef, useState, useSyncExternalStore, type RefObject } from "react";
import { createPortal } from "react-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { getRuleMeasurements } from "../../api/alerts";
import { WSContext } from "../../providers/WebSocketContext";
import { AlertTriangle, ChevronDown, ChevronRight, Pencil, Plus, Trash2, X } from "lucide-react";
import { Link } from "react-router-dom";
import type { AlertOperator, AlertRule, AlertScopeType, AlertSeverity, NodeListItem } from "../../api/types";
import { ApiClientError } from "../../api/client";
import {
  alertKeys,
  useAlertRules,
  useCreateAlertRule,
  useDeleteAlertRule,
  usePatchAlertRule,
  useRuleImpactPreview,
} from "../../hooks/useAlerts";
import { useGardens } from "../../hooks/useGardens";
import { useNodes } from "../../hooks/useNodes";
import { useChannel } from "../../providers/useWebSocket";
import {
  changedRuleFields,
  impactCopy,
  initialReachingFilter,
  newRuleScopeSelection,
  normalizeRuleMeasurementId,
  persistedRuleScopeValue,
  previewDisplayState,
  previewInputIsComplete,
  ruleMeasurementChoices,
  rulesReachingContext,
  scopeOptions,
  scopeSelectionIsValid,
  type PreviewDisplayState,
  type RuleMeasurementChoice,
  type RuleScopeContext,
  type RuleScopeOption,
} from "./ruleEditorModel";
import { nextTrapTarget } from "./dialogFocusModel";
import "./RuleScopeDialog.css";

export type { RuleScopeContext } from "./ruleEditorModel";

type AlertRulesButtonProps = {
  context: RuleScopeContext;
  label?: string;
  className?: string;
  initialRule?: AlertRule;
};

const SCOPE_ORDER: Record<AlertScopeType, number> = { global: 0, garden: 1, system: 2, node: 3 };
const SCOPE_TYPES: AlertScopeType[] = ["global", "garden", "system", "node"];
const FOCUSABLE_SELECTOR = "button:not(:disabled), a[href], input:not(:disabled), select:not(:disabled), [tabindex]:not([tabindex='-1'])";
const PREVIEW_DEBOUNCE_MS = 300;
const CONDITION_CONFLICT = "This rule was changed elsewhere. Your changes were not saved. Reopen the rule to review the latest settings.";

function showConflict(element: HTMLDivElement | null) {
  element?.scrollIntoView({ block: "nearest" });
}

const OPERATORS: { value: AlertOperator; label: string; range: boolean }[] = [
  { value: "gt", label: "above", range: false },
  { value: "gte", label: "at or above", range: false },
  { value: "lt", label: "below", range: false },
  { value: "lte", label: "at or below", range: false },
  { value: "eq", label: "equals", range: false },
  { value: "neq", label: "not equal to", range: false },
  { value: "outside_range", label: "outside range", range: true },
  { value: "inside_range", label: "inside range", range: true },
];
const SEVERITIES: { value: AlertSeverity; label: string; hint: string }[] = [
  { value: "info", label: "Info", hint: "A reference condition that does not raise the garden verdict." },
  { value: "warning", label: "Attention", hint: "Something has drifted and should be reviewed." },
  { value: "error", label: "Error", hint: "A serious condition that needs intervention." },
  { value: "critical", label: "Critical", hint: "Immediate action is required." },
];

export function AlertRulesButton({ context, label = "Alert rules…", className = "ng-btn ng-btn--ghost", initialRule }: AlertRulesButtonProps) {
  const [open, setOpen] = useState(false);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const close = useCallback(() => setOpen(false), []);
  return (
    <>
      <button ref={triggerRef} className={className} type="button" onClick={() => setOpen(true)}>{label}</button>
      {open && <RuleScopeDialog context={context} onClose={close} returnFocusRef={triggerRef} initialRule={initialRule} />}
    </>
  );
}

export function RuleScopeDialog({
  context,
  onClose,
  returnFocusRef,
  initialRule,
}: {
  context: RuleScopeContext;
  onClose: () => void;
  returnFocusRef?: RefObject<HTMLElement | null>;
  initialRule?: AlertRule;
}) {
  const dialogRef = useRef<HTMLDivElement>(null);
  const rulesQuery = useAlertRules();
  const gardensQuery = useGardens();
  const nodesQuery = useNodes();
  const connection = useContext(WSContext);
  const offline = connection !== null && connection.status !== "connected";
  const writing = useRef(false);
  const createRule = useCreateAlertRule();
  const patchRule = usePatchAlertRule();
  const deleteRule = useDeleteAlertRule();
  const [filterActive, setFilterActive] = useState(() => initialReachingFilter(context));
  const [editing, setEditing] = useState<AlertRule | "new" | null>(() => initialRule ?? null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  useChannel("alerts");
  useChannel("gardens");
  useChannel("nodes");
  useDialogFocus(dialogRef, onClose, editing ? "editor" : "list", returnFocusRef);

  const gardens = useMemo(() => gardensQuery.data?.items ?? [], [gardensQuery.data?.items]);
  const nodes = useMemo(() => nodesQuery.data?.items ?? [], [nodesQuery.data?.items]);
  const allRules = useMemo(() => sortRules(rulesQuery.data?.items ?? []), [rulesQuery.data?.items]);
  const options = useMemo(() => scopeOptions(gardens, nodes), [gardens, nodes]);
  const topologyPending = filterActive
    && context.scopeType !== "global"
    && (gardensQuery.isLoading || nodesQuery.isLoading);
  const topologyError = filterActive
    && context.scopeType !== "global"
    ? gardensQuery.error ?? nodesQuery.error
    : null;
  const rules = filterActive
    ? rulesReachingContext(allRules, context, gardens, nodes)
    : allRules;

  // One explicit action, one write. Leave the confirmed list and draft
  // untouched on refusal, and let the shared hooks reconcile on success.
  const busy = offline || createRule.isPending || patchRule.isPending || deleteRule.isPending;
  async function write(change: () => Promise<unknown>, editsCondition = false) {
    if (writing.current || busy) return;
    writing.current = true;
    setErrorMessage(null);
    try {
      await change();
      setEditing(null);
    } catch (error) {
      if (editsCondition && error instanceof ApiClientError && error.status === 409) {
        setErrorMessage(CONDITION_CONFLICT);
      } else {
        setErrorMessage(error instanceof ApiClientError ? error.message : "Could not change the alert rule.");
      }
    } finally {
      writing.current = false;
    }
  }

  function saveRule(input: RuleDraft, existing: AlertRule | null) {
    const name = existing?.name === input.name ? input.name : input.name.trim() || ruleName(input);
    const range = isRangeOperator(input.operator);
    const editableFields = {
      name,
      measurement_id: existing?.measurement_id === input.measurement_id
        ? input.measurement_id : normalizeRuleMeasurementId(input.measurement_id),
      operator: input.operator,
      threshold_value: range ? null : numberOrNull(input.threshold_value),
      threshold_min: range ? numberOrNull(input.threshold_min) : null,
      threshold_max: range ? numberOrNull(input.threshold_max) : null,
      severity: input.severity,
      enabled: input.enabled,
      notify: input.notify,
      cooldown_seconds: numberOrNull(input.cooldown_seconds),
    };

    if (existing) {
      const update = changedRuleFields(existing, editableFields);
      if (!Object.keys(update).length) return setEditing(null);
      void write(() => patchRule.mutateAsync({ ruleId: existing.alert_rule_id, update }), !!update.expected_condition);
    } else {
      void write(() => createRule.mutateAsync({
        ...editableFields,
        scope_type: input.scope_type,
        scope_id: input.scope_id,
      }));
    }
  }

  const loading = rulesQuery.isPending || topologyPending;
  const queryError = rulesQuery.error ?? topologyError;

  const dialog = (
    <div className="rsd-scrim" onMouseDown={onClose}>
      <div ref={dialogRef} className="rsd-dialog" role="dialog" aria-modal="true" aria-labelledby="rsd-title" onMouseDown={(event) => event.stopPropagation()}>
        {editing ? (
          <RuleEditor
            context={context}
            initial={editing === "new" ? null : editing}
            options={options}
            saving={createRule.isPending || patchRule.isPending}
            offline={offline}
            errorMessage={errorMessage}
            onSave={saveRule}
            onCancel={() => { setEditing(null); setErrorMessage(null); }}
          />
        ) : (
          <>
            <header className="rsd-head">
              <div>
                <h2 id="rsd-title">Alert rules</h2>
                {!loading && !queryError && <p>{filterActive ? `${rules.length} ${plural(rules.length, "rule")} reaching ${context.label}` : `${allRules.length} ${plural(allRules.length, "rule")} across the hub`} · they stack, they do not override</p>}
              </div>
              <button className="rsd-icon-button" type="button" onClick={onClose} aria-label="Close alert rules"><X size={18} /></button>
            </header>
            <div className="rsd-body">
              <div className="rsd-filter-row" role="group" aria-label="Rule list filter">
                {filterActive ? (
                  <button type="button" className="rsd-filter" onClick={() => setFilterActive(false)} aria-label={`Remove Reaching ${context.label} filter`}>
                    Reaching {context.label}<X size={14} aria-hidden="true" />
                  </button>
                ) : <span className="rsd-filter-label">All rules</span>}
              </div>
              {offline && <p className="rsd-error" role="status">Hub offline. Last known rules only.</p>}
              {errorMessage && <p className="rsd-error" role="alert">{errorMessage}</p>}
              {loading ? <p className="rsd-state" role="status">{offline ? "Rules unavailable." : "Loading alert rules…"}</p> : queryError ? (
                <div className="rsd-state rsd-state--error" role="alert">
                  <p>Could not load alert rules.</p>
                  <button className="ng-btn ng-btn--ghost" type="button" onClick={() => {
                    void rulesQuery.refetch();
                    if (context.scopeType !== "global") {
                      void gardensQuery.refetch();
                      void nodesQuery.refetch();
                    }
                  }}>Retry</button>
                </div>
              ) : rules.length === 0 ? (
                <div className="rsd-empty"><h3>{filterActive ? `Nothing reaches ${context.label}` : "No alert rules yet"}</h3><p>{filterActive ? "Remove the filter to see every rule, or create one here." : "Create a rule to start watching an exact measurement."}</p></div>
              ) : (
                <RuleList
                  rules={rules}
                  nodes={nodes}
                  busy={busy || rulesQuery.isFetching}
                  onEdit={(rule) => { setErrorMessage(null); setEditing(rule); }}
                  onToggle={(rule) => void write(() => patchRule.mutateAsync({ ruleId: rule.alert_rule_id, update: { enabled: !rule.enabled } }))}
                  onDelete={(rule) => {
                    if (confirm(`Delete alert rule "${rule.name}"?\n\nExisting alert history remains.`)) void write(() => deleteRule.mutateAsync(rule.alert_rule_id));
                  }}
                />
              )}
            </div>
            <footer className="rsd-foot"><button className="ng-btn ng-btn--ghost" type="button" onClick={onClose}>Close</button><button className="ng-btn ng-btn--primary" type="button" disabled={busy} onClick={() => { setErrorMessage(null); setEditing("new"); }}><Plus size={15} /> New rule</button></footer>
          </>
        )}
      </div>
    </div>
  );
  // Keep every invocation above the dock and outside its page's layout.
  const root = connection && typeof document !== "undefined" && document.querySelector("[data-ngds]");
  return root ? createPortal(<div className="living-rules">{dialog}</div>, root) : dialog;
}

function RuleList({ rules, nodes, busy, onEdit, onToggle, onDelete }: {
  rules: AlertRule[];
  nodes: NodeListItem[];
  busy: boolean;
  onEdit: (rule: AlertRule) => void;
  onToggle: (rule: AlertRule) => void;
  onDelete: (rule: AlertRule) => void;
}) {
  const groups = groupRules(rules);
  return <div className="rsd-groups">{groups.map((group) => (
    <section key={group.key} className="rsd-group">
      <header><span>{group.name}</span><em>{group.scopeType}</em></header>
      <div>{group.rules.map((rule) => (
        <article key={rule.alert_rule_id} className={`rsd-rule ${!rule.enabled ? "rsd-rule--disabled" : ""}`}>
          <span className="rsd-level">{severityLabel(rule.severity)}</span>
          <div className="rsd-rule-main">
            <div><strong>{rule.name}</strong><ScopeLink rule={rule} nodes={nodes} />{!rule.enabled && <small>Disabled</small>}</div>
            <p><code>{rule.measurement_id}</code> {ruleSentence(rule)}</p>
          </div>
          <div className="rsd-rule-actions">
            <button type="button" className={`rsd-switch ${rule.enabled ? "rsd-switch--on" : ""}`}
              onClick={() => onToggle(rule)} disabled={busy}
              role="switch" aria-checked={rule.enabled} aria-label={`Enabled for ${rule.name}`}>
              <span />
            </button>
            <button type="button" className="rsd-icon-button" onClick={() => onEdit(rule)} disabled={busy} aria-label={`Edit ${rule.name}`}><Pencil size={15} /></button>
            <button type="button" className="rsd-icon-button rsd-icon-button--danger" onClick={() => onDelete(rule)} disabled={busy} aria-label={`Delete ${rule.name}`}><Trash2 size={15} /></button>
          </div>
        </article>
      ))}</div>
    </section>
  ))}</div>;
}

type RuleDraft = {
  name: string;
  measurement_id: string;
  operator: AlertOperator;
  threshold_value: number | "" | null;
  threshold_min: number | "" | null;
  threshold_max: number | "" | null;
  severity: AlertSeverity;
  scope_type: AlertScopeType;
  scope_id: string | null;
  enabled: boolean;
  notify: boolean;
  cooldown_seconds: number | "" | null;
};

function severityLabel(value: AlertSeverity) {
  return value === "warning" ? "Warning" : SEVERITIES.find(s => s.value === value)?.label ?? value;
}

function MeasurementPicker({ choices, id, select }: {
  choices: RuleMeasurementChoice[];
  id: string;
  select: (key: string) => void;
}) {
  const selected = choices.find(choice => choice.key === id);
  return <label>
    <span>Measurement</span>
    <select value={id} onChange={event => select(event.target.value)}>
      <option value="">Choose a measurement</option>
      {id && !selected && <option value={id}>Unlisted · {id}</option>}
      {choices.map(choice => {
        const duplicate = choices.some(other => other !== choice && other.label === choice.label);
        return <option key={choice.key} value={choice.key}>
          {choice.label}{duplicate || choice.conflict ? " · " + choice.key : ""}{choice.unit && " · " + choice.unit}
        </option>;
      })}
    </select>
  </label>;
}

function RuleEditor({ context, initial: rule, options, saving, offline, errorMessage, onSave, onCancel }: {
  context: RuleScopeContext;
  initial: AlertRule | null;
  options: RuleScopeOption[];
  saving: boolean;
  offline: boolean;
  errorMessage: string | null;
  onSave: (draft: RuleDraft, existing: AlertRule | null) => void;
  onCancel: () => void;
}) {
  // The draft and its comparison basis belong to this opening, across cache refreshes.
  const [initial] = useState(() => rule && Object.freeze({ ...rule }));
  const [draft, setDraft] = useState<RuleDraft>(() => initial ? {
    name: initial.name, measurement_id: initial.measurement_id, operator: initial.operator,
    threshold_value: initial.threshold_value, threshold_min: initial.threshold_min, threshold_max: initial.threshold_max,
    severity: initial.severity, scope_type: initial.scope_type, scope_id: initial.scope_id,
    enabled: initial.enabled, notify: initial.notify, cooldown_seconds: initial.cooldown_seconds,
  } : {
    name: "", measurement_id: "", operator: "gt", threshold_value: "", threshold_min: null, threshold_max: null,
    severity: "warning", scope_type: context.scopeType, scope_id: context.scopeId,
    enabled: true, notify: true, cooldown_seconds: null,
  });
  const [initialDraft] = useState(draft);
  useDraftGuard(JSON.stringify(draft) !== JSON.stringify(initialDraft));
  const [advanced, setAdvanced] = useState(false);
  const range = isRangeOperator(draft.operator);
  // The measurement id feeds the network input debounced: one request and one
  // spoken update per settled entry instead of per keystroke.
  const requestedMeasurementId = useDebouncedValue(
    normalizeRuleMeasurementId(draft.measurement_id),
    PREVIEW_DEBOUNCE_MS,
  );
  const completePreviewInput = previewInputIsComplete(
    draft.scope_type,
    draft.scope_id,
    draft.measurement_id,
    options,
  );
  const previewRequestable = completePreviewInput && !offline && !saving
    && requestedMeasurementId === normalizeRuleMeasurementId(draft.measurement_id);
  const previewInput = useMemo(() => previewRequestable ? {
    scope_type: draft.scope_type,
    scope_id: draft.scope_id,
    measurement_id: requestedMeasurementId,
  } : null, [previewRequestable, requestedMeasurementId, draft.scope_id, draft.scope_type]);
  const preview = useRuleImpactPreview(previewInput);
  const previewState = previewDisplayState(
    draft.measurement_id,
    previewRequestable ? requestedMeasurementId : "",
    preview.isPending || preview.isFetching ? "pending" : preview.error ? "error" : "ready",
  );
  const availableScopeOptions = options.filter((option) => option.scopeType === draft.scope_type);
  const measurementValid = normalizeRuleMeasurementId(draft.measurement_id).length > 0
    && normalizeRuleMeasurementId(draft.measurement_id).length <= 100;
  const scopeValid = scopeSelectionIsValid(draft.scope_type, draft.scope_id, options);
  const saveScopeValid = initial !== null || scopeValid;
  const valid = measurementValid && saveScopeValid && (range
    ? isNumber(draft.threshold_min) && isNumber(draft.threshold_max) && Number(draft.threshold_min) < Number(draft.threshold_max)
    : isNumber(draft.threshold_value));
  const suggestion = ruleName(draft);
  const queryKey = [...alertKeys.impactPreviews(), "measurements", draft.scope_type, draft.scope_id];
  const client = useQueryClient();
  const inventory = useQuery({
    queryKey,
    queryFn: ({ signal }) => getRuleMeasurements(draft.scope_type, draft.scope_id, signal),
    enabled: !context.measurements && scopeValid && !offline && !saving,
    staleTime: 0,
    retry: false,
  });
  const invalidated = () => client.getQueryState(queryKey)?.isInvalidated === true;
  const pending = useSyncExternalStore(client.getQueryCache().subscribe, invalidated, invalidated);
  const checking = !context.measurements && scopeValid && !offline &&
    (inventory.isPending || inventory.isFetching || (pending && !inventory.isError));
  const confirmed = !offline && scopeValid && !checking && inventory.isSuccess ? inventory.data : undefined;
  const choices = context.measurements?.(draft.scope_type, draft.scope_id)
    ?? (confirmed ? ruleMeasurementChoices(confirmed) : []);
  const selected = choices.find(choice => choice.key === normalizeRuleMeasurementId(draft.measurement_id));
  const suffix = selected?.unit ? ` (${selected.unit})` : "";

  // A live Applied Config change can alter the meaning of the same key.
  // Do not attach a number already entered to a newly reported unit.
  const identity = JSON.stringify([selected?.unit, selected?.label, selected?.conflict]);
  const [lastIdentity, setLastIdentity] = useState<string | null>(null);
  if (confirmed && lastIdentity !== identity) {
    setLastIdentity(identity);
    if (lastIdentity !== null) setDraft({ ...draft, threshold_min: null, threshold_max: null, threshold_value: null });
  }

  // Keep the existing number only for edits to whitespace around the same
  // exact key. A new channel or scope can use a different unit.
  function changeTarget(change: Partial<Pick<RuleDraft, "measurement_id" | "scope_type" | "scope_id">>) {
    const next = { ...draft, ...change };
    const same = normalizeRuleMeasurementId(next.measurement_id) === normalizeRuleMeasurementId(draft.measurement_id)
      && draft.scope_type === next.scope_type && draft.scope_id === next.scope_id;
    setDraft(same ? next : { ...next, threshold_min: null, threshold_max: null, threshold_value: null });
  }

  function setOperator(operator: AlertOperator) {
    const nextRange = isRangeOperator(operator);
    setDraft((current) => ({ ...current, operator,
      threshold_value: nextRange ? null : current.threshold_min ?? "",
      threshold_min: nextRange ? current.threshold_value ?? "" : null,
      threshold_max: nextRange ? "" : null,
    }));
  }

  return <>
    <header className="rsd-head"><button className="rsd-icon-button" type="button" onClick={onCancel} aria-label="Back to rules"><ChevronRight className="rsd-back" size={18} /></button><div><h2 id="rsd-title">{initial ? "Edit rule" : "New rule"}</h2><p>{initial ? "The saved scope is fixed. Other rule fields remain editable." : `Starts at ${context.label}; choose another scope before creation if needed.`}</p></div><button className="rsd-icon-button" type="button" onClick={onCancel} aria-label="Cancel rule editing"><X size={18} /></button></header>
    <div className="rsd-body rsd-editor">
      <div className="rsd-field-row">
        {initial ? (
          <label><span>Applies to</span><input value={persistedRuleScopeValue(initial, options)} readOnly aria-readonly="true" /></label>
        ) : (
          <div className="rsd-scope-fields">
            <label><span>Scope type</span><select value={draft.scope_type} onChange={(event) => {
              const scopeType = event.target.value as AlertScopeType;
              changeTarget(newRuleScopeSelection(scopeType));
            }}>{SCOPE_TYPES.map((scopeType) => <option key={scopeType} value={scopeType}>{scopeType}</option>)}</select></label>
            {draft.scope_type !== "global" && <label>
              <span>Scope</span>
              <select value={draft.scope_id ?? ""} onChange={(event) => changeTarget({ scope_id: event.target.value || null })}>
                <option value="">Choose {draft.scope_type}</option>
                {availableScopeOptions.map((option) => (
                  <option key={option.scopeId} value={option.scopeId ?? ""}>{option.label}</option>
                ))}
              </select>
            </label>}
          </div>
        )}
        <MeasurementPicker choices={choices} id={normalizeRuleMeasurementId(draft.measurement_id)}
          select={measurement_id => changeTarget({ measurement_id })} />
      </div>
      <div className="rsd-hint">
        {offline ? <strong role="status">Hub offline. Reconnect to check measurements and save changes.</strong>
          : checking ? <p role="status">Checking Applied Config measurements…</p>
          : inventory.isError && scopeValid && <p role="alert">Measurements unavailable. <button className="ng-btn" type="button" onClick={() => void inventory.refetch()}>Retry</button></p>}
        {confirmed && confirmed.unknown_config_node_count > 0 && <strong>Some applied configurations are unavailable.</strong>}
        {selected && <p>Recorded on {selected.sources.join(", ")}.</p>}
        <p>Applies to every matching channel in this scope. Changing scope or measurement clears limits.</p>
        {!checking && measurementValid && !selected?.unit && <strong>{selected?.conflict
          ? "Conflicting measurements. Check the unit before entering limits."
          : "Unit unavailable. Check the unit before entering limits."}</strong>}
      </div>
      <div className="rsd-condition">
        <label>
          <span>Condition</span>
          <select value={draft.operator} onChange={(event) => setOperator(event.target.value as AlertOperator)}>
            {OPERATORS.map((operator) => <option key={operator.value} value={operator.value}>{operator.label}</option>)}
          </select>
        </label>
        {range ? <>
          <label>
            <span>Min{suffix}</span>
            <input type="number" value={draft.threshold_min ?? ""}
              onChange={(event) => setDraft({ ...draft, threshold_min: numericInput(event.target.value) })} />
          </label>
          <label>
            <span>Max{suffix}</span>
            <input type="number" value={draft.threshold_max ?? ""}
              onChange={(event) => setDraft({ ...draft, threshold_max: numericInput(event.target.value) })} />
          </label>
        </> : <label>
          <span>Value{suffix}</span>
          <input type="number" value={draft.threshold_value ?? ""}
            onChange={(event) => setDraft({ ...draft, threshold_value: numericInput(event.target.value) })} />
        </label>}
      </div>
      <fieldset className="rsd-severities">
        <legend>Severity</legend>
        {SEVERITIES.map((severity) => (
          <button type="button" key={severity.value}
            aria-pressed={draft.severity === severity.value}
            className={draft.severity === severity.value ? "rsd-severity-choice--active" : ""}
            onClick={() => setDraft({ ...draft, severity: severity.value })}>
            <span className={`rsd-severity rsd-severity--${severityClass(severity.value)}`} />
            {severityLabel(severity.value)}
          </button>
        ))}
        <p>{SEVERITIES.find((severity) => severity.value === draft.severity)?.hint}</p>
      </fieldset>
      {completePreviewInput && !offline && <ImpactPreview state={checking ? "pending" : previewState} query={preview} />}
      <label><span>Name</span><input value={draft.name} placeholder={suggestion} onChange={(event) => setDraft({ ...draft, name: event.target.value })} /><small>Your words appear on alert cards; leave empty to use the derived condition.</small></label>
      <div className="rsd-advanced-key">
        <button className="rsd-advanced-toggle" type="button" aria-expanded={advanced}
          onClick={() => setAdvanced(!advanced)}>
          {advanced ? <ChevronDown size={15} /> : <ChevronRight size={15} />} Advanced
        </button>
        {advanced && <label>
          <span>Exact measurement ID</span>
          <input maxLength={100} value={draft.measurement_id}
            onChange={event => changeTarget({ measurement_id: event.target.value })} />
          <small>Matched exactly against Applied Config.</small>
        </label>}
      </div>
      {advanced && <div className="rsd-advanced"><label className="rsd-check"><input type="checkbox" checked={draft.notify} onChange={(event) => setDraft({ ...draft, notify: event.target.checked })} />Send a notification when this fires</label><label className="rsd-check"><input type="checkbox" checked={draft.enabled} onChange={(event) => setDraft({ ...draft, enabled: event.target.checked })} />Enabled</label><label><span>Cooldown seconds</span><input type="number" min="1" value={draft.cooldown_seconds ?? ""} onChange={(event) => setDraft({ ...draft, cooldown_seconds: numericInput(event.target.value) })} /></label></div>}
      {errorMessage && <div className="rsd-error" role="alert"
        ref={errorMessage === CONDITION_CONFLICT ? showConflict : undefined}>{errorMessage}</div>}
    </div>
    <footer className="rsd-foot"><button className="ng-btn ng-btn--ghost" type="button" onClick={onCancel}>Cancel</button><button className="ng-btn ng-btn--primary" type="button" disabled={!valid || saving || offline || checking} onClick={() => onSave(draft, initial)}>{saving ? "Saving…" : initial ? "Save rule" : "Create rule"}</button></footer>
  </>;
}

/**
 * One stable live region whose content swaps, so a settled reach is announced
 * reliably. `aria-busy` covers the pending phase without narrating every
 * keystroke, and no counts are shown until the result belongs to the current
 * input.
 */
function ImpactPreview({ state, query }: {
  state: PreviewDisplayState;
  query: ReturnType<typeof useRuleImpactPreview>;
}) {
  const result = state === "ready" ? query.data : undefined;
  const copy = result ? impactCopy(result) : null;
  const warning = state === "error" || (result?.unknown_config_node_count ?? 0) > 0;
  return (
    <div className={`rsd-impact ${warning ? "rsd-impact--warning" : ""}`} aria-live="polite" aria-busy={state === "pending"}>
      {state === "pending" && <strong>Checking Applied Config reach…</strong>}
      {state === "error" && <><p>Could not check Applied Config reach.</p><button className="ng-btn ng-btn--ghost" type="button" onClick={() => void query.refetch()}>Retry preview</button></>}
      {copy && <><strong>{copy.matched}</strong>{copy.unknown && <p><AlertTriangle size={14} aria-hidden="true" />{copy.unknown}</p>}</>}
    </div>
  );
}

function ScopeLink({ rule, nodes }: { rule: AlertRule; nodes: NodeListItem[] }) {
  if (rule.scope_type === "global") return <span>Everywhere</span>;
  const systemGardenId = rule.scope_type === "system"
    ? nodes.find((node) => node.system_id === rule.scope_id)?.garden_id
    : null;
  const target = rule.scope_type === "node" ? `/nodes/${rule.scope_id}` : rule.scope_type === "garden" ? `/gardens/${rule.scope_id}` : systemGardenId ? `/gardens/${systemGardenId}` : null;
  const label = rule.scope_name ?? rule.scope_type;
  return target ? <Link to={target}>in {label}</Link> : <span>in {label}</span>;
}

/**
 * Initial focus, Escape and Tab trap for the dialog.
 *
 * `viewKey` changes when the dialog swaps between rule list and editor. That
 * unmounts the control the user was on, so focus has to be re-seated inside
 * the dialog — otherwise Tab would resume from `<body>` and walk out of the
 * modal. Focus return to the trigger stays a mount-only concern so a view
 * switch never yanks focus back behind the dialog.
 */
function useDialogFocus(
  dialogRef: RefObject<HTMLDivElement | null>,
  onClose: () => void,
  viewKey: string,
  returnFocusRef?: RefObject<HTMLElement | null>,
) {
  useEffect(() => {
    const returnFocusTarget = returnFocusRef?.current;
    return () => returnFocusTarget?.focus();
  }, [returnFocusRef]);

  const close = useEffectEvent(onClose);
  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    const focusables = () => [...dialog.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR)];
    focusables()[0]?.focus();
    function handleKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") {
        event.preventDefault();
        close();
        return;
      }
      if (event.key !== "Tab") return;
      const focusable = focusables();
      const target = nextTrapTarget(
        focusable.length,
        focusable.indexOf(document.activeElement as HTMLElement),
        event.shiftKey,
      );
      if (target === null) return;
      event.preventDefault();
      focusable[target].focus();
    }
    document.addEventListener("keydown", handleKeyDown);
    return () => document.removeEventListener("keydown", handleKeyDown);
  }, [dialogRef, viewKey]);
}

/** Trailing-edge debounce for a value that drives a network request. */
function useDebouncedValue<T>(value: T, delayMs: number): T {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setDebounced(value), delayMs);
    return () => clearTimeout(timer);
  }, [value, delayMs]);
  return debounced;
}

function sortRules(rules: AlertRule[]) {
  return [...rules].sort((a, b) => SCOPE_ORDER[a.scope_type] - SCOPE_ORDER[b.scope_type] || a.name.localeCompare(b.name));
}
function groupRules(rules: AlertRule[]) {
  const groups = new Map<string, { key: string; name: string; scopeType: AlertScopeType; rules: AlertRule[] }>();
  for (const rule of rules) {
    const key = `${rule.scope_type}:${rule.scope_id ?? ""}`;
    if (!groups.has(key)) groups.set(key, { key, name: rule.scope_type === "global" ? "Everywhere" : rule.scope_name ?? `Unknown ${rule.scope_type}`, scopeType: rule.scope_type, rules: [] });
    groups.get(key)!.rules.push(rule);
  }
  return [...groups.values()];
}
function isRangeOperator(operator: AlertOperator) { return operator === "outside_range" || operator === "inside_range"; }
function ruleName(rule: Pick<RuleDraft, "measurement_id" | "operator" | "threshold_value" | "threshold_min" | "threshold_max">) {
  const operator = OPERATORS.find((item) => item.value === rule.operator);
  if (!operator) return rule.measurement_id || "New rule";
  return operator.range ? `${rule.measurement_id} ${operator.label.replace(" range", "")} ${displayNumber(rule.threshold_min)}–${displayNumber(rule.threshold_max)}` : `${rule.measurement_id} ${operator.label} ${displayNumber(rule.threshold_value)}`;
}
function ruleSentence(rule: AlertRule) {
  const operator = OPERATORS.find((item) => item.value === rule.operator);
  return operator?.range ? `${operator.label} ${displayNumber(rule.threshold_min)}–${displayNumber(rule.threshold_max)}` : `${operator?.label ?? rule.operator} ${displayNumber(rule.threshold_value)}`;
}
function severityClass(severity: AlertSeverity) { return severity === "critical" || severity === "error" ? "danger" : severity; }
function numericInput(value: string): number | "" { return value === "" ? "" : Number(value); }
function numberOrNull(value: number | "" | null): number | null { return value === "" || value == null ? null : value; }
function isNumber(value: number | "" | null): value is number { return typeof value === "number" && Number.isFinite(value); }
function displayNumber(value: number | "" | null) { return value === "" || value == null ? "?" : String(value); }
function plural(count: number, singular: string) { return count === 1 ? singular : `${singular}s`; }
