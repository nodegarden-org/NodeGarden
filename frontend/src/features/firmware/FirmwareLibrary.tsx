import { useEffect, type KeyboardEvent as ReactKeyboardEvent, type ReactNode } from "react";
import { Check, ChevronDown, CircleHelp, Cpu, Package, Sparkles, TriangleAlert, Usb, Wifi } from "lucide-react";
import { Button } from "../../design-system/primitives/Button";
import type { OtaStatus } from "../../api/firmware";
import { firmwareLabel, presentArtifactVerdict, shortSha } from "./otaPresentation";
import { plural } from "./firmwareModel";
import {
  noteLines, releaseOrder, searchLibrary, shaMatch, SHA_SEARCH_MIN, sizeWords,
  type FirmwareCard, type InstallKind, type Library, type LibraryEntry,
} from "./library";

/* ---------- The selected firmware: a modular card (the P3 Camera Setup composition) ---------- */

const INSTALL_ICON: Record<InstallKind, ReactNode> = {
  ota: <Wifi aria-hidden="true" />,
  usb_only: <Usb aria-hidden="true" />,
  not_checked: <CircleHelp aria-hidden="true" />,
  invalid: <TriangleAlert aria-hidden="true" />,
};

export function SelectedFirmware({ status, card, library, historical }: {
  status: OtaStatus;
  card: FirmwareCard;
  library: Library;
  historical: boolean;
}) {
  const entry = card.entry;
  const current = library.entries.find((e) => e.current) ?? null;
  return (
    <div
      className="hw-fwsel"
      data-artifact={card.state}
      data-install={card.install?.kind}
      data-role={entry ? (entry.current ? "current" : "stored") : undefined}
      data-older={card.older || undefined}
      data-historical={historical || undefined}
    >
      <div className="hw-fwsel__row hw-fwsel__row--main">
        <span className="hw-fwsel__icon" aria-hidden="true"><Package /></span>
        <div className="hw-fwsel__body">
          {entry
            ? (
                <>
                  <p className="hw-fwsel__version" data-version>{entry.version}</p>
                  <p className="hw-fwsel__context" data-context>{card.context}</p>
                  <p className="hw-fwsel__build">Build <span className="hw-mono" data-build>{entry.build_hash}</span></p>
                </>
              )
            : (
                <>
                  <p className="hw-fwsel__version hw-fwsel__version--none">{card.state === "none" ? "No firmware yet" : "Firmware unavailable"}</p>
                  <p className="hw-fwsel__context" data-context>{card.lead}</p>
                </>
              )}
        </div>
      </div>

      {card.install && (
        <div className="hw-fwsel__row" data-row="install" data-kind={card.install.kind}>
          <span className="hw-fwsel__icon" aria-hidden="true">{INSTALL_ICON[card.install.kind]}</span>
          <div className="hw-fwsel__body">
            <p className="hw-fwsel__title">{card.install.title}</p>
            <p className="hw-fwsel__text">{card.install.lead}</p>
          </div>
        </div>
      )}

      {entry && <WhatsNew entry={entry} />}

      {entry && (
        <details className="hw-fwsel__row hw-fwsel__more" data-row="technical">
          <summary>
            <span className="hw-fwsel__icon" aria-hidden="true"><Cpu /></span>
            <span className="hw-fwsel__title">Technical information</span>
            <ChevronDown aria-hidden="true" className="hw-more__chev" />
          </summary>
          <dl className="hw-dl hw-fwsel__facts" data-technical>
            <dt>Version</dt><dd>{entry.version}</dd>
            <dt>Build</dt><dd className="hw-mono">{entry.build_hash}</dd>
            <dt>SHA-256</dt><dd className="hw-mono hw-fwsha" data-sha>{entry.sha256}</dd>
            <dt>Size</dt><dd>{sizeWords(entry.file_size)}</dd>
            {entry.uploaded_at && <><dt>Uploaded</dt><dd>{dateWords(entry.uploaded_at)}</dd></>}
            <dt>Over-the-air check</dt>
            <dd>
              {entry.verdict
                ? (entry.verdict.compatible ? "Compatible" : presentArtifactVerdict(entry.verdict).label) + " · " + (entry.verdict.reason_code ?? "checked by your hub")
                : "Not checked"}
            </dd>
            <dt>Integrity</dt><dd>Checked each time the file is sent or installed.</dd>
            <dt>Firmware store</dt><dd>{storeWords(status)}</dd>
            <dt>Over-the-air updates</dt><dd>{status.ota_support.enabled ? "Enabled on this hub" : `Not enabled on this hub · ${status.ota_support.reason_code ?? "no reason given"}`}</dd>
            {!entry.current && <><dt>Your hub's current firmware</dt><dd>{current ? firmwareLabel(current.version, current.build_hash) : "None"}</dd></>}
          </dl>
        </details>
      )}
    </div>
  );
}

function storeWords(status: OtaStatus): string {
  const store = status.artifact_store;
  if (!store) return "Not reported";
  const words: Record<string, string> = { ok: "Healthy", degraded: "Conflicting records found", failed: "Check failed", not_run: "Not checked yet" };
  return `${words[store.state] ?? store.state}${store.conflicts.length ? ` · ${plural(store.conflicts.length, "conflict", "conflicts")}` : ""}`;
}

function dateWords(iso: string): string {
  const d = new Date(iso);
  if (!Number.isFinite(d.getTime())) return "Not reported";
  return `${d.getUTCDate()} ${["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][d.getUTCMonth()]} ${d.getUTCFullYear()}`;
}

/** Display the stored changelog without synthesizing release highlights. */
function WhatsNew({ entry }: { entry: LibraryEntry }) {
  const notes = noteLines(entry.changelog);
  if (!notes.length) {
    return (
      <div className="hw-fwsel__row" data-row="notes" data-notes="none">
        <span className="hw-fwsel__icon" aria-hidden="true"><Sparkles /></span>
        <div className="hw-fwsel__body">
          <p className="hw-fwsel__title">What's new</p>
          <p className="hw-fwsel__text">No release notes for this firmware.</p>
        </div>
      </div>
    );
  }
  return (
    <details className="hw-fwsel__row hw-fwsel__more" data-row="notes">
      <summary>
        <span className="hw-fwsel__icon" aria-hidden="true"><Sparkles /></span>
        <span className="hw-fwsel__title">What's new</span>
        <ChevronDown aria-hidden="true" className="hw-more__chev" />
      </summary>
      <div className="hw-fwnotes">
        <div className="hw-fwnotes__full">
          <p className="hw-fwnotes__label">Release notes</p>
          <ul className="hw-list">{notes.map((line, i) => <li key={i}>{line}</li>)}</ul>
        </div>
      </div>
    </details>
  );
}

/** The library's options, in order (the keyboard moves through them). */
function options(): HTMLElement[] {
  return [...document.querySelectorAll<HTMLElement>("#fw-library [data-fwopt]")];
}
function focusOption(i: number) {
  const all = options();
  all[Math.max(0, Math.min(i, all.length - 1))]?.focus();
}

/**
 * The Firmware Library (P4.2-OE3): the hub's stored files, beneath the
 * toolbar, found by version, build or SHA-256 and chosen by SHA-256 (the P3
 * pick treatment). Searching filters only this list and selects nothing;
 * a choice closes it. Nothing outside the hub's own library is listed.
 */
export function FirmwareLibrary({ library, query, selected, focusOnOpen, disabled, onChoose, onClearSearch, onLeave, onDismiss }: {
  library: Library;
  query: string;
  selected: string | null;
  /** Opened from the Library toggle: focus moves to the selected file. */
  focusOnOpen: boolean;
  disabled: boolean;
  onChoose: (sha: string) => void;
  onClearSearch: () => void;
  /** Up from the first file: back to the search field. */
  onLeave: () => void;
  /** Escape or Close: nothing chosen. */
  onDismiss: () => void;
}) {
  const current = library.entries.find((e) => e.current) ?? null;
  const matches = searchLibrary(library, query);
  const words = query.trim();
  const versions = new Map<string, number>();
  for (const e of library.entries) versions.set(e.version, (versions.get(e.version) ?? 0) + 1);
  useEffect(() => {
    if (!focusOnOpen) return;
    const all = options();
    (all.find((o) => o.getAttribute("aria-current") === "true") ?? all[0])?.focus();
  }, [focusOnOpen]);
  const onKey = (e: ReactKeyboardEvent<HTMLElement>) => {
    const all = options();
    const at = all.indexOf(document.activeElement as HTMLElement);
    if (e.key === "Escape") {
      e.preventDefault();
      onDismiss();
    } else if (at >= 0 && e.key === "ArrowDown") {
      e.preventDefault();
      focusOption(at + 1);
    } else if (at >= 0 && e.key === "ArrowUp") {
      e.preventDefault();
      if (at === 0) onLeave();
      else focusOption(at - 1);
    } else if (at >= 0 && e.key === "Home") {
      e.preventDefault();
      focusOption(0);
    } else if (at >= 0 && e.key === "End") {
      e.preventDefault();
      focusOption(all.length - 1);
    }
  };
  return (
    <div className="hw-fwlib" id="fw-library" role="region" aria-label="Firmware library" data-query={words || undefined} onKeyDown={onKey}>
      <p className="hw-fwlib__legend" aria-live="polite" data-results={matches.length}>
        {!library.entries.length
          ? "Firmware on your hub"
          : words
            ? matches.length ? `${plural(matches.length, "file matches", "files match")} “${words}”` : `No firmware matches “${words}”`
            : `Firmware on your hub · ${plural(library.entries.length, "file", "files")}`}
      </p>
      {!library.entries.length && (
        <p className="ngds-helper hw-fwlib__empty" data-empty="library">
          {library.listable ? "No firmware is stored on your hub yet. Upload adds one." : "Your hub isn't listing its stored firmware right now."}
        </p>
      )}
      {library.entries.length > 0 && matches.length === 0 && (
        <div className="hw-fwlib__empty" data-empty="search">
          <p className="ngds-helper">Search by version, build or SHA-256 (at least {SHA_SEARCH_MIN} characters of it).</p>
          <Button onClick={onClearSearch}>Clear search</Button>
        </div>
      )}
      {matches.length > 0 && (
        <ul className="hw-fwlib__list" role="list">
          {matches.map(({ entry: e, by }) => {
            const verdict = e.verdict ? presentArtifactVerdict(e.verdict) : null;
            const kind = verdict?.kind ?? "not_checked";
            const tag = kind === "ota" ? "Over the air" : verdict?.label ?? "Not checked";
            const TagIcon = kind === "ota" ? Wifi : kind === "usb_only" ? Usb : kind === "invalid" ? TriangleAlert : CircleHelp;
            const older = !e.current && current !== null && releaseOrder(e.version, current.version) === -1;
            const builds = versions.get(e.version) ?? 1;
            const hit = by === "sha" ? shaMatch(e.sha256, query) : null;
            const isSelected = selected === e.sha256;
            return (
              <li key={e.sha256}>
                <button
                  type="button"
                  className="hw-fwlib__item"
                  disabled={disabled}
                  data-fwopt
                  data-sha={e.sha256}
                  data-current={e.current || undefined}
                  data-by={by}
                  aria-current={isSelected ? "true" : undefined}
                  onClick={() => onChoose(e.sha256)}
                >
                  <span className="hw-fwlib__main">
                    <span className="hw-fwlib__version">{e.version}{isSelected && <span className="ngds-sr-only">, selected</span>}</span>
                    <span className="hw-fwlib__id" data-twin={builds > 1 || undefined}>Build <span className="hw-mono">{e.build_hash}</span> · SHA-256 <span className="hw-mono">{shortSha(e.sha256)}</span></span>
                    {hit && (
                      <span className="hw-fwlib__sha hw-mono" data-sha-match>
                        {e.sha256.slice(0, hit.start)}<mark>{e.sha256.slice(hit.start, hit.end)}</mark>{e.sha256.slice(hit.end)}
                      </span>
                    )}
                    <span className="hw-fwlib__tags">
                      <span className="hw-fwlib__tag" data-kind={kind === "usb_only" ? "usb" : kind}><TagIcon aria-hidden="true" />{tag}</span>
                      {e.current
                        ? <span className="hw-fwlib__tag" data-kind="current">Current on your hub</span>
                        : <span className="hw-fwlib__tag" data-kind="uploaded">{e.uploaded_at ? `Uploaded ${dateWords(e.uploaded_at)}` : "Uploaded earlier"}</span>}
                      {older && <span className="hw-fwlib__tag" data-kind="older">Older release</span>}
                      {builds > 1 && <span className="hw-fwlib__tag" data-kind="builds">{builds} builds of {e.version}</span>}
                    </span>
                  </span>
                  <span className="hw-fwlib__radio" aria-hidden="true"><Check /></span>
                </button>
              </li>
            );
          })}
        </ul>
      )}
      <div className="hw-fwlib__foot">
        <p className="ngds-helper hw-fwlib__note">Only firmware stored on your hub is listed. Choosing one changes nothing on your hub or your nodes.</p>
        <Button variant="secondary" onClick={onDismiss}>Close</Button>
      </div>
    </div>
  );
}
