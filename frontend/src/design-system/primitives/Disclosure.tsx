import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { Info } from "lucide-react";
import "./primitives.css";

/** Optional detail, disclosed inline by click, touch or keyboard (DS-P03). */
export function Disclosure({
  summary,
  defaultOpen = false,
  lazy = false,
  children,
}: {
  summary: ReactNode;
  defaultOpen?: boolean;
  /** Delay large evidence tables until the disclosure opens. */
  lazy?: boolean;
  children: ReactNode | (() => ReactNode);
}) {
  const [open, setOpen] = useState(defaultOpen);
  return (
    <details className="ngds-disclosure" open={defaultOpen || undefined} onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary>{summary}</summary>
      <div className="ngds-disclosure__body">
        {(!lazy || open) && (typeof children === "function" ? children() : children)}
      </div>
    </details>
  );
}

/**
 * Short contextual help (toggletip). Opens on activation, never on hover
 * alone; Escape and a second activation close it and keep focus on the
 * trigger. The bubble is in normal flow, so it cannot overflow a narrow
 * screen or hide the control it explains.
 */
export function ContextHelp({ topic, children }: { topic: string; children: ReactNode }) {
  const [open, setOpen] = useState(false);
  const bubbleId = useId();
  const wrapperRef = useRef<HTMLSpanElement>(null);

  useEffect(() => {
    if (!open) return;
    function onPointerDown(event: PointerEvent) {
      if (!wrapperRef.current?.contains(event.target as Node)) setOpen(false);
    }
    document.addEventListener("pointerdown", onPointerDown);
    return () => document.removeEventListener("pointerdown", onPointerDown);
  }, [open]);

  return (
    <span
      ref={wrapperRef}
      onKeyDown={(event) => {
        if (event.key === "Escape" && open) {
          event.stopPropagation();
          setOpen(false);
        }
      }}
    >
      <button
        type="button"
        className="ngds-button ngds-button--ghost ngds-help-trigger"
        aria-label={`Help: ${topic}`}
        aria-expanded={open}
        aria-controls={bubbleId}
        onClick={() => setOpen((value) => !value)}
      >
        <Info aria-hidden="true" />
      </button>
      <span id={bubbleId} className="ngds-help-bubble" role="note" hidden={!open}>
        {children}
      </span>
    </span>
  );
}
