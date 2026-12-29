/**
 * Minimal hash router of the connected reference. Every destination is a
 * real link (`#/gardens/terrace`), so browser history, new tabs and
 * keyboard activation work without a router dependency. Route strings are
 * reference-only (UX N01: exact production routes are OPEN).
 */
import { useSyncExternalStore } from "react";
import type { BoardQuery } from "./world";

/** `view`: the optional camera positioning workspace after a confirmed camera setup (P3-OE6), not a wizard step. */
export type SetupStep = "discover" | "meet" | "measure" | "camera" | "wiring" | "review" | "apply" | "view";
export const SETUP_STEPS: readonly SetupStep[] = ["discover", "meet", "measure", "camera", "wiring", "review", "apply", "view"];

export type Route =
  | { page: "home" }
  | { page: "garden"; id: string }
  | { page: "system"; id: string }
  | { page: "node"; id: string }
  /* P3 first experience (only when the journey is active). */
  | { page: "bootstrap" }
  | { page: "welcome" }
  | { page: "start" }
  | { page: "start_garden" }
  | { page: "setup"; step: SetupStep }
  | { page: "not_found" };

/** `params`: every query parameter of the hash, for the P3 setup routes. */
export type Location = { route: Route; query: BoardQuery; path: string; params: Readonly<Record<string, string>> };

const KIND = { gardens: "garden", systems: "system", nodes: "node" } as const;

export function parseHash(hash: string, options: { firstJourney?: boolean } = {}): Location {
  const raw = hash.replace(/^#/, "") || "/";
  const [path, search = ""] = raw.split("?");
  const searchParams = new URLSearchParams(search);
  const params = Object.fromEntries(searchParams.entries());
  const query: BoardQuery = {
    tab: searchParams.get("tab") ?? undefined,
    focus: searchParams.get("focus") ?? undefined,
    compare: searchParams.get("compare") ?? undefined,
  };
  if (path === "/" || path === "") return { route: { page: "home" }, query, path: "/", params };
  if (options.firstJourney) {
    if (path === "/bootstrap") return { route: { page: "bootstrap" }, query, path, params };
    if (path === "/welcome") return { route: { page: "welcome" }, query, path, params };
    if (path === "/start") return { route: { page: "start" }, query, path, params };
    if (path === "/start/garden") return { route: { page: "start_garden" }, query, path, params };
    const setup = path.match(/^\/setup\/([a-z]+)$/);
    if (setup && (SETUP_STEPS as readonly string[]).includes(setup[1])) {
      return { route: { page: "setup", step: setup[1] as SetupStep }, query, path, params };
    }
  }
  const match = path.match(/^\/(gardens|systems|nodes)\/([a-z0-9-]+)$/);
  if (!match) return { route: { page: "not_found" }, query, path, params };
  return { route: { page: KIND[match[1] as keyof typeof KIND], id: match[2] }, query, path, params };
}

// Hash traversal fires popstate before hashchange. Keep the editor's
// snapshot while travelling back to its entry for an asynchronous decision.
// No synthetic history entries, draft fields or persistent state.
let heldHash: string | undefined;

export function guardHashLeave(decide: (proceed: () => void) => boolean, { retainPath = false } = {}) {
  let source = new URL(window.location.href);
  const context = source.searchParams.get("ctx");
  const nav = (window as Window & { navigation?: { currentEntry?: { index: number } } }).navigation;
  let index = nav?.currentEntry?.index;
  let returning = false;
  let allowed = false;
  let pending: (() => void) | undefined;
  const traverse = (event: Event) => {
    if (allowed) return;
    // A previous demo entry can have the same hash as the installation.
    // Theme and other reference controls do not change editor ownership.
    if (window.location.hash === source.hash && new URLSearchParams(window.location.search).get("ctx") === context) {
      if (returning) {
        returning = false;
        heldHash = undefined;
        pending?.();
      }
      return;
    }
    // Query-only changes (e.g. another node tab) keep inline forms mounted.
    // A subsequent Back must return to the actual current entry.
    if (retainPath && !returning && window.location.hash.split("?")[0] === source.hash.split("?")[0] &&
        new URLSearchParams(window.location.search).get("ctx") === context) {
      source = new URL(window.location.href);
      index = nav?.currentEntry?.index;
      return;
    }
    if (!returning) {
      const current = nav?.currentEntry?.index;
      const delta = index !== undefined && current !== undefined ? current - index : -1;
      const target = window.location.href;
      const resume = () => {
        allowed = true;
        if (delta) window.history.go(delta);
        else window.location.replace(target);
      };
      if (!decide(() => {
        if (returning) pending = resume;
        else resume();
      })) {
        allowed = true;
        return;
      }
      if (!delta) {
        window.history.replaceState(window.history.state, "", source.href);
        event.stopImmediatePropagation();
        return;
      }
      heldHash = source.hash;
      returning = true;
      window.history.go(-delta);
    }
    event.stopImmediatePropagation();
  };
  const release = beforeRouteChange(traverse);
  return () => {
    if (returning) heldHash = undefined;
    release();
  };
}

// History may change ctx without a hashchange. Run draft guards before
// publishing either the new context or the new route, regardless of the
// order in which the components subscribed.
const guards = new Set<(event: Event) => void>();
const observers = new Set<() => void>();

export function beforeRouteChange(guard: (event: Event) => void) {
  guards.add(guard);
  return () => { guards.delete(guard); };
}

function notifyRoute(event: Event) {
  // A modal editor opened over an inline draft gets the first decision.
  for (const guard of [...guards].reverse()) {
    guard(event);
    if (event.cancelBubble) return;
  }
  observers.forEach(onChange => onChange());
}

export function subscribeRoute(onChange: () => void) {
  observers.add(onChange);
  window.addEventListener("popstate", notifyRoute);
  window.addEventListener("hashchange", notifyRoute);
  return () => {
    observers.delete(onChange);
    if (observers.size) return;
    window.removeEventListener("popstate", notifyRoute);
    window.removeEventListener("hashchange", notifyRoute);
  };
}

export function useHash(): string {
  return useSyncExternalStore(subscribeRoute, () => heldHash ?? window.location.hash, () => "");
}

/** Updates the board part of the current location without a history entry. */
export function replaceQuery(path: string, query: BoardQuery) {
  const params = new URLSearchParams();
  if (query.tab) params.set("tab", query.tab);
  if (query.focus) params.set("focus", query.focus);
  if (query.compare) params.set("compare", query.compare);
  const q = params.toString();
  const next = `#${path}${q ? `?${q}` : ""}`;
  if (next === window.location.hash) return;
  window.history.replaceState(window.history.state, "", `${window.location.pathname}${window.location.search}${next}`);
  window.dispatchEvent(new HashChangeEvent("hashchange"));
}
