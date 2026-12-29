import { createContext, useContext } from "react";
import type { DsTheme } from "./foundations";

export type DsEnvironment = {
  theme: DsTheme;
  /** True when the OS asks for reduced motion or the scope forces it. */
  reducedMotion: boolean;
};

export const DsContext = createContext<DsEnvironment>({
  theme: "light",
  reducedMotion: false,
});

/** Theme and motion preference of the nearest v2 scope (JS motion checks). */
export function useDsEnvironment(): DsEnvironment {
  return useContext(DsContext);
}
