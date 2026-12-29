export type ButtonVariant = "primary" | "secondary" | "ghost" | "destructive";

/**
 * Class list of the shared action variants (DS-P01). Exported so a router
 * link can carry button styling while keeping link semantics.
 */
export function buttonClass(
  variant: ButtonVariant = "secondary",
  options: { iconOnly?: boolean; block?: boolean; extra?: string } = {},
): string {
  return [
    "ngds-button",
    `ngds-button--${variant}`,
    options.iconOnly ? "ngds-icon-button" : "",
    options.block ? "ngds-button--block" : "",
    options.extra ?? "",
  ].filter(Boolean).join(" ");
}
