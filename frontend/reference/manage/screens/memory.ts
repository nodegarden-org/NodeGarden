import { DEFAULT_VIEW, type TechnicalGroup, type WorkshopView } from "../model/workshop";

/** What the Workshop remembers while the person visits a node (UX N03 board memory). Reset with each new fixture hub. */
export const memory: { view: WorkshopView; attention: boolean; snapshot: Map<string, TechnicalGroup>; returnTo: string | null } = { view: DEFAULT_VIEW, attention: false, snapshot: new Map(), returnTo: null };

export function resetWorkshopMemory() {
  memory.view = DEFAULT_VIEW;
  memory.attention = false;
  memory.snapshot = new Map();
  memory.returnTo = null;
}

/** Writes to the Workshop memory from components (outside React state by design). */
export function remember(patch: Partial<typeof memory>) {
  Object.assign(memory, patch);
}
