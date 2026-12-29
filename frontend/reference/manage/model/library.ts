/**
 * The Firmware Library (P4.2-OE1): which stored firmware files the person
 * can choose from, which one is selected for a future update, and what the
 * hub says about that file.
 *
 * Three things stay apart:
 *  - the hub's CURRENT firmware: its default artifact (`GET /api/ota`
 *    `current_firmware`), changed only by an upload;
 *  - the SELECTED firmware: the file the person intends to install next,
 *    a choice in this page load only (it changes nothing on the hub);
 *  - a node's RUNNING firmware: what the node reports (the read model's
 *    labels and, for v1 nodes, the SHA-256 of its running image).
 *
 * AUTHORITY. `POST /api/ota/update` already accepts any stored artifact by
 * its SHA-256 and re-checks it then (`operations.bind_artifact`). No route
 * lists the stored artifacts, and none says, for a file other than the
 * current one, whether it can go over the air: `current_firmware_ota_v1`
 * covers the current file only. This reference therefore lists the store's
 * own records and the upload answer's early `ota_v1` verdict, both recorded
 * from the hub (`ota-hub.json` `library`), and names that source wherever a
 * verdict is shown. The current file's verdict is always the read model's.
 * The listing, per-artifact readiness and structured highlights are A6
 * production requirements; nothing here claims a production endpoint.
 *
 * Pure. Reference only.
 */
import type { OtaFirmwareManifest, OtaNodeStatus, OtaStatus, OtaV1Verdict } from "../../../src/api/firmware";
import { presentArtifactVerdict } from "../../../src/features/firmware/otaPresentation";
import type { OtaTargetArtifact } from "../../../src/features/firmware/otaRequestFlow";
import { RELEASE_HIGHLIGHTS } from "../fixtures/releaseHighlights";
import type { StoredArtifactRecord } from "./otaHub";

/** One stored file as the fixture hub keeps it: the hub's record and its rebound upload time and notes. */
export type StoredFile = { record: StoredArtifactRecord; uploadedAt: string; changelog: string | null };

export type VerdictSource = "current" | "upload";

export type LibraryEntry = {
  sha256: string;
  version: string;
  build_hash: string;
  file_size: number;
  uploaded_at: string | null;
  /** The hub's free-text changelog, as stored at upload. */
  changelog: string | null;
  /** Illustrative structured highlights (reference fixture; A6 requirement). */
  highlights: readonly string[] | null;
  verdict: OtaV1Verdict | null;
  /** "current": the read model's check of the current file; "upload": the upload answer's early check. */
  verdictSource: VerdictSource;
  current: boolean;
};

export type Library = {
  /** False where this reference has no listing to show (the store isn't healthy). */
  listable: boolean;
  /** The current file first, then the others, newest upload first. */
  entries: LibraryEntry[];
};

const fromManifest = (m: OtaFirmwareManifest, verdict: OtaV1Verdict | null, source: VerdictSource, current: boolean, uploadedAt: string | null, changelog: string | null): LibraryEntry => ({
  sha256: m.sha256,
  version: m.version,
  build_hash: m.build_hash,
  file_size: m.file_size,
  uploaded_at: uploadedAt,
  changelog,
  highlights: RELEASE_HIGHLIGHTS[m.sha256] ?? null,
  verdict,
  verdictSource: source,
  current,
});

/** The library of a fixture hub: its stored files, with the read model deciding which is current. */
export function libraryOf(files: readonly StoredFile[], status: OtaStatus, listable: boolean): Library {
  const cur = status.current_firmware_state === "available" ? status.current_firmware : null;
  const entries: LibraryEntry[] = [];
  if (cur) {
    const own = files.find((f) => f.record.manifest.sha256 === cur.sha256);
    entries.push(fromManifest(cur, status.current_firmware_ota_v1, "current", true, own?.uploadedAt ?? cur.uploaded_at, cur.changelog));
  }
  if (listable) {
    const others = files
      .filter((f) => f.record.manifest.sha256 !== cur?.sha256)
      .sort((a, b) => b.uploadedAt.localeCompare(a.uploadedAt) || a.record.manifest.sha256.localeCompare(b.record.manifest.sha256))
      .map((f) => fromManifest(f.record.manifest, f.record.upload_ota_v1, "upload", false, f.uploadedAt, f.changelog));
    entries.push(...others);
  }
  return { listable, entries };
}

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
 * admission: the hub has no downgrade rule and a request may name any
 * stored file (ota/api.py `_target_sha`).
 */
export function releaseOrder(a: string | null | undefined, b: string | null | undefined): -1 | 0 | 1 | null {
  if (!a || !b || !/^\d+(\.\d+)*$/.test(a) || !/^\d+(\.\d+)*$/.test(b)) return null;
  const pa = a.split(".").map(Number);
  const pb = b.split(".").map(Number);
  for (let i = 0; i < Math.max(pa.length, pb.length); i += 1) {
    const x = pa[i] ?? 0;
    const y = pb[i] ?? 0;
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
  const source = entry.verdictSource === "current" ? "Checked by your hub" : "Checked when it was uploaded";
  const verdict = entry.verdict ? presentArtifactVerdict(entry.verdict) : null;
  let install: FirmwareCard["install"];
  if (!verdict) {
    install = { kind: "not_checked", title: "Not checked yet", lead: "Your hub hasn't said whether this file can go over the air. It checks again before any update.", source };
  } else if (verdict.kind === "ota") {
    install = {
      kind: "ota",
      title: "Installs over the air",
      lead: entry.current ? "Ready nodes install it wirelessly. USB works too." : "Ready nodes can install it wirelessly; your hub checks the file again when you confirm. USB works too.",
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
    target: install.kind === "ota" ? { sha256: entry.sha256, version: entry.version, build_hash: entry.build_hash } : null,
    lead: null,
  };
}

/* ---------------- Readiness for the selected file ---------------- */

/**
 * The read-model facts `nodeUpdateAvailability` combines, for the selected
 * file: the hub-wide gate, the file's identity, and the file's verdict
 * (the read model's for the current file, the upload answer's otherwise).
 * The node's own eligibility (`ota_eligible`, reason codes) is the hub's
 * per-node assessment, which does not depend on the artifact
 * (operations.assess_node).
 */
export function availabilityFor(status: OtaStatus, entry: LibraryEntry): Pick<OtaStatus, "ota_support" | "current_firmware" | "current_firmware_ota_v1"> {
  if (entry.current) return status;
  return {
    ota_support: status.ota_support,
    current_firmware: { sha256: entry.sha256, version: entry.version, build_hash: entry.build_hash, file_size: entry.file_size, uploaded_at: entry.uploaded_at ?? "", changelog: entry.changelog },
    current_firmware_ota_v1: entry.verdict,
  };
}

/**
 * A node's entry against the selected file: `is_current` follows the hub's
 * label rule (ota/api.py get_ota_status) for that file. It only stands in
 * where the node reports no running image (`runsTargetArtifact`).
 */
export function nodeFor(node: OtaNodeStatus, entry: LibraryEntry): OtaNodeStatus {
  if (entry.current) return node;
  return { ...node, is_current: node.fw_version === entry.version && node.fw_build_hash === entry.build_hash };
}

/** Plain size words for Technical information. */
export function sizeWords(bytes: number): string {
  return bytes >= 1024 * 1024 ? `${(bytes / (1024 * 1024)).toFixed(1)} MB (${bytes.toLocaleString("en")} bytes)` : bytes >= 1024 ? `${(bytes / 1024).toFixed(1)} KB (${bytes.toLocaleString("en")} bytes)` : `${bytes} bytes`;
}

/** The free-text changelog as lines (the hub stores it verbatim). */
export function noteLines(changelog: string | null): string[] {
  return (changelog ?? "").split(/\r?\n/).map((l) => l.trim()).filter(Boolean);
}
