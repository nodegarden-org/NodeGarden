import { useId, type InputHTMLAttributes, type ReactNode } from "react";
import { Check } from "lucide-react";
import { Switch } from "../../components/Switch";
import "./primitives.css";

/** Choice or confirmation (DS-P02). Not a verification of anything physical. */
export function Checkbox({
  label,
  ...rest
}: Omit<InputHTMLAttributes<HTMLInputElement>, "type" | "className"> & { label: ReactNode }) {
  return (
    <label className="ngds-choice">
      <input {...rest} type="checkbox" />
      <span>{label}</span>
    </label>
  );
}

export type ChoiceOption = { value: string; label: ReactNode; description?: ReactNode };

/** Small exclusive choice; native radios keep arrow-key behaviour. */
export function RadioGroup({
  legend,
  name,
  options,
  value,
  onChange,
}: {
  legend: ReactNode;
  name: string;
  options: readonly ChoiceOption[];
  value: string;
  onChange: (value: string) => void;
}) {
  return (
    <fieldset className="ngds-fieldset">
      <legend className="ngds-legend">{legend}</legend>
      {options.map((option) => (
        <label key={option.value} className="ngds-choice">
          <input
            type="radio"
            name={name}
            value={option.value}
            checked={value === option.value}
            onChange={() => onChange(option.value)}
          />
          <span className="ngds-choice__text">
            <span>{option.label}</span>
            {option.description && <span className="ngds-helper">{option.description}</span>}
          </span>
        </label>
      ))}
    </fieldset>
  );
}

/**
 * Choice with explanatory content (DS-P02). Selected is an interaction
 * state shown with the selection role, never a healthy-device verdict.
 */
export function SelectionCardGroup({
  immediate = false,
  legend,
  name,
  options,
  value,
  onChange,
}: {
  legend: ReactNode;
  name: string;
  options: readonly ChoiceOption[];
  value: string;
  onChange: (value: string) => void;
  /** For choices that save or close immediately. Tab moves without committing. */
  immediate?: boolean;
}) {
  return (
    <fieldset className="ngds-fieldset">
      <legend className="ngds-legend">{legend}</legend>
      {options.map((option) => immediate ? (
        <button
          type="button"
          key={option.value}
          className="ngds-selection-card"
          aria-pressed={value === option.value}
          onClick={() => onChange(option.value)}
        >
          <span className="ngds-selection-card__title">{option.label}</span>
          {option.description && <span className="ngds-helper">{option.description}</span>}
          {value === option.value && <Check className="ngds-icon" aria-hidden="true" />}
        </button>
      ) : (
        <label key={option.value} className="ngds-selection-card">
          <span className="ngds-selection-card__text">
            <span className="ngds-selection-card__title">{option.label}</span>
            {option.description && <span className="ngds-helper">{option.description}</span>}
          </span>
          <input
            type="radio"
            name={name}
            value={option.value}
            checked={value === option.value}
            onChange={() => onChange(option.value)}
          />
        </label>
      ))}
    </fieldset>
  );
}

/**
 * Immediate boolean setting. Reuses the existing shared Switch unchanged
 * (`role="switch"`, `aria-checked`, accessible name) and only lays it out
 * with its label and description. A switch never confirms wiring.
 */
export function SwitchField({
  label,
  description,
  checked,
  onChange,
  disabled,
  stateText,
}: {
  label: string;
  description?: ReactNode;
  checked: boolean;
  onChange: (next: boolean) => void;
  disabled?: boolean;
  /** Visible state, e.g. "On", "Off" or "Saving…". */
  stateText?: string;
}) {
  const descriptionId = useId();
  return (
    <div className="ngds-switch-row">
      <div className="ngds-switch-row__text">
        <span className="ngds-switch-row__label" aria-hidden="true">{label}</span>
        {description && <p className="ngds-helper" id={descriptionId}>{description}</p>}
      </div>
      <Switch
        checked={checked}
        onChange={onChange}
        label={label}
        describedBy={description ? descriptionId : undefined}
        disabled={disabled}
        stateText={stateText ?? (checked ? "On" : "Off")}
      />
    </div>
  );
}
