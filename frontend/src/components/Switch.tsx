import "./Switch.css";

type SwitchProps = {
  checked: boolean;
  onChange: (next: boolean) => void;
  /** Accessible name — carries the identity of what is being switched. */
  label: string;
  describedBy?: string;
  disabled?: boolean;
  /** Visible text beside the track: "On", "Off", "Saving…". */
  stateText?: string;
};

/**
 * A boolean that commits when you flip it.
 *
 * Real switch semantics (`role="switch"` + `aria-checked`) rather than a
 * checkbox: assistive technology announces on/off, not checked/unchecked, and
 * the difference matters where the two gates on this page — global mute and
 * per-channel enable — must never read as the same control.
 */
export function Switch({
  checked,
  onChange,
  label,
  describedBy,
  disabled = false,
  stateText,
}: SwitchProps) {
  return (
    <span className="ng-switch">
      <button
        type="button"
        role="switch"
        aria-checked={checked}
        aria-label={label}
        aria-describedby={describedBy}
        disabled={disabled}
        className="ng-switch__control"
        onClick={() => onChange(!checked)}
      >
        <span className="ng-switch__track" aria-hidden="true">
          <span className="ng-switch__thumb" />
        </span>
      </button>
      {stateText && <span className="ng-switch__state" aria-hidden="true">{stateText}</span>}
    </span>
  );
}
