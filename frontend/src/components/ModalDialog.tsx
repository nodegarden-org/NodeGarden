import { useEffect, useId, useRef, type ReactNode } from "react";
import { X } from "lucide-react";
import { nextTrapTarget } from "../features/alerts/dialogFocusModel";
import "./ModalDialog.css";

const FOCUSABLE =
  "button:not(:disabled), a[href], input:not(:disabled), select:not(:disabled), textarea:not(:disabled), [tabindex]:not([tabindex='-1'])";

/** Shared modal shell with initial focus, focus trap, Escape and focus return. */
export function ModalDialog({
  title,
  description,
  onClose,
  children,
  footer,
  size = "medium",
}: {
  title: string;
  description?: string;
  onClose: () => void;
  children: ReactNode;
  footer?: ReactNode;
  size?: "medium" | "wide";
}) {
  const titleId = useId();
  const descriptionId = useId();
  const dialogRef = useRef<HTMLDivElement>(null);
  const closeRef = useRef(onClose);

  useEffect(() => {
    closeRef.current = onClose;
  }, [onClose]);

  useEffect(() => {
    const previousFocus = document.activeElement as HTMLElement | null;
    const dialog = dialogRef.current;
    const focusables = () =>
      [...(dialog?.querySelectorAll<HTMLElement>(FOCUSABLE) ?? [])];
    focusables()[0]?.focus();

    function handleKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") {
        event.preventDefault();
        closeRef.current();
        return;
      }
      if (event.key !== "Tab") return;
      const items = focusables();
      const target = nextTrapTarget(
        items.length,
        items.indexOf(document.activeElement as HTMLElement),
        event.shiftKey,
      );
      if (target === null) return;
      event.preventDefault();
      items[target]?.focus();
    }

    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("keydown", handleKeyDown);
      previousFocus?.focus();
    };
  }, []);

  return (
    <div className="ng-modal-scrim" onMouseDown={onClose}>
      <div
        ref={dialogRef}
        className={`ng-modal ng-modal--${size}`}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={description ? descriptionId : undefined}
        onMouseDown={(event) => event.stopPropagation()}
      >
        <header className="ng-modal-head">
          <div>
            <h2 id={titleId}>{title}</h2>
            {description && <p id={descriptionId}>{description}</p>}
          </div>
          <button type="button" onClick={onClose} aria-label={`Close ${title}`}>
            <X size={18} aria-hidden="true" />
          </button>
        </header>
        <div className="ng-modal-body">{children}</div>
        {footer && <footer className="ng-modal-foot">{footer}</footer>}
      </div>
    </div>
  );
}
