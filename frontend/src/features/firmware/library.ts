import type { OtaLibraryEntry, OtaStatus } from "../../api/firmware";
import { presentArtifactVerdict } from "./otaPresentation";
import type { OtaTargetArtifact } from "./otaRequestFlow";

/** A choice in this browser never changes the current artifact on the hub. */
export type LibraryEntry = OtaLibraryEntry;
export type Library = { listable: boolean; entries: LibraryEntry[] };

/**
 * The selected file: the person's explicit choice while the library still
 * holds it, else the hub's current firmware. `gone` says that an explicit
 * choice is no longer listed (said aloud, never silently replaced).
 */
export function selectedOf(library: Library, explicit: string | null): { entry: LibraryEntry | null; explicit: boolean; gone: boolean } {
  const chosen = explicit ? library.entries.find((e) => e.sha256 === explicit) ?? null : null;
  if (chosen) return { entry: chosen, explicit: !chosen.current, gone: false };
  return { entry: library.entries.find((e) => e.current) ?? null, explicit: false, gone: explicit !== null };
}

/* ---------------- Searching the library (P4.2-OE3) ---------------- */

/** Hex digits a SHA-256 search needs before it compares, so a short query never matches by chance. */
export const SHA_SEARCH_MIN = 4;

export type LibraryMatch = {
  entry: LibraryEntry;
  /** What the query matched: every word of it, by version, build or SHA-256 ("all": no query). */
  by: "all" | "version" | "build" | "sha";
};

/** The query's words: case ignored; a leading "v" before a digit and a "sha256:" prefix are dropped. */
export function searchWords(query: string): string[] {
  return query
    .toLowerCase()
    .split(/[\s()·,]+/)
    .map((w) => w.replace(/^sha-?256:/, "").replace(/^v(?=\d)/, ""))
    .filter(Boolean);
}

/**
 * The stored files a query finds: by version, build identity, or a full or
 * partial SHA-256 (at least SHA_SEARCH_MIN hex digits); every word must
 * match. Only the hub's own library is searched: nothing else exists here.
 * Searching selects nothing; the order stays the library's.
 */
export function searchLibrary(library: Library, query: string): LibraryMatch[] {
  const words = searchWords(query);
  if (!words.length) return library.entries.map((entry) => ({ entry, by: "all" }));
  const out: LibraryMatch[] = [];
  for (const entry of library.entries) {
    let by: LibraryMatch["by"] = "version";
    const every = words.every((w) => {
      if (entry.version.toLowerCase().includes(w)) return true;
      if (entry.build_hash.toLowerCase().includes(w)) {
        if (by === "version") by = "build";
        return true;
      }
      if (/^[0-9a-f]+$/.test(w) && w.length >= SHA_SEARCH_MIN && entry.sha256.toLowerCase().includes(w)) {
        by = "sha";
        return true;
      }
      return false;
    });
    if (every) out.push({ entry, by });
  }
  return out;
}

/** Where a SHA-256 search matched, so the full digest can show it (null: not a SHA match). */
export function shaMatch(sha256: string, query: string): { start: number; end: number } | null {
  for (const w of searchWords(query)) {
    if (!/^[0-9a-f]+$/.test(w) || w.length < SHA_SEARCH_MIN) continue;
    const start = sha256.toLowerCase().indexOf(w);
    if (start >= 0) return { start, end: start + w.length };
  }
  return null;
}

/* ---------------- Release order: wording only ---------------- */

/**
 * The release order of two version labels, for WORDING ONLY ("older
 * firmware"): plain dotted numbers compared part by part, null whenever
 * either label is anything else. Never used for eligibility, grouping or
 * admission: the hub decides at binding and admission.
 */
export function releaseOrder(a: string | null | undefined, b: string | null | undefined): -1 | 0 | 1 | null {
  if (!a || !b || !/^\d+(\.\d+)*$/.test(a) || !/^\d+(\.\d+)*$/.test(b)) return null;
  const pa = a.split(".").map(BigInt);
  const pb = b.split(".").map(BigInt);
  for (let i = 0; i < Math.max(pa.length, pb.length); i += 1) {
    const x = pa[i] ?? 0n;
    const y = pb[i] ?? 0n;
    if (x !== y) return x < y ? -1 : 1;
  }
  return 0;
}

/* ---------------- The selected firmware card ---------------- */

export type InstallKind = "ota" | "usb_only" | "not_checked" | "invalid";

export type FirmwareCard = {
  /** "selected": a file to show; otherwise what stands in for it. */
  state: "selected" | "none" | "unavailable" | "store_degraded" | "store_failed";
  entry: LibraryEntry | null;
  /** The short line under the version: current, or an earlier upload. */
  context: string | null;
  /** The selected file is an older release than the hub's current file. */
  older: boolean;
  install: { kind: InstallKind; title: string; lead: string; source: string } | null;
  /** What a review binds (null: nothing to install over the air). */
  target: OtaTargetArtifact | null;
  lead: string | null;
};

export function firmwareCard(status: OtaStatus, library: Library, entry: LibraryEntry | null): FirmwareCard {
  if (!entry) {
    const base = { entry: null, context: null, older: false, install: null, target: null };
    if (status.current_firmware_state === "absent") return { ...base, state: "none", lead: "Your hub has no firmware yet. Nodes keep the firmware they run; upload a file to add one." };
    const store = status.artifact_store?.state;
    if (store === "degraded") return { ...base, state: "store_degraded", lead: "Your hub found conflicting records for its firmware, so it doesn't offer it until they're resolved. Nodes keep the firmware they run." };
    if (store === "failed") return { ...base, state: "store_failed", lead: "Your hub couldn't check its firmware store, so it offers no firmware until a check succeeds. Nodes keep the firmware they run." };
    return { ...base, state: "unavailable", lead: "Your hub can't vouch for its firmware right now. Nodes keep the firmware they run." };
  }
  const current = library.entries.find((e) => e.current) ?? null;
  const older = !entry.current && current !== null && releaseOrder(entry.version, current.version) === -1;
  const context = entry.current
    ? "Your hub's current firmware"
    : older ? "Uploaded earlier · an older release" : "Uploaded earlier · not your hub's current firmware";
  const source = "Checked by your hub";
  // A listing is metadata. Only the hub's check of these bytes can make
  // a target, and the node list must be for the same selected identity.
  const verdict = presentArtifactVerdict(entry.verdict);
  let install: FirmwareCard["install"];
  if (verdict.kind === "none" || verdict.kind === "unavailable") {
    install = { kind: "not_checked", title: verdict.label ?? "Not checked yet", lead: verdict.kind === "unavailable" ? verdict.message : "Your hub hasn't said whether this file can go over the air. It checks again before any update.", source };
  } else if (verdict.kind === "ota") {
    install = {
      kind: "ota",
      title: "Installs over the air",
      lead: entry.current ? "Ready nodes install it wirelessly. USB works too." : "Ready nodes can install it wirelessly. Your hub checks the file again when you confirm.",
      source,
    };
  } else if (verdict.kind === "usb_only") {
    install = { kind: "usb_only", title: "Installs over USB only", lead: `${verdict.reason?.message ?? verdict.message} Nodes keep the firmware they run.`, source };
  } else {
    install = { kind: "invalid", title: "Can't be installed", lead: verdict.message, source };
  }
  return {
    state: "selected",
    entry,
    context,
    older,
    install,
    target: install.kind === "ota" && status.library?.selected_sha256 === entry.sha256 ? { sha256: entry.sha256, version: entry.version, build_hash: entry.build_hash } : null,
    lead: null,
  };
}

/** Plain size words for Technical information. */
export function sizeWords(bytes: number | null): string {
  if (bytes === null) return "Not reported";
  return bytes >= 1024 * 1024 ? `${(bytes / (1024 * 1024)).toFixed(1)} MB (${bytes.toLocaleString("en")} bytes)` : bytes >= 1024 ? `${(bytes / 1024).toFixed(1)} KB (${bytes.toLocaleString("en")} bytes)` : `${bytes} bytes`;
}

/** The free-text changelog as lines (the hub stores it verbatim). */
export function noteLines(changelog: string | null): string[] {
  return (changelog ?? "").split(/\r?\n/).map((l) => l.trim()).filter(Boolean);
}
