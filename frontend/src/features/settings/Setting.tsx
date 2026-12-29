import { useRef, useState } from "react";
import { ArrowRight, ChevronDown } from "lucide-react";
import { Button } from "../../design-system/primitives/Button";
import { ConfirmDialog } from "../../design-system/primitives/Dialog";
import { SelectField, TextField } from "../../design-system/primitives/Field";
import {
  CUSTOM_OPTION, fieldReducer, initialFieldState, type EditableDefinition, type FieldEvent,
} from "./settingsFieldModel";
import {
  constraintSentence, formatNumberSettingValue, isSupportedValue, numberOptions,
  retentionConfirmation, unsupportedValueNotice,
} from "./settingsModel";
import type { SettingFields } from "./useSettingFields";
import "./mediaSettings.css";

type Props = { fields: SettingFields };

export function SettingsStatus({ fields }: Props) {
  if (fields.offline) return <p role="status">Hub disconnected. {fields.hasData
    ? "Showing last known settings." : "Settings are unavailable."}</p>;
  if (fields.unavailable) return <p role="alert">
    {fields.hasData ? "Showing last known settings." : "Settings are unavailable."}
    <button className="nc-sectionaction" type="button" onClick={() => fields.retry()}>Refresh settings</button>
  </p>;
  if (fields.loading) return <p role="status">Loading settings…</p>;
  return null;
}

function labelFor(def: EditableDefinition, value: number | string | boolean) {
  return def.kind === "number" && typeof value === "number" ? formatNumberSettingValue(def, value)
    : def.kind === "choice" ? def.choices.find(c => c.value === value)?.label.replace(" — ", " · ") ?? String(value)
    : String(value);
}

export function Setting({ fields, definition }: Props & { definition: EditableDefinition }) {
  const key = definition.key;
  const { current, pending, kind, target, warning } = fields.field(key);
  const [draft, setDraft] = useState(initialFieldState);
  const row = useRef<HTMLDivElement>(null);
  if (draft.confirm && (draft.confirm.from !== current?.value || fields.locked)) {
    // Closing a dialog must retire the exact decision, even if the same
    // value later reappears when the connection comes back.
    setDraft({ ...initialFieldState, validation: "Check the stored period and choose again." });
  }

  if (!current) return fields.hasData ? <p>{definition.label} · Unavailable</p> : null;

  const { value } = current;
  const context = { definition, storedValue: value };
  const needsRead = kind === "unknown" || kind === "conflict";
  const locked = fields.locked || pending || needsRead;
  const supported = !current.unsupported_value && isSupportedValue(definition, value);
  const options = definition.kind === "number" ? [
    ...numberOptions(definition, value).map(item => ({ value: String(item.value), label: item.label })),
    ...(definition.allowCustom ? [{ value: CUSTOM_OPTION, label: "Custom…" }] : []),
  ] : definition.choices.map(item => ({ value: item.value, label: labelFor(definition, item.value) }));
  const confirmation = draft.confirm && retentionConfirmation(key, draft.confirm.from, draft.confirm.nextValue);
  function returnFocus() {
    requestAnimationFrame(() => {
      const field = row.current;
      if (field && document.activeElement === document.body) {
        field.querySelector<HTMLElement>("select:enabled, .ms-result button")?.focus({ preventScroll: true });
      }
    });
  }

  function dispatch(event: FieldEvent) {
    if (!current || (locked && event.type !== "cancel")) return;
    let result = fieldReducer(draft, event, context);
    if (event.type === "select" && event.value !== CUSTOM_OPTION) {
      result = fieldReducer(result.state, { type: "submit" }, context);
    }
    setDraft(result.state);
    if (result.effect) {
      const confirmation = event.type === "confirm" && draft.confirm
        ? { from: draft.confirm.from, to: draft.confirm.nextValue } : undefined;
      void fields.run(current, { value: result.effect.value, confirmation }).then(outcome => {
        const failed = outcome && ["rejected", "changed", "unavailable", "conflict"].includes(outcome.kind);
        if (failed && result.state.custom.open) {
          setDraft(fieldReducer(result.state, { type: "save-failed", message: "Check the stored value." }, context).state);
        } else if (outcome?.kind === "confirmed") {
          setDraft(fieldReducer(result.state, { type: "save-succeeded", warning: outcome.warning ?? null }, context).state);
        } else {
          setDraft(initialFieldState);
        }
        returnFocus();
      });
    } else if (event.type === "cancel" || (event.type === "submit" && !result.state.custom.open)) {
      row.current?.querySelector("select")?.focus({ preventScroll: true });
    }
  }

  const editing = !pending && kind !== "conflict" && draft.custom.open;
  const failed = kind === "rejected" || kind === "unavailable" || kind === "invalid" || kind === "confirm";
  return <div ref={row} className="ms-field">
    <div className="ms-choice">
      <SelectField label={definition.label} disabled={locked}
        value={fields.offline ? String(value) : editing ? CUSTOM_OPTION : String(confirmation ? draft.draft : value)}
        options={supported ? options : [
          { value: String(value), label: String(value) + " · Legacy", disabled: true },
          ...options.filter(option => option.value !== String(value)),
        ]}
        onChange={e => dispatch({ type: "select", value: e.target.value })} />
      <ChevronDown aria-hidden="true" />
    </div>
    {!supported && <p className="ngds-helper">{unsupportedValueNotice(definition, value)}</p>}
    {!editing && draft.validation && <p role="alert">{draft.validation}</p>}
    {editing && definition.kind === "number" && <form onSubmit={e => {
      e.preventDefault();
      dispatch({ type: "submit" });
    }}>
      <TextField autoFocus={draft.status.kind !== "error"} label={"Custom " + definition.unit} inputMode="numeric" disabled={locked}
        value={draft.custom.text} error={draft.validation ?? undefined}
        helper={"Stored · " + labelFor(definition, value) + " · Range " + definition.min + "–" + definition.max}
        onChange={e => dispatch({ type: "custom-input", text: e.target.value })} />
      <div className="ms-buttons">
        <Button type="button" variant="ghost" onClick={() => dispatch({ type: "cancel" })}>Cancel</Button>
        <Button type="submit" variant="primary" disabled={locked}>Save</Button>
      </div>
    </form>}
    {confirmation && <ConfirmDialog destructive title={confirmation.title} confirmLabel={confirmation.confirmLabel}
      description={confirmation.summary + " " + confirmation.consequence}
      onCancel={() => dispatch({ type: "cancel" })}
      onConfirm={() => dispatch({ type: "confirm" })}>
      <div className="ms-diff">
        <span>Current<strong>{value} days</strong></span><ArrowRight aria-hidden="true" />
        <span>New<strong>{draft.confirm?.nextValue} days</strong></span>
      </div>
      <p>{confirmation.consequence}</p>
      <p className="ngds-helper">The hub runs cleanup about once a day.</p>
    </ConfirmDialog>}
    {!confirmation && (!editing || draft.status.kind === "error") && kind && kind !== "unchanged" &&
      <div className="ms-result" role={failed || needsRead ? "alert" : "status"}>
        {pending && (kind === "saving" ? "Saving…" : "Checking stored value…")}
        {kind === "confirmed" && !fields.locked && <strong>Stored · {labelFor(definition, value)}</strong>}
        {kind === "observed" && <p>The hub reports {labelFor(definition, value)}. This doesn’t confirm who saved it.</p>}
        {kind === "changed" && target !== undefined && <p>The hub reports {labelFor(definition, value)}. Your choice · {labelFor(definition, target)}. Check before changing it again.</p>}
        {(kind === "rejected" || kind === "invalid") && <p>The hub rejected this value. {definition.kind === "number"
          ? constraintSentence(definition) : "Choose a supported size."}</p>}
        {(kind === "unavailable" || kind === "confirm") && <p>Couldn’t verify the current period. Nothing sent. Check before choosing again.</p>}
        {warning && <p>{warning}</p>}
        {needsRead && <>
          <p>{kind === "conflict"
            ? "The stored period changed. Nothing saved. Check the hub before choosing again."
            : "Save outcome unknown. Check the hub before changing this setting again."}</p>
          {!fields.offline && <button className="nc-sectionaction" type="button"
            onClick={() => void fields.run(current).then(returnFocus)}>Check stored value</button>}
        </>}
      </div>}
  </div>;
}
