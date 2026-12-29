import type { ComponentPropsWithoutRef } from "react";
import { Check } from "lucide-react";
import { useId, useLayoutEffect, useRef } from "react";
import type { ReferenceInputSpec, ReferencePointSpec } from "./interpretationModel";
import { referenceOptions } from "./livingModel";

/** The P3 measurement tile's primary action, independent of hardware resolution. */
function TileToggle({ selected, children, ...button }: ComponentPropsWithoutRef<"button"> & { selected: boolean }) {
  return <button type="button" className="ip-mtile__toggle" aria-pressed={selected} {...button}>
    {children}
    <TileCheck selected={selected} />
  </button>;
}

function TileCheck({ selected }: { selected: boolean }) {
  return <span className="ip-mtile__check" aria-hidden="true">{selected && <Check />}</span>;
}


export type ReferenceChoice = { kind: "preset" | "custom"; input: string } | null;

type Props = {
  point: ReferencePointSpec;
  spec: ReferenceInputSpec | null;
  prompt: string;
  placeholder: string;
  choice: ReferenceChoice;
  used?: number;
  onChange: (choice: ReferenceChoice) => void;
  error?: string;
  busy: boolean;
};

function CustomEntry({ spec, placeholder, choice, onChange, errorId }: Pick<Props,
  "placeholder" | "choice" | "onChange"> & { spec: ReferenceInputSpec; errorId?: string }) {
  const input = useRef<HTMLInputElement>(null);
  // Only mounted by explicit selection. Signal updates must never move focus.
  useLayoutEffect(() => { input.current?.focus({ preventScroll: true }); }, []);
  return <label className="ip-ip__entry">
    <span className="ngds-sr-only">{spec.label}</span>
    <input ref={input} inputMode="decimal" autoComplete="off" spellCheck={false}
      aria-describedby={errorId} aria-invalid={!!errorId} placeholder={placeholder}
      value={choice?.input ?? ""} onChange={e => onChange({ kind: "custom", input: e.target.value })} />
    <span aria-hidden="true">{spec.displayUnit}</span>
    <TileCheck selected />
  </label>;
}

/** One selection owns the submitted string. A typed value stays editable
 * even when numerically equal to one of the recipe shortcuts. */
export function ReferenceInput({ point, spec, prompt, placeholder, choice, used, onChange, error, busy }: Props) {
  const id = useId();
  if (point.fixedValue !== null) return <p>{point.fixedValueLabel ?? point.fixedValue}</p>;
  if (!spec) return null;
  const custom = choice?.kind === "custom";
  return <section className="ip-ip__options" aria-labelledby={id} inert={busy}>
    <h2 id={id}>{prompt}</h2>
    <ul className="ip-mgrid">
      {referenceOptions(spec).map(({ value, label }, index) => {
        const selected = choice?.kind === "preset" && choice.input === value;
        const disabled = used === spec.presets[index];
        return <li key={value} className="ip-mtile" data-selected={selected || undefined}>
          <TileToggle selected={selected} disabled={disabled} onClick={() => onChange({ kind: "preset", input: value })}>
            <strong>{label}</strong>
            <span>{spec.displayUnit}{disabled && " · Used"}</span>
          </TileToggle>
        </li>;
      })}
      {spec.allowCustom && <li className="ip-mtile" data-selected={custom || undefined}>
        {custom
          ? <CustomEntry spec={spec} choice={choice} onChange={onChange} placeholder={placeholder}
              errorId={error ? id + "-error" : undefined} />
          : <TileToggle selected={false} onClick={() => onChange({ kind: "custom", input: "" })}>
              <strong className="ip-ip__custom">Custom</strong>
            </TileToggle>}
      </li>}
    </ul>
    {error && <p id={id + "-error"} role="alert">{error}</p>}
  </section>;
}
