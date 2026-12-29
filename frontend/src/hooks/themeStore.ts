export type ThemeMode = "light" | "dark";
export type ThemeChoice = ThemeMode | "system";
type Snapshot = { choice: ThemeChoice; theme: ThemeMode; temporary: boolean };

const THEME_KEY = "nodegarden.theme";

function parse(value: string | null): ThemeChoice {
  return value === "light" || value === "dark" ? value : "system";
}

/** One browser preference for the entire app, including shell-free routes. */
export function createThemeStore(browser: Window, localOnly = false) {
  const dark = browser.matchMedia?.("(prefers-color-scheme: dark)");
  const root = browser.document.documentElement;
  const meta = browser.document.querySelector<HTMLMetaElement>('meta[name="theme-color"]');
  const listeners = new Set<() => void>();
  let snapshot: Snapshot;

  function apply(choice: ThemeChoice, temporary = false) {
    const theme = choice === "system" ? (dark?.matches ? "dark" : "light") : choice;
    if (snapshot?.choice === choice && snapshot.theme === theme && snapshot.temporary === temporary) return;
    snapshot = { choice, theme, temporary };
    root.dataset.theme = theme;
    root.style.colorScheme = theme;
    const color = browser.getComputedStyle(root).getPropertyValue("--bg-app").trim();
    if (color && meta) meta.content = color;
    listeners.forEach((listener) => listener());
  }

  function syncSystem() {
    if (snapshot.choice === "system") apply("system", snapshot.temporary);
  }

  function syncStorage(event?: StorageEvent) {
    if (event && event.key !== THEME_KEY && event.key !== null) return;
    let choice: ThemeChoice;
    try {
      const storage = browser.localStorage;
      if (event && event.storageArea !== storage) return;
      // Other tabs may have written again since the event was queued.
      choice = parse(storage.getItem(THEME_KEY));
    } catch {
      if (event) return; // Preserve an in-memory choice if storage becomes unavailable.
      choice = "system";
    }
    apply(choice);
  }

  syncStorage();
  dark?.addEventListener("change", syncSystem);
  if (!localOnly) browser.addEventListener("storage", syncStorage);

  return {
    getSnapshot: () => snapshot,
    subscribe(listener: () => void) {
      listeners.add(listener);
      return () => { listeners.delete(listener); };
    },
    setChoice(choice: ThemeChoice) {
      if (localOnly) {
        apply(choice, true);
        return false;
      }
      try {
        browser.localStorage.setItem(THEME_KEY, choice);
      } catch {
        apply(choice, true);
        return false; // The choice still applies for this visit.
      }
      apply(choice);
      return true;
    },
    dispose() {
      dark?.removeEventListener("change", syncSystem);
      browser.removeEventListener("storage", syncStorage);
      listeners.clear();
    },
  };
}
