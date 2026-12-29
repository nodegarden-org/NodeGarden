import { useEffect, useId, useRef, useState, type RefObject } from "react";
import { MoreHorizontal } from "lucide-react";

export type MenuAction = {
  label: string;
  onSelect: () => void;
  danger?: boolean;
};

/**
 * Power actions live behind `⋯` so they never dominate the resting state.
 *
 * Real buttons throughout, Escape closes, focus returns to the trigger, and
 * arrow keys walk the items — matching the dialog behaviour reviewed in Pass B.
 */
export function ActionsMenu({ label, actions, triggerRef: externalTriggerRef }: {
  label: string;
  actions: MenuAction[];
  /** Lets a dialog opened from this menu return focus to the trigger. */
  triggerRef?: RefObject<HTMLButtonElement | null>;
}) {
  const [open, setOpen] = useState(false);
  const fallbackTriggerRef = useRef<HTMLButtonElement>(null);
  const triggerRef = externalTriggerRef ?? fallbackTriggerRef;
  const menuRef = useRef<HTMLDivElement>(null);
  const menuId = useId();

  useEffect(() => {
    if (!open) return;
    const menu = menuRef.current;
    menu?.querySelector<HTMLButtonElement>("button")?.focus();

    function close(returnFocus: boolean) {
      setOpen(false);
      if (returnFocus) triggerRef.current?.focus();
    }
    function handleKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") {
        event.preventDefault();
        close(true);
        return;
      }
      if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
      const items = [...(menu?.querySelectorAll<HTMLButtonElement>("button") ?? [])];
      if (items.length === 0) return;
      event.preventDefault();
      const current = items.indexOf(document.activeElement as HTMLButtonElement);
      const step = event.key === "ArrowDown" ? 1 : -1;
      const next = (current + step + items.length) % items.length;
      items[next].focus();
    }
    function handlePointerDown(event: MouseEvent) {
      const target = event.target as Node;
      if (menu?.contains(target) || triggerRef.current?.contains(target)) return;
      close(false);
    }
    document.addEventListener("keydown", handleKeyDown);
    document.addEventListener("mousedown", handlePointerDown);
    return () => {
      document.removeEventListener("keydown", handleKeyDown);
      document.removeEventListener("mousedown", handlePointerDown);
    };
  }, [open, triggerRef]);

  return (
    <div className="gd-menu">
      <button
        ref={triggerRef}
        type="button"
        className="gd-menu-trigger"
        aria-label={label}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? menuId : undefined}
        onClick={() => setOpen((value) => !value)}
      >
        <MoreHorizontal size={17} aria-hidden="true" />
      </button>
      {open && (
        <div ref={menuRef} className="gd-menu-list" id={menuId} role="menu" aria-label={label}>
          {actions.map((action) => (
            <button
              key={action.label}
              type="button"
              role="menuitem"
              className={action.danger ? "gd-menu-item gd-menu-item--danger" : "gd-menu-item"}
              onClick={() => {
                setOpen(false);
                triggerRef.current?.focus();
                action.onSelect();
              }}
            >
              {action.label}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
