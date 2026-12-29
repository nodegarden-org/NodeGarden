import { useEffect, useId, useRef, useState } from "react";
import { Copy } from "lucide-react";
import "./JsonEvidence.css";

/**
 * Read-only view of a canonical API payload.
 *
 * It formats and copies; it never edits, and it never invents a field. Callers
 * pass exactly the resource they already loaded, so what is shown here is the
 * same evidence the rest of the UI reasons about.
 */
export function JsonEvidence({
  label,
  value,
  description,
}: {
  label: string;
  value: unknown;
  description?: string;
}) {
  const regionId = useId();
  const [status, setStatus] = useState("");
  const resetTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const text = format(value);

  useEffect(() => () => {
    if (resetTimer.current) clearTimeout(resetTimer.current);
  }, []);

  async function copy() {
    if (resetTimer.current) clearTimeout(resetTimer.current);
    try {
      await navigator.clipboard.writeText(text);
      setStatus(`${label} copied to the clipboard.`);
    } catch {
      setStatus(`${label} could not be copied. Select the text to copy it manually.`);
    }
    resetTimer.current = setTimeout(() => setStatus(""), 4000);
  }

  return (
    <div className="ng-json">
      <div className="ng-json-head">
        <div>
          <strong>{label}</strong>
          {description && <p>{description}</p>}
        </div>
        <button type="button" onClick={copy} aria-describedby={regionId}>
          <Copy size={14} aria-hidden="true" /> Copy {label}
        </button>
      </div>
      {/* tabIndex makes the scroll container reachable by keyboard. */}
      <pre className="ng-json-body" tabIndex={0} aria-label={label}>{text}</pre>
      <p className="ng-json-status" id={regionId} role="status">{status}</p>
    </div>
  );
}

function format(value: unknown): string {
  if (value === undefined) return "";
  try {
    return JSON.stringify(value, null, 2);
  } catch {
    return String(value);
  }
}
