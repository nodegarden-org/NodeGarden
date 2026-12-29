import { useRef, useState, useSyncExternalStore } from "react";
import { ArrowRight, ChevronDown } from "lucide-react";
import { Button, ConfirmDialog, SelectField, TextField } from "../../../src/design-system";
import {
  CUSTOM_OPTION, fieldReducer, initialFieldState, type EditableDefinition, type FieldEvent,
} from "../../../src/features/settings/settingsFieldModel";
import {
  formatNumberSettingValue, isSupportedValue, numberOptions, retentionConfirmation, unsupportedValueNotice,
} from "../../../src/features/settings/settingsModel";
import type { SettingsHub } from "../settingsHub";
import "./mediaSettings.css";

type Props = { hub: SettingsHub; offline: boolean };

function labelFor(def: EditableDefinition, value: number | string) {
  return def.kind === "number" ? formatNumberSettingValue(def, Number(value))
    : def.choices.find(c => c.value === value)?.label.replace(" — ", " · ") ?? String(value);
}

export function Setting({ hub, offline, definition }: Props & { definition: EditableDefinition }) {
  const key = definition.key;
  const { value, outcome, message } = useSyncExternalStore(hub.subscribe, hub.read, hub.read)[key];
  const [draft, setDraft] = useState(initialFieldState);
  const row = useRef<HTMLDivElement>(null);
  const context = { definition, storedValue: value };
  const pending = outcome === "saving" || outcome === "reading";
  const locked = offline || pending || outcome === "unknown";
  const supported = isSupportedValue(definition, value);
  const options = definition.kind === "number" ? [
    ...numberOptions(definition, value).map(item => ({value: String(item.value), label: item.label})),
    ...(definition.allowCustom ? [{value: CUSTOM_OPTION, label: "Custom…"}] : []),
  ] : definition.choices.map(item => ({value: item.value, label: labelFor(definition, item.value)}));
  const confirmation = draft.confirm && retentionConfirmation(key, Number(value), draft.confirm.nextValue);
  function dispatch(event: FieldEvent) {
    if (locked && event.type !== "cancel") return;
    let result = fieldReducer(draft, event, context);
    if (event.type === "select" && event.value !== CUSTOM_OPTION) {
      result = fieldReducer(result.state, { type: "submit" }, context);
    }
    if (result.effect) {
      void hub.patch(key, result.effect.value, event.type === "confirm" ? value : undefined);
      setDraft(initialFieldState);
    } else setDraft(result.state);
    if (event.type === "cancel" || (event.type === "submit" && !result.state.custom.open)) {
      row.current?.querySelector("select")?.focus({preventScroll:true});
    }
  }
  const editing = draft.custom.open || !!confirmation;
  return <div ref={row} className="ms-field">
    <div className="ms-choice">
      <SelectField label={definition.label} disabled={locked}
        value={offline ? String(value) : draft.custom.open ? CUSTOM_OPTION : String(draft.draft ?? value)}
        options={supported ? options : [{ value:String(value), label:String(value)+" · Legacy", disabled:true },...options]}
        onChange={e => dispatch({ type:"select", value:e.target.value })} />
      <ChevronDown aria-hidden="true" />
    </div>
    {!supported && <p className="ngds-helper">{unsupportedValueNotice(definition,value)}</p>}
    {draft.custom.open && definition.kind === "number" && <form onSubmit={e => {
      e.preventDefault();
      dispatch({type:"submit"});
    }}>
      <TextField autoFocus label={"Custom " + definition.unit} inputMode="numeric" disabled={locked}
        value={draft.custom.text} error={draft.validation ?? undefined}
        helper={"Stored · " + labelFor(definition,value) + " · Range " + definition.min + "–" + definition.max}
        onChange={e => dispatch({type:"custom-input", text:e.target.value})} />
      <div className="ms-buttons">
        <Button type="button" variant="ghost" onClick={() => dispatch({type:"cancel"})}>Cancel</Button>
        <Button type="submit" variant="primary" disabled={locked}>Save</Button>
      </div>
    </form>}
    {confirmation && !offline && <ConfirmDialog destructive title={confirmation.title} confirmLabel={confirmation.confirmLabel}
      onCancel={() => dispatch({type:"cancel"})}
      onConfirm={() => dispatch({type:"confirm"})}>
      <div className="ms-diff">
        <span>Current<strong>{value} days</strong></span><ArrowRight aria-hidden="true"/>
        <span>New<strong>{draft.confirm?.nextValue} days</strong></span>
      </div>
      <p>{confirmation.consequence}</p>
      <p className="ngds-helper">The hub runs cleanup about once a day.</p>
    </ConfirmDialog>}
    {!editing && outcome !== "idle" && <div className="ms-result" role={outcome === "error" ? "alert" : "status"}>
      {pending && (outcome === "saving" ? "Saving…" : "Checking stored value…")}
      {outcome === "saved" && !offline && <strong>Stored · {labelFor(definition,value)}</strong>}
      {message && <p>{message}</p>}
      {outcome === "unknown" && !offline &&
        <button className="ref-sectionaction" type="button" onClick={() => hub.refetch(key)}>Check stored value</button>}
    </div>}
  </div>;
}
