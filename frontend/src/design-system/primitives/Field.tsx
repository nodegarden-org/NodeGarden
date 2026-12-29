import {
  useId,
  type InputHTMLAttributes,
  type ReactNode,
  type SelectHTMLAttributes,
  type TextareaHTMLAttributes,
} from "react";
import "./primitives.css";

type FieldFrameProps = {
  label: string;
  helper?: ReactNode;
  /** Validation message; its presence marks the control invalid. */
  error?: string;
};

/**
 * Label, helper and validation wiring shared by every field (DS-P02).
 * The control receives `aria-describedby` and `aria-invalid`; the value is
 * owned by the caller, so a failed save never clears what the user typed.
 */
function useFieldIds(helper: ReactNode, error: string | undefined, extra?: string) {
  const id = useId();
  const helperId = helper ? `${id}-helper` : undefined;
  const errorId = error ? `${id}-error` : undefined;
  const describedBy = [helperId, extra, errorId].filter(Boolean).join(" ") || undefined;
  return { id, helperId, errorId, describedBy };
}

function FieldFrame({
  id,
  label,
  helper,
  helperId,
  error,
  errorId,
  children,
}: FieldFrameProps & { id: string; helperId?: string; errorId?: string; children: ReactNode }) {
  return (
    <div className="ngds-field">
      <label className="ngds-field__label" htmlFor={id}>{label}</label>
      {children}
      {helper && <p className="ngds-helper" id={helperId}>{helper}</p>}
      {error && <p className="ngds-field__error" id={errorId} role="alert">{error}</p>}
    </div>
  );
}

type InputProps = Omit<InputHTMLAttributes<HTMLInputElement>, "className" | "id" | "type">;

export function TextField({ label, helper, error, ...rest }: FieldFrameProps & InputProps) {
  const ids = useFieldIds(helper, error);
  return (
    <FieldFrame {...{ label, helper, error }} {...ids}>
      <input
        {...rest}
        id={ids.id}
        type="text"
        className="ngds-input"
        aria-invalid={error ? true : undefined}
        aria-describedby={ids.describedBy}
      />
    </FieldFrame>
  );
}

/**
 * Numeric entry with a visible unit. The unit is part of the accessible
 * description, so "6.5" is never announced without "pH" or "mS/cm".
 */
export function NumberField({
  label,
  helper,
  error,
  unit,
  ...rest
}: FieldFrameProps & InputProps & { unit?: string }) {
  const unitId = useId();
  const ids = useFieldIds(helper, error, unit ? unitId : undefined);
  return (
    <FieldFrame {...{ label, helper, error }} {...ids}>
      <span className="ngds-input-unit">
        <input
          {...rest}
          id={ids.id}
          type="number"
          inputMode="decimal"
          className="ngds-input"
          aria-invalid={error ? true : undefined}
          aria-describedby={ids.describedBy}
        />
        {unit && <span className="ngds-input-unit__unit" id={unitId}>{unit}</span>}
      </span>
    </FieldFrame>
  );
}

export function TextAreaField({
  label,
  helper,
  error,
  ...rest
}: FieldFrameProps & Omit<TextareaHTMLAttributes<HTMLTextAreaElement>, "className" | "id">) {
  const ids = useFieldIds(helper, error);
  return (
    <FieldFrame {...{ label, helper, error }} {...ids}>
      <textarea
        {...rest}
        id={ids.id}
        className="ngds-textarea"
        aria-invalid={error ? true : undefined}
        aria-describedby={ids.describedBy}
      />
    </FieldFrame>
  );
}

export type SelectOption = { value: string; label: string; disabled?: boolean };

/** Native select for known lists (DS-P02, A4.2 standard-path choice). */
export function SelectField({
  label,
  helper,
  error,
  options,
  ...rest
}: FieldFrameProps
  & Omit<SelectHTMLAttributes<HTMLSelectElement>, "className" | "id" | "children">
  & { options: readonly SelectOption[] }) {
  const ids = useFieldIds(helper, error);
  return (
    <FieldFrame {...{ label, helper, error }} {...ids}>
      <select
        {...rest}
        id={ids.id}
        className="ngds-select"
        aria-invalid={error ? true : undefined}
        aria-describedby={ids.describedBy}
      >
        {options.map((option) => (
          <option key={option.value} value={option.value} disabled={option.disabled}>
            {option.label}
          </option>
        ))}
      </select>
    </FieldFrame>
  );
}
