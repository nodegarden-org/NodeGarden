import { useEffect, useMemo, useState, useSyncExternalStore } from "react";
import { initialChoice, rememberChoice, THEME_KEY, themeChoice, type ThemeChoice } from "./preferences";

const scheme = "(prefers-color-scheme: dark)";
function subscribe(change: () => void) {
  const query = window.matchMedia?.(scheme);
  query?.addEventListener("change", change);
  return () => query?.removeEventListener("change", change);
}
const isDark = () => !!window.matchMedia?.(scheme).matches;

export function useAppearance() {
  const [choice, setChoice] = useState(initialChoice);
  const [temporary, setTemporary] = useState(false);
  const dark = useSyncExternalStore(subscribe, isDark);
  useEffect(() => {
    function sync(event: StorageEvent) {
      if (event.key !== THEME_KEY && event.key !== null) return;
      setChoice(themeChoice(event.newValue));
      setTemporary(false);
    }
    window.addEventListener("storage", sync);
    return () => window.removeEventListener("storage", sync);
  }, []);
  return useMemo(() => ({
    choice, temporary,
    theme: choice === "system" ? (dark ? "dark" as const : "light" as const) : choice,
    select(next: ThemeChoice) {
      setChoice(next);
      setTemporary(!rememberChoice(next));
    },
  }), [choice, temporary, dark]);
}

export type Appearance = ReturnType<typeof useAppearance>;
