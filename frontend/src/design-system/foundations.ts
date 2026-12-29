/**
 * Design System v2 foundations that TypeScript needs to know about.
 *
 * Token VALUES live only in ./tokens.css. This file holds names and the
 * container-query widths: CSS cannot read custom properties inside an
 * `@container` or `@media` condition, so these checked constants are the
 * shared definition (DS-E02). scripts/test-ds-v2-tokens.mjs asserts that
 * the component CSS uses no other condition widths. They are candidate
 * component thresholds, not final application breakpoints (DS-Q02, O02).
 */

export const DS_THEMES = ["light", "dark"] as const;
export type DsTheme = (typeof DS_THEMES)[number];

export const DS_THEME_NAMES: Record<DsTheme, string> = {
  light: "Cloud Slate",
  dark: "Midnight Slate",
};

export const DS_CONTAINER_BREAKPOINTS = {
  /** Board wide enough for three compact instruments. */
  wide: 850,
  /** Board wide enough for two standard instruments. */
  medium: 640,
  /** Phone-width board: compact readings stack inside the card. */
  narrow: 430,
  /** Below this a compact board falls back to one column. */
  minimal: 310,
} as const;
