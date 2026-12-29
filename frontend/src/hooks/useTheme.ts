import { createContext, useContext, useSyncExternalStore } from "react";
import type { createThemeStore } from "./themeStore";

export type { ThemeMode, ThemeChoice } from "./themeStore";
export const ThemeContext = createContext<ReturnType<typeof createThemeStore> | null>(null);

export function useTheme() {
  const store = useContext(ThemeContext);
  if (!store) throw new Error("useTheme requires the application ThemeContext");
  const { choice, theme, temporary } = useSyncExternalStore(store.subscribe, store.getSnapshot, store.getSnapshot);
  const themeLabel = theme === "dark" ? "Dark" : "Light";
  const nextThemeLabel = theme === "dark" ? "Switch to light mode" : "Switch to dark mode";
  const toggleTheme = () => store.setChoice(store.getSnapshot().theme === "dark" ? "light" : "dark");

  return { choice, temporary, setChoice: store.setChoice, theme, themeLabel, nextThemeLabel, toggleTheme };
}
