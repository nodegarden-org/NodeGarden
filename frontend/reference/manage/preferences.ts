/**
 * Browser-local Hardware layout and Appearance (O10a) belong to this
 * browser. Search, filters and grouping stay per session.
 * If storage fails, the interface can still apply the choice for this visit.
 */
export type HardwareLayout = "gallery" | "list";
export const LAYOUT_KEY = "nodegarden.hardware.layout";
/** Gallery ⇄ List transition length: the owner's 250–300 ms (OE1). */
export const LAYOUT_TRANSITION_MS = 280;

export function readLayout(): HardwareLayout {
  try {
    return window.localStorage.getItem(LAYOUT_KEY) === "list" ? "list" : "gallery";
  } catch {
    return "gallery";
  }
}

export function writeLayout(layout: HardwareLayout): void {
  try {
    window.localStorage.setItem(LAYOUT_KEY, layout);
  } catch {
    // Not remembered; the choice still applies for this visit.
  }
}

// Keep the reference separate from production's two-mode nodegarden.theme.
export type ThemeChoice = "light" | "dark" | "system";
export const THEME_KEY = "nodegarden.reference.appearance";

export function themeChoice(value: string | null): ThemeChoice {
  return value === "dark" || value === "light" ? value : "system";
}

export function initialChoice(): ThemeChoice {
  // A reference URL can seed a fresh browser without recording a user choice.
  const seed = new URLSearchParams(window.location.search).get("theme");
  try {
    return themeChoice(window.localStorage.getItem(THEME_KEY) ?? seed);
  } catch {
    return themeChoice(seed);
  }
}

export function rememberChoice(value: ThemeChoice): boolean {
  try {
    window.localStorage.setItem(THEME_KEY, value);
    return true;
  } catch {
    return false;
  }
}
