import type {
  AnchorHTMLAttributes,
  ButtonHTMLAttributes,
  MouseEvent,
  ReactNode,
} from "react";
import { buttonClass, type ButtonVariant } from "./buttonClass";
import "./primitives.css";

type NativeButtonProps = Omit<ButtonHTMLAttributes<HTMLButtonElement>, "className" | "children">;

/**
 * Shared action (DS-P01). One primary action per task.
 *
 * `loading` keeps the button focusable but inert (`aria-disabled`,
 * `aria-busy`) so a pending operation cannot be submitted twice and the
 * keyboard user does not lose focus. The caller supplies the label that
 * reports the actual pending state; the button never invents success.
 */
export function Button({
  variant = "secondary",
  loading = false,
  loadingLabel,
  icon,
  block = false,
  className,
  type = "button",
  onClick,
  children,
  ...rest
}: NativeButtonProps & {
  variant?: ButtonVariant;
  loading?: boolean;
  /** Visible text while loading, e.g. "Saving…". Defaults to the label. */
  loadingLabel?: string;
  icon?: ReactNode;
  block?: boolean;
  className?: string;
  children: ReactNode;
}) {
  function handleClick(event: MouseEvent<HTMLButtonElement>) {
    if (loading) {
      event.preventDefault();
      return;
    }
    onClick?.(event);
  }

  return (
    <button
      {...rest}
      type={type}
      className={buttonClass(variant, { block, extra: className })}
      aria-disabled={loading || undefined}
      aria-busy={loading || undefined}
      onClick={handleClick}
    >
      {loading ? <span className="ngds-spinner" aria-hidden="true" /> : icon}
      <span>{loading && loadingLabel ? loadingLabel : children}</span>
    </button>
  );
}

/** Icon-only action. The accessible name is mandatory (DS-P01). */
export function IconButton({
  label,
  variant = "ghost",
  className,
  type = "button",
  children,
  ...rest
}: NativeButtonProps & {
  label: string;
  variant?: ButtonVariant;
  className?: string;
  children: ReactNode;
}) {
  return (
    <button
      {...rest}
      type={type}
      aria-label={label}
      className={buttonClass(variant, { iconOnly: true, extra: className })}
    >
      {children}
    </button>
  );
}

/** Navigation styled as an action. Keeps link semantics (DS-P01). */
export function ButtonLink({
  variant = "secondary",
  className,
  children,
  ...rest
}: Omit<AnchorHTMLAttributes<HTMLAnchorElement>, "className"> & {
  href: string;
  variant?: ButtonVariant;
  className?: string;
  children: ReactNode;
}) {
  return (
    <a {...rest} className={buttonClass(variant, { extra: className })}>
      {children}
    </a>
  );
}
