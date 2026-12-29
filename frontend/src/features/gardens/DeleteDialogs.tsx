import { useEffect, useRef, useState, type ReactNode } from "react";
import type { AlertRule, GardenListItem, GardenNodeSummary } from "../../api/types";
import { nextTrapTarget } from "../alerts/dialogFocusModel";
import { countCopy } from "./gardenDetailModel";

const FOCUSABLE = "button:not(:disabled), a[href], input:not(:disabled), select:not(:disabled), [tabindex]:not([tabindex='-1'])";

/** Shared modal shell: initial focus, focus trap, Escape, focus return. */
export function Dialog({ title, describedBy, onClose, children, footer }: {
  title: string;
  describedBy?: string;
  onClose: () => void;
  children: ReactNode;
  footer: ReactNode;
}) {
  const dialogRef = useRef<HTMLDivElement>(null);
  const returnFocusRef = useRef<HTMLElement | null>(null);

  useEffect(() => {
    returnFocusRef.current = document.activeElement as HTMLElement | null;
    const previous = returnFocusRef.current;
    return () => previous?.focus();
  }, []);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    const focusables = () => [...dialog.querySelectorAll<HTMLElement>(FOCUSABLE)];
    focusables()[0]?.focus();
    function handleKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") {
        event.preventDefault();
        onClose();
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
      items[target].focus();
    }
    document.addEventListener("keydown", handleKeyDown);
    return () => document.removeEventListener("keydown", handleKeyDown);
  }, [onClose]);

  return (
    <div className="gd-scrim" onMouseDown={onClose}>
      <div
        ref={dialogRef}
        className="gd-dialog"
        role="dialog"
        aria-modal="true"
        aria-label={title}
        aria-describedby={describedBy}
        onMouseDown={(event) => event.stopPropagation()}
      >
        <h2>{title}</h2>
        <div className="gd-dialog-body">{children}</div>
        <footer className="gd-dialog-foot">{footer}</footer>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// System delete
// ---------------------------------------------------------------------------

/**
 * Preflight is a read snapshot of the consequences. The delete itself is one
 * atomic backend transaction — nothing is pre-mutated here.
 */
export function SystemDeleteDialog({ systemName, nodes, directRules, rulesUnavailable, pending, error, onConfirm, onClose }: {
  systemName: string;
  nodes: GardenNodeSummary[];
  directRules: AlertRule[];
  rulesUnavailable: boolean;
  pending: boolean;
  error: string | null;
  onConfirm: () => void;
  onClose: () => void;
}) {
  return (
    <Dialog
      title={`Delete ${systemName}?`}
      describedBy="gd-system-delete-consequences"
      onClose={onClose}
      footer={(
        <>
          <button type="button" className="ng-btn ng-btn--ghost" onClick={onClose}>Cancel</button>
          <button type="button" className="ng-btn ng-btn--danger" onClick={onConfirm} disabled={pending}>
            {pending ? "Deleting…" : "Delete system"}
          </button>
        </>
      )}
    >
      <ul id="gd-system-delete-consequences" className="gd-consequences">
        <li>
          {nodes.length === 1
            ? "1 node becomes garden-wide."
            : `${nodes.length} nodes become garden-wide.`}
        </li>
        <li>
          {rulesUnavailable
            ? "Direct system rules could not be counted right now."
            : directRules.length === 1
              ? "1 direct system rule will be deleted."
              : `${directRules.length} direct system rules will be deleted.`}
        </li>
        <li>Measurements and alert history remain unchanged.</li>
      </ul>
      {error && <p className="gd-inline-error" role="alert">{error}</p>}
    </Dialog>
  );
}

// ---------------------------------------------------------------------------
// Garden delete
// ---------------------------------------------------------------------------

export type MoveProgress = {
  moved: number;
  remaining: number;
  error: string | null;
};

/**
 * A garden with nodes cannot simply be confirmed away.
 *
 * With another garden available the flow offers to move every node — whatever
 * its provisioning state — to a chosen target as garden-wide, and only deletes
 * once the source is empty. System assignments are never matched by name and
 * never recreated. Without another garden the dialog says so honestly instead
 * of offering a button that would certainly fail.
 */
export function GardenDeleteDialog({ gardenName, nodeCount, otherGardens, moveProgress, pending, error, onMoveAndDelete, onDelete, onClose }: {
  gardenName: string;
  nodeCount: number;
  otherGardens: GardenListItem[];
  moveProgress: MoveProgress | null;
  pending: boolean;
  error: string | null;
  onMoveAndDelete: (targetGardenId: string) => void;
  onDelete: () => void;
  onClose: () => void;
}) {
  const [target, setTarget] = useState(otherGardens[0]?.garden_id ?? "");

  if (nodeCount === 0) {
    return (
      <Dialog
        title={`Delete ${gardenName}?`}
        describedBy="gd-garden-delete-consequences"
        onClose={onClose}
        footer={(
          <>
            <button type="button" className="ng-btn ng-btn--ghost" onClick={onClose}>Cancel</button>
            <button type="button" className="ng-btn ng-btn--danger" onClick={onDelete} disabled={pending}>
              {pending ? "Deleting…" : "Delete garden"}
            </button>
          </>
        )}
      >
        <p id="gd-garden-delete-consequences">
          This garden has no nodes. It is deleted together with its systems.
        </p>
        {error && <p className="gd-inline-error" role="alert">{error}</p>}
      </Dialog>
    );
  }

  if (otherGardens.length === 0) {
    return (
      <Dialog
        title={`Delete ${gardenName}?`}
        describedBy="gd-garden-delete-blocked"
        onClose={onClose}
        footer={<button type="button" className="ng-btn ng-btn--ghost" onClick={onClose}>Close</button>}
      >
        <p id="gd-garden-delete-blocked">
          {countCopy(nodeCount, "node")} still belong to this garden, and there is no other
          garden to move them to. Create another garden first, or remove the nodes from the hub.
        </p>
      </Dialog>
    );
  }

  return (
    <Dialog
      title={`Delete ${gardenName}?`}
      describedBy="gd-garden-delete-move"
      onClose={onClose}
      footer={(
        <>
          <button type="button" className="ng-btn ng-btn--ghost" onClick={onClose}>Cancel</button>
          <button
            type="button"
            className="ng-btn ng-btn--danger"
            onClick={() => onMoveAndDelete(target)}
            disabled={pending || !target}
          >
            {pending ? "Moving…" : "Move nodes & continue"}
          </button>
        </>
      )}
    >
      <p id="gd-garden-delete-move">
        {countCopy(nodeCount, "node")} still belong to this garden. They move to the garden you
        choose and become garden-wide there. Measurements and history stay unchanged.
      </p>
      <label className="gd-dialog-field">
        <span>Move nodes to</span>
        <select value={target} onChange={(event) => setTarget(event.target.value)}>
          {otherGardens.map((garden) => (
            <option key={garden.garden_id} value={garden.garden_id}>{garden.name}</option>
          ))}
        </select>
      </label>
      {moveProgress && (
        <p className="gd-move-progress" role="status">
          {countCopy(moveProgress.moved, "node")} moved, {countCopy(moveProgress.remaining, "node")} remaining.
          {moveProgress.remaining > 0 && " This garden was kept."}
        </p>
      )}
      {error && <p className="gd-inline-error" role="alert">{error}</p>}
    </Dialog>
  );
}
