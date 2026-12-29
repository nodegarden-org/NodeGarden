import type { ReactNode } from "react";
import { ModalDialog } from "../../components/ModalDialog";
import { Button } from "./Button";
import "./primitives.css";

/**
 * Modal dialog. The existing shared ModalDialog is reused unchanged for
 * its qualified behaviour (name and description, initial focus on the
 * close control, focus trap, Escape, focus return); v2 only restyles it
 * inside the scope (DS-P02, DS-P03).
 */
export const Dialog = ModalDialog;

/**
 * Decision that needs confirmation. Cancel comes first and initial focus
 * lands on the close control, never on the destructive verb. `pending`
 * keeps the dialog open with the actual operation state; the caller
 * closes it only on a real outcome.
 */
export function ConfirmDialog({
  title,
  description,
  confirmLabel,
  cancelLabel = "Cancel",
  pendingLabel,
  destructive = false,
  pending = false,
  error,
  onConfirm,
  onCancel,
  children,
}: {
  title: string;
  description?: string;
  confirmLabel: string;
  cancelLabel?: string;
  pendingLabel?: string;
  destructive?: boolean;
  pending?: boolean;
  error?: ReactNode;
  onConfirm: () => void;
  onCancel: () => void;
  children?: ReactNode;
}) {
  return (
    <Dialog
      title={title}
      description={description}
      // While the operation is pending the outcome must stay visible, so
      // backdrop, Escape and Cancel do not dismiss it.
      onClose={pending ? () => {} : onCancel}
      footer={(
        <>
          <Button onClick={onCancel} disabled={pending}>{cancelLabel}</Button>
          <Button
            variant={destructive ? "destructive" : "primary"}
            loading={pending}
            loadingLabel={pendingLabel}
            onClick={onConfirm}
          >
            {confirmLabel}
          </Button>
        </>
      )}
    >
      {children}
      {error}
    </Dialog>
  );
}
