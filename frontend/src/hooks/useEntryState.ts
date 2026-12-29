import { useState } from "react";
import { useLocation } from "react-router-dom";

const inMemory = new Map<string, unknown>();

// Session-local UI choices only. Never cache Hub records or editor contents.
export function recall<T>(key: string, fallback: T): T {
  if (inMemory.has(key)) return inMemory.get(key) as T;
  try {
    const raw = sessionStorage.getItem("ng.return." + key);
    return raw === null ? fallback : JSON.parse(raw);
  } catch { return fallback; }
}

export function remember(key: string, value: unknown) {
  try {
    sessionStorage.setItem("ng.return." + key, JSON.stringify(value));
    inMemory.delete(key);
  } catch { inMemory.set(key, value); }
}

// A direct visit has React Router's shared "default" key. Never reopen a
// previous visit's disclosures just because both visits started at /nodes.
export function entryId({ pathname, key }: { pathname: string; key: string }) {
  const id = (pathname === "/nodes" || pathname === "/journal") && key === "default"
    ? globalThis.navigation?.currentEntry?.key ?? performance.timeOrigin : key;
  return pathname + "." + id;
}

export function useEntryState<T extends string | boolean | null>(field: string, initial: T, scope?: string) {
  const location = useLocation();
  const key = (scope ?? entryId(location)) + "." + field;
  const [value, setValue] = useState<T>(() => recall(key, initial));
  return [value, (next: T) => {
    remember(key, next);
    setValue(next);
  }] as const;
}
