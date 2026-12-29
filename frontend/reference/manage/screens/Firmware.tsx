/**
 * Firmware & OTA (UX W08.2; P4.2), the Hardware destination's second
 * view, on the fixture hub's canonical OTA read model (`GET /api/ota`).
 *
 *   #/hardware/firmware                    The selected firmware (library, P4.2-OE1), and the nodes in three groups
 *   #/hardware/firmware/upload             Adding firmware to the hub (it becomes the current firmware)
 *   #/hardware/firmware/review?nodes=…&fw=…  "Ready when you are.": nothing is sent before Update
 *   #/hardware/firmware/update?ops=…       The Living Update: one node (OperationStage, D-3) or many
 *   #/hardware/firmware/node/<id>          One node's update, outcome and recovery
 *   #/hardware/firmware/node/<id>/reinstall  USB reinstall through the P3 Hardware Entry (D-6)
 *
 * Truth stays with the hub: groups, reasons, recovery and every outcome
 * are its answer, arranged by ../model/firmware.ts and worded by
 * ../model/otaLiving.ts on the production OTA presentation. The request
 * is the production flow (otaRequestFlow.ts): built once on Update, the
 * SHA the review showed, one key per confirmation, the same key on retry.
 * The pages re-enter from the hub's state; the update page's address
 * names the hub's operations, never a browser record.
 */
import { useCallback, useEffect, useMemo, useReducer, useRef, useState, type KeyboardEvent as ReactKeyboardEvent, type ReactNode } from "react";
import { ArrowRight, Check, ChevronDown, CircleHelp, Cpu, FileUp, Info, Package, RotateCw, Sparkles, TriangleAlert, Upload, Usb, Wifi } from "lucide-react";
import {
  Button,
  ButtonLink,
  buttonClass,
  HardwareStatusAnchor,
  SchematicArt,
  StateNotice,
  TextAreaField,
  TextField,
  type HardwareStatus,
} from "../../../src/design-system";
import type { OtaNodeStatus, OtaOperationSummary, OtaStatus, OtaUpdateResponse, OtaUploadResponse } from "../../../src/api/firmware";
import { firmwareLabel, presentArtifactVerdict, presentReanchorRefusal, presentResult, shortSha } from "../../../src/features/firmware/otaPresentation";
import {
  IDLE,
  artifactChanged,
  buildUpdateRequest,
  classifyRequestError,
  countResults,
  newRequestKey,
  otaRequestReducer,
} from "../../../src/features/firmware/otaRequestFlow";
import type { ManagePageArgs } from "../../first/FirstExperience";
import { hub as p3 } from "../../first/hub";
import { pathOptions } from "../../first/model/hardware";
import { go } from "../../first/nav";
import { Title } from "../../first/screens/common";
import { PathCard } from "../../first/screens/Start";
import type { HardwarePath } from "../../first/session";
import { OperationStage, StageSymbol, type OperationEntry, type OperationSymbol } from "../../shared/OperationStage";
import { UPLOAD_FILES } from "../fixtures/otaScenarios";
import {
  MAX_UPDATE_NODES,
  batchCounts,
  batchHeadline,
  batchKind,
  batchSummary,
  confirmLabel,
  firmwareNodes,
  gateNotice,
  grouped,
  lastOutcome,
  lookOf,
  opStatus,
  plural,
  revalidate,
  reviewLabel,
  selectAllReady,
  summaryFromDetail,
  type FirmwareNode,
} from "../model/firmware";
import {
  firmwareCard,
  noteLines,
  releaseOrder,
  searchLibrary,
  selectedOf,
  shaMatch,
  SHA_SEARCH_MIN,
  sizeWords,
  type FirmwareCard,
  type InstallKind,
  type Library,
  type LibraryEntry,
} from "../model/library";
import { livingOta, nextStep, recoveryFor, technicalPhase, UNKNOWN_BLOCKS } from "../model/otaLiving";
import { useConfiguration } from "../configurationHub";
import { otaHub } from "../otaHub";
import { clockAt, fwMemory, useOtaRead, type OtaRead } from "./firmwareMemory";
import { HardwareHeader, HardwareToolbar } from "./HardwareHeader";
import { useHardwareSummary } from "./hardwareSummary";

const BASE = "#/hardware/firmware";
/** How long the reference takes to answer a request (so "Sending…" is visible). */
const SEND_MS = 450;

type Look = (nodeId: string) => ReturnType<typeof lookOf>;

/** A full-width link styled as a button (the Living Apply action column). */
function BlockLink({ variant, href, children, onClick }: { variant: "primary" | "secondary"; href: string; children: ReactNode; onClick?: () => void }) {
  return <a className={buttonClass(variant, { block: true })} href={href} onClick={onClick}>{children}</a>;
}

export function FirmwarePage({ args }: { args: ManagePageArgs }) {
  const read = useOtaRead(args.browserSession, args.state);
  const { nodes } = useConfiguration();
  const look: Look = useCallback((id: string) => lookOf(args.state, id, nodes[id]), [args.state, nodes]);
  const path = args.location.path;
  const node = /^\/hardware\/firmware\/node\/([^/]+)(\/reinstall)?$/.exec(path);
  if (path === "/hardware/firmware/upload") return <UploadPage read={read} />;
  if (path === "/hardware/firmware/review") return <Review key={args.location.params.nodes ?? ""} args={args} read={read} look={look} />;
  if (path === "/hardware/firmware/update") return <LivingUpdate key={args.location.params.ops ?? ""} args={args} read={read} look={look} />;
  if (node && node[2]) return <Reinstall key={node[1]} args={args} read={read} look={look} nodeId={decodeURIComponent(node[1])} />;
  if (node) return <NodeFocus key={node[1]} args={args} read={read} look={look} nodeId={decodeURIComponent(node[1])} opId={args.location.params.op ?? null} />;
  return <Overview args={args} read={read} look={look} />;
}

/* =====================================================================
 * Overview
 * ===================================================================== */

const EMPTY_LIBRARY: Library = { listable: false, entries: [] };

function Overview({ args, read, look }: { args: ManagePageArgs; read: OtaRead; look: Look }) {
  const session = args.browserSession;
  const summary = useHardwareSummary(args.state);
  const library = read.library ?? EMPTY_LIBRARY;
  // The selected firmware (P4.2-OE1): an explicit library choice, else the hub's current firmware.
  const [explicit, setExplicit] = useState<string | null>(() => fwMemory.firmware(session));
  const [gone, setGone] = useState<string | null>(null);
  const picked = selectedOf(library, explicit);
  if (read.live && read.status && picked.gone) {
    // A chosen file the library no longer lists: said aloud, never silently swapped.
    setGone(explicit);
    setExplicit(null);
  }
  const entry = read.status ? picked.entry : null;
  const card = read.status ? firmwareCard(read.status, library, entry) : null;
  const targetSha = card?.target?.sha256 ?? null;

  const remembered = fwMemory.selected(session);
  const [selected, setSelected] = useState<string[]>(() => remembered.ids);
  const [selectedFor, setSelectedFor] = useState<string | null>(() => remembered.sha);
  const [cleared, setCleared] = useState<{ from: string; to: string | null } | null>(null);
  const [dropped, setDropped] = useState<Array<{ id: string; name: string; why: string }>>([]);
  const [limitHit, setLimitHit] = useState(false);
  // The Firmware Library (P4.2-OE3): opened from Find firmware or the Library toggle, beneath the toolbar.
  const [libraryOpen, setLibraryOpen] = useState(false);
  const [query, setQuery] = useState("");
  const searchRef = useRef<HTMLInputElement>(null);
  const toggleRef = useRef<HTMLButtonElement>(null);
  const titleRef = useRef<HTMLHeadingElement>(null);
  const [openedBy, setOpenedBy] = useState<"search" | "toggle">("search");
  const nodes = useMemo(() => (read.status ? firmwareNodes(read.status, look, entry) : []), [read.status, look, entry]);
  const groups = grouped(nodes);

  // A node selection belongs to the firmware it was made for: another file (chosen here, or the
  // hub's current firmware changing under it) clears it, said aloud. Nothing carries over.
  if (read.status && selectedFor !== targetSha) {
    if (selected.length) {
      const was = library.entries.find((e) => e.sha256 === selectedFor);
      setCleared({ from: was ? firmwareLabel(was.version, was.build_hash) : "another firmware", to: entry ? firmwareLabel(entry.version, entry.build_hash) : null });
      setSelected([]);
      setDropped([]);
      setLimitHit(false);
    }
    setSelectedFor(targetSha);
  }

  // Each new hub answer: a node that is no longer ready leaves the selection, said aloud.
  // Nothing is ever added, so a node that becomes ready again stays unselected.
  const [checked, setChecked] = useState<readonly FirmwareNode[] | null>(null);
  if (read.live && read.status && checked !== nodes && selectedFor === targetSha) {
    setChecked(nodes);
    const r = revalidate(selected, nodes);
    if (r.dropped.length) {
      setSelected(r.kept);
      setDropped([...dropped.filter((x) => !r.dropped.some((y) => y.id === x.id)), ...r.dropped]);
    }
  }
  // The selection and the chosen file outlive a visit to a node (this page load only, OD-P42-1).
  useEffect(() => { fwMemory.setSelected(session, selectedFor, selected); }, [session, selectedFor, selected]);
  useEffect(() => { fwMemory.setFirmware(session, explicit); }, [session, explicit]);

  // The one Hardware header (P4.2-OE2): the Nodes view's composition, from the same Fleet answer.
  const head = <HardwareHeader view="firmware" counts={summary.counts} historical={summary.historical} attention={{ view: "firmware" }} addNode={args.addNode} />;

  if (!read.status || !card) {
    return (
      <div className="ref-workspace ref-workshop ref-fw" data-firmware="no-answer">
        {head}
        <StateNotice kind="unavailable" title="Hub unavailable">Your hub isn't answering, and this browser has no earlier answer. Nothing about firmware is shown until it answers again.</StateNotice>
      </div>
    );
  }

  const status = read.status;
  const gate = gateNotice(status);
  const historical = !read.live;
  const toggle = (id: string) => {
    if (selected.includes(id)) {
      setSelected(selected.filter((x) => x !== id));
      setLimitHit(false);
      return;
    }
    if (selected.length >= MAX_UPDATE_NODES) {
      setLimitHit(true);
      return;
    }
    setSelected([...selected, id]);
  };
  // Choosing is explicit: it closes the library, clears the search and lands on the selected firmware.
  // The same SHA-256 keeps the node selection; another one clears it (above), said aloud.
  const choose = (sha: string) => {
    const chosen = library.entries.find((e) => e.sha256 === sha);
    setExplicit(chosen && !chosen.current ? sha : null);
    setGone(null);
    fwMemory.markChosen(session);
    setLibraryOpen(false);
    setQuery("");
    titleRef.current?.focus();
  };
  const canBrowse = !historical;
  const openLibrary = (from: "search" | "toggle") => {
    if (!canBrowse) return;
    setOpenedBy(from);
    setLibraryOpen(true);
  };
  // Cancelling keeps the selection as it was; focus goes back to what opened the library.
  const dismiss = (restore: boolean) => {
    setLibraryOpen(false);
    setQuery("");
    if (restore) (openedBy === "toggle" ? toggleRef : searchRef).current?.focus();
  };
  const all = selectAllReady(nodes);
  const showReady = !gate && card.target !== null;
  const reviewHref = `${BASE}/review?nodes=${selected.map(encodeURIComponent).join(",")}&fw=${targetSha ?? ""}`;

  return (
    <div className="ref-workspace ref-workshop ref-fw" data-firmware="overview" data-historical={historical || undefined} data-selecting={selected.length > 0 || undefined} data-selected-sha={entry?.sha256}>
      {head}
      {historical && (
        <StateNotice kind="unavailable" title="Hub unavailable · showing the last answer">
          This is what your hub reported at {clockAt(read.at)}. Nothing here is current, and nothing can be updated or uploaded, until it answers again.
        </StateNotice>
      )}

      <HardwareToolbar
        label="Find firmware"
        placeholder="Find firmware"
        inputRef={searchRef}
        search={{
          value: query,
          disabled: !canBrowse,
          "aria-controls": "fw-library",
          onClick: () => openLibrary("search"),
          onChange: (e) => {
            setQuery(e.target.value);
            if (!libraryOpen) openLibrary("search");
          },
          onKeyDown: (e) => {
            if (e.key === "Escape" && (libraryOpen || query)) {
              e.preventDefault();
              dismiss(false);
            } else if (e.key === "ArrowDown" || e.key === "Enter") {
              e.preventDefault();
              if (!libraryOpen) openLibrary("search");
              else if (e.key === "ArrowDown") focusOption(0);
            }
          },
        }}
        action={historical
          ? <button type="button" className="ref-hwfilter" data-action="upload" aria-label="Upload firmware" disabled><Upload aria-hidden="true" /></button>
          : <a className="ref-hwfilter" data-action="upload" href={`${BASE}/upload`} aria-label="Upload firmware" title="Upload firmware"><Upload aria-hidden="true" /></a>}
      >
        {libraryOpen && (
          <FirmwareLibrary
            library={library}
            query={query}
            selected={entry?.sha256 ?? null}
            focusOnOpen={openedBy === "toggle"}
            onChoose={choose}
            onClearSearch={() => { setQuery(""); searchRef.current?.focus(); }}
            onLeave={() => searchRef.current?.focus()}
            onDismiss={() => dismiss(true)}
          />
        )}
      </HardwareToolbar>

      <section className="ref-fw__group ref-fw__selected" aria-labelledby="fw-sel-title" data-group="selected">
        <div className="ref-fw__grouphead">
          <h2 id="fw-sel-title" className="ref-section__title" tabIndex={-1} ref={titleRef}>Selected firmware</h2>
          <button
            type="button"
            ref={toggleRef}
            className="ref-sectionaction ref-fwlibtoggle"
            aria-expanded={libraryOpen}
            aria-controls="fw-library"
            disabled={!canBrowse}
            onClick={() => (libraryOpen ? dismiss(false) : openLibrary("toggle"))}
          >
            Library<ChevronDown aria-hidden="true" className="ref-fwlibtoggle__chev" />
          </button>
        </div>
        <SelectedFirmware status={status} card={card} library={library} historical={historical} />
      </section>
      {gate && <StateNotice kind="info" title={gate.title} live={false}>{gate.body}</StateNotice>}
      {gone && (
        <StateNotice kind="info" title="The firmware you chose isn't listed any more" action={<Button onClick={() => setGone(null)}>OK</Button>}>
          Your hub doesn't list it now, so your hub's current firmware is selected again. Nothing was sent.
        </StateNotice>
      )}
      {cleared && (
        <StateNotice kind="info" title="Your node selection was cleared" action={<Button onClick={() => setCleared(null)}>OK</Button>}>
          It was for firmware {cleared.from}{cleared.to ? `; the selected firmware is now ${cleared.to}` : ""}. Nothing was sent, and no node was selected for you.
        </StateNotice>
      )}
      {dropped.length > 0 && (
        <StateNotice
          kind="info"
          title={dropped.length === 1 ? `${dropped[0].name} left your selection` : `${dropped.length} nodes left your selection`}
          action={<Button onClick={() => setDropped([])}>OK</Button>}
        >
          <span className="ref-fwdropped">
            {dropped.map((d) => <span key={d.id}><strong>{d.name}</strong>: {d.why}</span>)}
          </span>
          {" "}Nothing else was added to it.
        </StateNotice>
      )}

      {groups.updating.length > 0 && (
        <section className="ref-section ref-fw__group" aria-labelledby="fw-updating" data-group="updating">
          <h2 id="fw-updating" className="ref-section__title">Updating <span className="ngds-helper">{groups.updating.length}</span></h2>
          <ul className="ref-fwgrid" role="list">
            {groups.updating.map((n) => <li key={n.id}><LinkCard node={n} historical={historical} /></li>)}
          </ul>
        </section>
      )}

      {showReady && (
        <section className="ref-section ref-fw__group" aria-labelledby="fw-ready" data-group="ready">
          <div className="ref-fw__grouphead">
            <h2 id="fw-ready" className="ref-section__title">Ready to update <span className="ngds-helper">{groups.ready.length}</span></h2>
            {/* A compact section action in the Library's style (P4.2-OE3): Select all ready, or Clear selection once any node is selected. */}
            {groups.ready.length > 1 && !historical && (
              selected.length > 0
                ? <button type="button" className="ref-sectionaction" data-action="clear" onClick={() => { setSelected([]); setLimitHit(false); }}>Clear selection</button>
                : <button type="button" className="ref-sectionaction" data-action="select-all" onClick={() => { setSelected(all.ids); setLimitHit(all.capped); }}>Select all ready</button>
            )}
          </div>
          {groups.ready.length === 0
            ? (
                <p className="ngds-helper ref-fw__empty" data-empty="ready">
                  {groups.updating.length > 0 ? "No other node is ready right now." : "No node is ready to update right now."} The reasons are under {groups.other.length ? "Other nodes" : "each node"}.
                </p>
              )
            : (
                <>
                  <p className="ngds-helper">Choose the nodes to update to {entry ? firmwareLabel(entry.version, entry.build_hash) : "this firmware"}. Nothing is sent until you review and confirm.</p>
                  <ul className="ref-fwgrid" role="list" aria-label="Ready to update">
                    {groups.ready.map((n) => (
                      <li key={n.id}>
                        <SelectCard node={n} selected={selected.includes(n.id)} disabled={historical} onToggle={() => toggle(n.id)} />
                        <LastOutcomeLink node={n} />
                      </li>
                    ))}
                  </ul>
                </>
              )}
          {limitHit && <p className="ngds-helper" role="status" data-limit>An update takes at most {MAX_UPDATE_NODES} nodes at a time.</p>}
        </section>
      )}

      {groups.other.length > 0 && (
        <section className="ref-section ref-fw__group" aria-labelledby="fw-other" data-group="other">
          <h2 id="fw-other" className="ref-section__title">Other nodes <span className="ngds-helper">{groups.other.length}</span></h2>
          <ul className="ref-fwgrid" role="list">
            {groups.other.map((n) => <li key={n.id}><OtherCard node={n} historical={historical} /></li>)}
          </ul>
        </section>
      )}

      {nodes.length === 0 && <StateNotice kind="empty" title="No nodes yet" live={false}>Once a node is set up, its firmware shows here.</StateNotice>}

      {/* The selection's action, in reach while there is a selection; the count is announced. */}
      <p className="ngds-sr-only" aria-live="polite" data-selection-count>{showReady && groups.ready.length ? (selected.length ? plural(selected.length, "node selected", "nodes selected") : "No node selected") : ""}</p>
      {showReady && selected.length > 0 && (
        <div className="ref-fwbar" data-count={selected.length}>
          <p className="ref-fwbar__count">{plural(selected.length, "node selected", "nodes selected")}</p>
          <Button variant="primary" disabled={historical} onClick={() => go(reviewHref)}>
            {reviewLabel(selected.length)}
          </Button>
        </div>
      )}
    </div>
  );
}

/* ---------- The selected firmware: a modular card (the P3 Camera Setup composition) ---------- */

const INSTALL_ICON: Record<InstallKind, ReactNode> = {
  ota: <Wifi aria-hidden="true" />,
  usb_only: <Usb aria-hidden="true" />,
  not_checked: <CircleHelp aria-hidden="true" />,
  invalid: <TriangleAlert aria-hidden="true" />,
};

function SelectedFirmware({ status, card, library, historical }: {
  status: OtaStatus;
  card: FirmwareCard;
  library: Library;
  historical: boolean;
}) {
  const entry = card.entry;
  const current = library.entries.find((e) => e.current) ?? null;
  return (
    <div
      className="ref-fwsel"
      data-artifact={card.state}
      data-install={card.install?.kind}
      data-role={entry ? (entry.current ? "current" : "stored") : undefined}
      data-older={card.older || undefined}
      data-historical={historical || undefined}
    >
      <div className="ref-fwsel__row ref-fwsel__row--main">
        <span className="ref-fwsel__icon" aria-hidden="true"><Package /></span>
        <div className="ref-fwsel__body">
          {entry
            ? (
                <>
                  <p className="ref-fwsel__version" data-version>{entry.version}</p>
                  <p className="ref-fwsel__context" data-context>{card.context}</p>
                  <p className="ref-fwsel__build">Build <span className="ref-mono" data-build>{entry.build_hash}</span></p>
                </>
              )
            : (
                <>
                  <p className="ref-fwsel__version ref-fwsel__version--none">{card.state === "none" ? "No firmware yet" : "Firmware unavailable"}</p>
                  <p className="ref-fwsel__context" data-context>{card.lead}</p>
                </>
              )}
        </div>
      </div>

      {card.install && (
        <div className="ref-fwsel__row" data-row="install" data-kind={card.install.kind}>
          <span className="ref-fwsel__icon" aria-hidden="true">{INSTALL_ICON[card.install.kind]}</span>
          <div className="ref-fwsel__body">
            <p className="ref-fwsel__title">{card.install.title}</p>
            <p className="ref-fwsel__text">{card.install.lead}</p>
          </div>
        </div>
      )}

      {entry && <WhatsNew entry={entry} />}

      {entry && (
        <details className="ref-fwsel__row ref-fwsel__more" data-row="technical">
          <summary>
            <span className="ref-fwsel__icon" aria-hidden="true"><Cpu /></span>
            <span className="ref-fwsel__title">Technical information</span>
            <ChevronDown aria-hidden="true" className="ref-more__chev" />
          </summary>
          <dl className="ref-dl ref-fwsel__facts" data-technical>
            <dt>Version</dt><dd>{entry.version}</dd>
            <dt>Build</dt><dd className="ref-mono">{entry.build_hash}</dd>
            <dt>SHA-256</dt><dd className="ref-mono ref-fwsha" data-sha>{entry.sha256}</dd>
            <dt>Size</dt><dd>{sizeWords(entry.file_size)}</dd>
            {entry.uploaded_at && <><dt>Uploaded</dt><dd>{dateWords(entry.uploaded_at)}</dd></>}
            <dt>Over-the-air check</dt>
            <dd data-verdict-source={entry.verdictSource}>
              {entry.verdict ? (entry.verdict.compatible ? "Compatible" : `Not compatible · ${entry.verdict.reason_code ?? "no reason given"}`) : "Not checked"}
              {" · "}
              {entry.verdictSource === "current" ? "your hub's check of its current firmware" : "your hub's check when the file was uploaded; every update request checks it again"}
            </dd>
            <dt>Integrity</dt><dd>{entry.current && status.current_firmware_integrity === "not_established" ? "Checked each time the file is sent or installed (not by this overview)" : "Checked each time the file is sent or installed"}</dd>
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
  return `${d.getUTCDate()} ${["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][d.getUTCMonth()]} ${d.getUTCFullYear()}`;
}

/** "What's new": optional highlights and the hub's free-text notes; said unobtrusively when there are none. */
function WhatsNew({ entry }: { entry: LibraryEntry }) {
  const lines = noteLines(entry.changelog);
  // The fixture's notes begin with their own marker line; it is shown as the marker, not as a note.
  const illustrative = lines[0] === "Illustrative reference notes.";
  const notes = illustrative ? lines.slice(1) : lines;
  if (!notes.length && !entry.highlights?.length) {
    return (
      <div className="ref-fwsel__row" data-row="notes" data-notes="none">
        <span className="ref-fwsel__icon" aria-hidden="true"><Sparkles /></span>
        <div className="ref-fwsel__body">
          <p className="ref-fwsel__title">What's new</p>
          <p className="ref-fwsel__text">No release notes for this firmware.</p>
        </div>
      </div>
    );
  }
  return (
    <details className="ref-fwsel__row ref-fwsel__more" data-row="notes">
      <summary>
        <span className="ref-fwsel__icon" aria-hidden="true"><Sparkles /></span>
        <span className="ref-fwsel__title">What's new</span>
        <ChevronDown aria-hidden="true" className="ref-more__chev" />
      </summary>
      <div className="ref-fwnotes">
        {(illustrative || entry.highlights) && <p className="ref-fwnotes__marker" data-illustrative>Illustrative reference notes</p>}
        {entry.highlights && entry.highlights.length > 0 && (
          <ul className="ref-fwnotes__highlights" aria-label="Highlights">
            {entry.highlights.map((h) => <li key={h}><Check aria-hidden="true" /> {h}</li>)}
          </ul>
        )}
        {notes.length > 0 && (
          <div className="ref-fwnotes__full">
            <p className="ref-fwnotes__label">Release notes</p>
            <ul className="ref-list">{notes.map((l) => <li key={l}>{l}</li>)}</ul>
          </div>
        )}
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
export function FirmwareLibrary({ library, query, selected, focusOnOpen, onChoose, onClearSearch, onLeave, onDismiss }: {
  library: Library;
  query: string;
  selected: string | null;
  /** Opened from the Library toggle: focus moves to the selected file. */
  focusOnOpen: boolean;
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
    // Only when it opens.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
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
    <div className="ref-fwlib" id="fw-library" role="region" aria-label="Firmware library" data-query={words || undefined} onKeyDown={onKey}>
      <p className="ref-fwlib__legend" aria-live="polite" data-results={matches.length}>
        {!library.entries.length
          ? "Firmware on your hub"
          : words
            ? matches.length ? `${plural(matches.length, "file matches", "files match")} “${words}”` : `No firmware matches “${words}”`
            : `Firmware on your hub · ${plural(library.entries.length, "file", "files")}`}
      </p>
      {!library.entries.length && (
        <p className="ngds-helper ref-fwlib__empty" data-empty="library">
          {library.listable ? "No firmware is stored on your hub yet. Upload adds one." : "Your hub isn't listing its stored firmware right now."}
        </p>
      )}
      {library.entries.length > 0 && matches.length === 0 && (
        <div className="ref-fwlib__empty" data-empty="search">
          <p className="ngds-helper">Search by version, build or SHA-256 (at least {SHA_SEARCH_MIN} characters of it).</p>
          <Button onClick={onClearSearch}>Clear search</Button>
        </div>
      )}
      {matches.length > 0 && (
        <ul className="ref-fwlib__list" role="list">
          {matches.map(({ entry: e, by }) => {
            const verdict = e.verdict ? presentArtifactVerdict(e.verdict) : null;
            const ota = verdict?.kind === "ota";
            const older = !e.current && current !== null && releaseOrder(e.version, current.version) === -1;
            const builds = versions.get(e.version) ?? 1;
            const hit = by === "sha" ? shaMatch(e.sha256, query) : null;
            const isSelected = selected === e.sha256;
            return (
              <li key={e.sha256}>
                <button
                  type="button"
                  className="ref-fwlib__item"
                  data-fwopt
                  data-sha={e.sha256}
                  data-current={e.current || undefined}
                  data-by={by}
                  aria-current={isSelected ? "true" : undefined}
                  onClick={() => onChoose(e.sha256)}
                >
                  <span className="ref-fwlib__main">
                    <span className="ref-fwlib__version">{e.version}{isSelected && <span className="ngds-sr-only">, selected</span>}</span>
                    <span className="ref-fwlib__id" data-twin={builds > 1 || undefined}>Build <span className="ref-mono">{e.build_hash}</span> · SHA-256 <span className="ref-mono">{shortSha(e.sha256)}</span></span>
                    {hit && (
                      <span className="ref-fwlib__sha ref-mono" data-sha-match>
                        {e.sha256.slice(0, hit.start)}<mark>{e.sha256.slice(hit.start, hit.end)}</mark>{e.sha256.slice(hit.end)}
                      </span>
                    )}
                    <span className="ref-fwlib__tags">
                      <span className="ref-fwlib__tag" data-kind={ota ? "ota" : verdict ? "usb" : "not_checked"}>{ota ? <Wifi aria-hidden="true" /> : verdict ? <Usb aria-hidden="true" /> : <CircleHelp aria-hidden="true" />}{ota ? "Over the air" : verdict ? "USB only" : "Not checked"}</span>
                      {e.current
                        ? <span className="ref-fwlib__tag" data-kind="current">Current on your hub</span>
                        : <span className="ref-fwlib__tag" data-kind="uploaded">{e.uploaded_at ? `Uploaded ${dateWords(e.uploaded_at)}` : "Uploaded earlier"}</span>}
                      {older && <span className="ref-fwlib__tag" data-kind="older">Older release</span>}
                      {builds > 1 && <span className="ref-fwlib__tag" data-kind="builds">{builds} builds of {e.version}</span>}
                    </span>
                  </span>
                  <span className="ref-fwlib__radio" aria-hidden="true"><Check /></span>
                </button>
              </li>
            );
          })}
        </ul>
      )}
      <div className="ref-fwlib__foot">
        <p className="ngds-helper ref-fwlib__note">Only firmware stored on your hub is listed. Choosing one changes nothing on your hub or your nodes.</p>
        <Button variant="secondary" onClick={onDismiss}>Close</Button>
      </div>
    </div>
  );
}

/** A ready node: the whole card is the selection (P3 selection treatment); its status anchor stays its own. */
function SelectCard({ node, selected, disabled, onToggle }: { node: FirmwareNode; selected: boolean; disabled: boolean; onToggle: () => void }) {
  const id = `fw-sel-${node.id}`;
  return (
    <button
      type="button"
      className="ref-fwcard ref-fwcard--select"
      data-node={node.id}
      data-tone={node.status.tone}
      aria-pressed={selected}
      aria-labelledby={`${id}-name`}
      aria-describedby={`${id}-ver ${id}-state`}
      disabled={disabled}
      onClick={onToggle}
    >
      <span className="ref-fwcard__anchor"><HardwareStatusAnchor art={node.art} status={node.status} /></span>
      <span className="ref-fwcard__main">
        <span className="ref-fwcard__name" id={`${id}-name`}>{node.name}</span>
        <Place node={node} />
        <Versions node={node} id={`${id}-ver`} />
        <span className="ref-fwcard__state" id={`${id}-state`}>{node.status.text}</span>
      </span>
      <span className="ref-fwcard__mark" aria-hidden="true">{selected && <Check />}</span>
    </button>
  );
}

/** An updating node: opens its Living Update. */
function LinkCard({ node, historical }: { node: FirmwareNode; historical: boolean }) {
  const status = historical ? { ...node.status, tone: "neutral" as const, symbol: "history" as const } : node.status;
  return (
    <a className="ref-fwcard ref-fwcard--link" href={`${BASE}/node/${encodeURIComponent(node.id)}`} data-node={node.id} data-tone={status.tone}>
      <span className="ref-fwcard__anchor"><HardwareStatusAnchor art={node.art} status={status} historical={historical} /></span>
      <span className="ref-fwcard__main">
        <span className="ref-fwcard__name">{node.name}</span>
        <Place node={node} />
        <Versions node={node} />
        <span className="ref-fwcard__state">{historical ? `Last known: ${node.status.text.toLowerCase()}` : node.line}</span>
      </span>
    </a>
  );
}

/** A node that can't be updated now: its real reason; it opens only where there is something to see or do. */
function OtherCard({ node, historical }: { node: FirmwareNode; historical: boolean }) {
  const opens = !historical && (node.recovery.kind === "reanchor" || node.recovery.kind === "usb_reinstall" || node.recovery.kind === "reanchor_refused" || node.op !== null);
  const inner = (
    <>
      <span className="ref-fwcard__anchor"><HardwareStatusAnchor art={node.art} status={node.status} historical={historical} /></span>
      <span className="ref-fwcard__main">
        <span className="ref-fwcard__name">{node.name}</span>
        <Place node={node} />
        <span className="ref-fwcard__versions"><span className="ngds-sr-only">Runs </span><span>{node.from}</span></span>
        <span className="ref-fwcard__state">{node.status.text}</span>
        <span className="ref-fwcard__why">{node.line}{node.reasons.length > 1 ? ` (+${node.reasons.length - 1} more)` : ""}</span>
      </span>
    </>
  );
  return opens
    ? <a className="ref-fwcard ref-fwcard--link" href={`${BASE}/node/${encodeURIComponent(node.id)}`} data-node={node.id} data-tone={node.status.tone}>{inner}</a>
    : <div className="ref-fwcard" data-node={node.id} data-tone={node.status.tone}>{inner}</div>;
}

function Place({ node }: { node: FirmwareNode }) {
  return node.garden ? <span className="ref-fwcard__place">{node.garden}{node.system ? ` · ${node.system}` : ""}</span> : null;
}

function Versions({ node, id }: { node: FirmwareNode; id?: string }) {
  return (
    <span className="ref-fwcard__versions" id={id}>
      <span>{node.from}</span>
      {node.to && <><ArrowRight aria-hidden="true" /><span className="ngds-sr-only"> to </span><span className="ref-fwcard__to">{node.to}</span></>}
    </span>
  );
}

/** A finished update that did not succeed, beside the card (never inside the selection button). */
function LastOutcomeLink({ node }: { node: FirmwareNode }) {
  const last = lastOutcome(node);
  if (!last) return null;
  return (
    <a className="ref-fwcard__last" href={`${BASE}/node/${encodeURIComponent(node.id)}`}>
      Last update: {opStatus(last).text.toLowerCase()}<span className="ngds-sr-only"> on {node.name}</span>
    </a>
  );
}

/* =====================================================================
 * Upload — adding firmware to the hub (P4.2-OE1)
 * ===================================================================== */

/**
 * The hub's upload contract (ota/api.py `upload_firmware`): a file with its
 * version and build labels (both required; the hub reads no labels out of
 * the file, it checks the file against them) and optional free-text notes.
 * An accepted file becomes the hub's CURRENT firmware. The answer carries
 * the hub's early over-the-air verdict. Reference: the file is chosen by
 * the band, never read, and the answer is the hub's recorded one.
 */
function UploadPage({ read }: { read: OtaRead }) {
  const { choice, answerable } = otaHub.uploadChoice();
  const file = UPLOAD_FILES[choice];
  const [chosen, setChosen] = useState<string | null>(null);
  const [version, setVersion] = useState("");
  const [build, setBuild] = useState("");
  const [notes, setNotes] = useState("");
  const [tried, setTried] = useState(false);
  const [phase, setPhase] = useState<"form" | "sending" | "accepted" | "refused" | "lost" | "no_answer">("form");
  const [accepted, setAccepted] = useState<OtaUploadResponse | null>(null);
  const [refusal, setRefusal] = useState<string | null>(null);
  const titleRef = useRef<HTMLHeadingElement>(null);
  useEffect(() => { if (phase !== "form" && phase !== "sending") titleRef.current?.focus({ preventScroll: true }); }, [phase]);
  // The band chose another reference file: the earlier choice no longer stands.
  const [fileFor, setFileFor] = useState(choice);
  if (fileFor !== choice) {
    setFileFor(choice);
    setChosen(null);
  }

  const versionError = tried && !version.trim() ? "Enter the firmware's version." : undefined;
  const buildError = tried && !build.trim() ? "Enter the firmware's build." : undefined;
  const fileError = tried && !chosen;
  const current = read.status?.current_firmware ?? null;

  const send = () => {
    setTried(true);
    if (!chosen || !version.trim() || !build.trim()) return;
    if (version.trim() !== file.version || build.trim() !== file.build || !answerable) {
      // Reference only: the fixture hub has its recorded answer for this file under its own labels.
      setPhase("no_answer");
      return;
    }
    setPhase("sending");
    window.setTimeout(() => {
      const answer = otaHub.upload({ changelog: notes.trim() || null });
      if (answer.ok) {
        setAccepted(answer.body);
        setPhase("accepted");
      } else if (answer.error.kind === "network") {
        setPhase("lost");
      } else {
        setRefusal(answer.error.message);
        setPhase("refused");
      }
    }, SEND_MS);
  };
  const again = () => {
    setPhase("form");
    setChosen(null);
    setTried(false);
    setRefusal(null);
  };

  const hero = (
    <div className="ref-hero ref-fwintro__hero ref-fwupload__hero" data-tone="firmware" aria-hidden="true">
      <span className="ref-hero__art"><SchematicArt art="node" decorative /></span>
      <span className="ref-fwintro__badge">{phase === "accepted" ? <Check /> : <Upload />}</span>
    </div>
  );

  if (phase === "accepted" && accepted) {
    const verdict = presentArtifactVerdict(accepted.ota_v1);
    const ota = verdict.kind === "ota";
    return (
      <div className="ref-workspace ref-narrow ref-fwupload" data-firmware="upload" data-upload="accepted" data-verdict={verdict.kind}>
        {hero}
        <div className="ref-title ref-fwupload__title">
          <h1 id="page-title" ref={titleRef} tabIndex={-1} className="ref-title__h">Added to your hub.</h1>
          <p className="ref-title__lead">Firmware {accepted.version} is now your hub's current firmware. Nodes keep the firmware they run until you update them.</p>
        </div>
        <div className="ref-fwsel" data-install={ota ? "ota" : "usb_only"}>
          <div className="ref-fwsel__row ref-fwsel__row--main">
            <span className="ref-fwsel__icon" aria-hidden="true"><Package /></span>
            <div className="ref-fwsel__body">
              <p className="ref-fwsel__label">Your hub's current firmware</p>
              <p className="ref-fwsel__version">{accepted.version}</p>
              <p className="ref-fwsel__context ref-mono">{accepted.build_hash} · {shortSha(accepted.sha256)}</p>
            </div>
          </div>
          <div className="ref-fwsel__row" data-row="install" data-kind={ota ? "ota" : "usb_only"}>
            <span className="ref-fwsel__icon" aria-hidden="true">{ota ? <Wifi /> : <Usb />}</span>
            <div className="ref-fwsel__body">
              <p className="ref-fwsel__title">{ota ? "Installs over the air" : "Installs over USB only"}</p>
              <p className="ref-fwsel__text">{ota ? "Your hub found its over-the-air identity, and checks the file again before every update." : verdict.reason?.message ?? verdict.message}</p>
            </div>
          </div>
        </div>
        <details className="ref-more ref-more--center">
          <summary><Info aria-hidden="true" className="ref-more__icon" /> Technical details <ChevronDown aria-hidden="true" className="ref-more__chev" /></summary>
          <dl className="ref-dl" data-technical>
            <dt>SHA-256</dt><dd className="ref-mono ref-fwsha" data-sha>{accepted.sha256}</dd>
            <dt>Size</dt><dd>{sizeWords(accepted.file_size)}</dd>
            <dt>Before this upload</dt><dd>{accepted.previous_version ?? "No firmware"}</dd>
            <dt>Nodes on other firmware</dt><dd>{accepted.nodes_outdated}</dd>
            <dt>Over-the-air check</dt><dd>{accepted.ota_v1.compatible ? "Compatible" : `Not compatible · ${accepted.ota_v1.reason_code}`} · the upload's early check</dd>
          </dl>
        </details>
        <div className="ref-done__actions">
          <BlockLink variant="primary" href={BASE}>Back to firmware</BlockLink>
        </div>
      </div>
    );
  }

  return (
    <div className="ref-workspace ref-narrow ref-fwupload" data-firmware="upload" data-upload={phase}>
      {hero}
      <div className="ref-title ref-fwupload__title">
        <h1 id="page-title" ref={titleRef} tabIndex={-1} className="ref-title__h">{phase === "refused" ? "Your hub didn't add this file." : phase === "lost" ? "Your hub didn't answer." : "Add firmware to your hub."}</h1>
        <p className="ref-title__lead">
          {phase === "refused"
            ? "Nothing changed on your hub."
            : phase === "lost"
              ? "The file may or may not have arrived. The firmware page shows what your hub has now."
              : "Your hub checks the file, keeps it, and makes it the firmware it offers. Nodes keep what they run until you update them."}
        </p>
      </div>

      {phase === "refused" && refusal && (
        <StateNotice kind="error" title="Your hub's answer" live={false}>{refusal}</StateNotice>
      )}
      {phase === "lost" && (
        <StateNotice kind="unavailable" title="No answer from your hub" live={false}>Uploading again is safe: the same file under the same labels is kept once.</StateNotice>
      )}

      {(phase === "form" || phase === "sending" || phase === "no_answer") && (
        <form className="ref-fwupload__form" onSubmit={(e) => { e.preventDefault(); send(); }} noValidate>
          <div className="ref-fwupload__file" data-chosen={chosen ? "" : undefined} data-error={fileError || undefined}>
            {chosen
              ? (
                  <p className="ref-fwupload__filename"><FileUp aria-hidden="true" /> <span className="ref-mono">{chosen}</span></p>
                )
              : (
                  <p className="ref-fwupload__filename ref-fwupload__filename--none"><FileUp aria-hidden="true" /> No file chosen</p>
                )}
            <Button variant="secondary" disabled={phase === "sending" || !read.live} onClick={() => setChosen(file.file)}>{chosen ? "Choose another file" : "Choose a file"}</Button>
            {fileError && <p className="ngds-field__error" role="alert">Choose the firmware file to add.</p>}
          </div>
          <p className="ref-fwupload__reference" data-reference>
            Reference: no file is read. "Choose a file" picks <span className="ref-mono">{file.file}</span> (version {file.version}, build {file.build}), and your hub's recorded answer for it follows.{" "}
            <button type="button" className="ref-link" onClick={() => { setVersion(file.version); setBuild(file.build); }}>Fill in its labels</button>
          </p>
          <div className="ref-fwupload__labels">
            <TextField label="Version" value={version} onChange={(e) => setVersion(e.target.value)} error={versionError} autoComplete="off" spellCheck={false} />
            <TextField label="Build" value={build} onChange={(e) => setBuild(e.target.value)} error={buildError} autoComplete="off" spellCheck={false} helper="As your build names it. Your hub checks the file against both." />
          </div>
          <TextAreaField label="Release notes (optional)" value={notes} onChange={(e) => setNotes(e.target.value)} rows={3} helper="Shown under What's new." />
          {phase === "no_answer" && (
            <StateNotice kind="info" title="No recorded answer for this" live={false}>
              Reference only: this fixture hub has your hub's answer for {file.file} under version {file.version}, build {file.build}{answerable ? "" : ", and only where your hub holds its own 0.2.3"}. Nothing was sent.
            </StateNotice>
          )}
          {!read.live && <StateNotice kind="unavailable" title="Your hub isn't answering" live={false}>You can upload once it answers again.</StateNotice>}
          {current && <p className="ngds-helper">Your hub's current firmware is {firmwareLabel(current.version, current.build_hash)}. An accepted file replaces it as the firmware your hub offers; updates already started keep the firmware they named.</p>}
          <div className="ref-done__actions">
            <Button type="submit" variant="primary" block disabled={phase === "sending" || !read.live} loading={phase === "sending"} loadingLabel="Uploading…">Upload and check</Button>
            <BlockLink variant="secondary" href={BASE}>Not now</BlockLink>
          </div>
        </form>
      )}

      {(phase === "refused" || phase === "lost") && (
        <div className="ref-done__actions">
          <Button variant="primary" block onClick={again}>Choose another file</Button>
          <BlockLink variant="secondary" href={BASE}>Back to firmware</BlockLink>
        </div>
      )}
    </div>
  );
}

/* =====================================================================
 * Review — "Ready when you are."
 * ===================================================================== */

function Review({ args, read, look }: { args: ManagePageArgs; read: OtaRead; look: Look }) {
  const session = args.browserSession;
  const asked = useMemo(() => (args.location.params.nodes ?? "").split(",").map(decodeURIComponent).filter(Boolean), [args.location.params.nodes]);
  const [flow, dispatch] = useReducer(otaRequestReducer, IDLE);
  // The file this review is for: the one its address names (the selection it came from), else the hub's current firmware.
  const fwParam = args.location.params.fw || null;
  const library = read.library ?? EMPTY_LIBRARY;
  const reviewEntry = (fwParam ? library.entries.find((e) => e.sha256 === fwParam) : library.entries.find((e) => e.current)) ?? null;
  const nodes = useMemo(() => (read.status ? firmwareNodes(read.status, look, reviewEntry) : []), [read.status, look, reviewEntry]);
  /** Set once per review, on the hub's answer: a node that becomes ready later is never added on its own. */
  const [opened, setOpened] = useState<{ dropped: Array<{ id: string; name: string; why: string }>; current: string | null } | null>(null);
  /** The nodes this review is about: the person's selection, then what the last review kept. */
  const [basis, setBasis] = useState<string[]>(asked);

  // The review opened (reference hook for "firmware changes during review").
  useEffect(() => { otaHub.reviewOpened(); }, []);

  // Open on the hub's answer: only nodes still ready, and the hub's file as it is now.
  if (opened === null && flow.phase === "idle" && read.live && read.status) {
    const target = reviewEntry ? firmwareCard(read.status, library, reviewEntry).target : null;
    const r = revalidate(basis, nodes);
    setOpened({ dropped: r.dropped, current: library.entries.find((e) => e.current)?.sha256 ?? null });
    if (target && r.kept.length) dispatch({ type: "open", nodeIds: r.kept, artifact: target });
  }

  // One send per attempt; the request object is the one built on Update.
  const sendKey = flow.phase === "submitting" ? `${flow.request.request_key}#${flow.attempt}` : null;
  useEffect(() => {
    if (flow.phase !== "submitting") return;
    const request = flow.request;
    const timer = window.setTimeout(() => {
      const answer = otaHub.update(request);
      dispatch(answer.ok ? { type: "succeeded", response: answer.body } : { type: "failed", error: classifyRequestError(answer.error) });
    }, SEND_MS);
    return () => window.clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sendKey]);

  // Accepted: the Living Update follows the hub's operations.
  useEffect(() => {
    if (flow.phase !== "done") return;
    const ops = flow.response.results.filter((r) => (r.status === "created" || r.status === "replayed") && r.operation_id).map((r) => r.operation_id!);
    if (!ops.length) return;
    fwMemory.setResult(session, ops.join(","), { response: flow.response, requestKey: flow.request.request_key });
    const kept = fwMemory.selected(session);
    fwMemory.setSelected(session, kept.sha, kept.ids.filter((id) => !flow.request.node_ids.includes(id)));
    go(`${BASE}/update?ops=${ops.join(",")}`);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [flow.phase]);

  const byId = new Map(nodes.map((n) => [n.id, n]));
  // What the person has selected now (P4.2-OE1). A review is withdrawn when its file is no longer
  // listed, when it was the hub's current file and the hub's current file changed, or when the person
  // chose another file in this page load. A new page load (no choice made) keeps the address's file.
  const selectedNow = selectedOf(library, fwMemory.firmware(args.browserSession)).entry;
  const currentNow = library.entries.find((e) => e.current) ?? null;

  if (!read.status || (flow.phase === "idle" && opened === null)) {
    return (
      <div className="ref-workspace ref-narrow ref-fwreview" data-firmware="review" data-review="no-answer">
        <Title>Your hub isn't answering.</Title>
        <StateNotice kind="unavailable" title="Nothing can be reviewed">An update can be reviewed once your hub answers again. Nothing was sent.</StateNotice>
        <div className="ref-actions"><ButtonLink variant="secondary" href={BASE}>Back to firmware</ButtonLink></div>
      </div>
    );
  }

  const bound = flow.phase === "idle" ? null : flow.artifact;
  const ids = flow.phase === "confirming" ? flow.nodeIds : flow.phase === "idle" ? [] : flow.request.node_ids;
  const boundEntry = flow.phase === "idle" ? null : library.entries.find((e) => e.sha256 === flow.artifact.sha256) ?? null;
  const why: "hub" | "gone" | "reselected" | null = flow.phase !== "confirming"
    ? null
    : opened?.current === flow.artifact.sha256 && currentNow?.sha256 !== flow.artifact.sha256
      ? "hub"
      : !boundEntry
        ? "gone"
        : fwMemory.chosen(args.browserSession) && artifactChanged(flow.artifact, selectedNow && firmwareCard(read.status, library, selectedNow).target)
          ? "reselected"
          : null;
  const changed = why !== null;
  const stale = flow.phase === "confirming" ? revalidate(flow.nodeIds, nodes).dropped : [];
  const blocked = changed || stale.length > 0 || !read.live;
  const reviewAgain = () => {
    if (flow.phase === "confirming") setBasis(flow.nodeIds);
    else if (flow.phase === "failed") setBasis(flow.request.node_ids);
    setOpened(null);
    dispatch({ type: "reset" });
  };

  if (flow.phase === "idle") {
    const nothing = !reviewEntry || !firmwareCard(read.status, library, reviewEntry).target;
    return (
      <div className="ref-workspace ref-narrow ref-fwreview" data-firmware="review" data-review="empty">
        <Title>{nothing ? "There's nothing to update to." : "No node to update."}</Title>
        <StateNotice kind="info" title={nothing ? "Your hub has no firmware it can send over the air" : "None of these nodes is ready now"} live={false}>
          {opened?.dropped.length ? opened.dropped.map((d) => <span key={d.id} className="ref-fwdropped"><strong>{d.name}</strong>: {d.why} </span>) : "Nothing was sent."}
        </StateNotice>
        <div className="ref-actions"><ButtonLink variant="secondary" href={BASE}>Back to firmware</ButtonLink></div>
      </div>
    );
  }

  const art = ids.slice(0, 3).map((id) => byId.get(id)?.art ?? look(id).art);
  const submitting = flow.phase === "submitting";
  const done = flow.phase === "done" ? flow.response : null;
  const doneWithout = done && !done.results.some((r) => r.status === "created" || r.status === "replayed");
  const n = ids.length;
  // A downgrade is told apart (wording only: the hub has no downgrade rule and checks this file and each node as for any update).
  const olderFor = ids.filter((id) => releaseOrder(bound!.version, byId.get(id)?.entry.fw_version) === -1);
  const downgrade = olderFor.length > 0;
  const confirmText = downgrade ? (n === 1 ? "Install older firmware" : `Install on ${n} nodes`) : confirmLabel(n);
  const leadName = byId.get(ids[0])?.name ?? ids[0];
  const lead = downgrade && n === 1
    ? `${leadName} will go back to firmware ${bound!.version}.`
    : n === 1 ? `${leadName} will update to firmware ${bound!.version}.` : `${n} nodes will ${downgrade ? "install" : "update to"} firmware ${bound!.version}.`;

  return (
    <div className="ref-workspace ref-narrow ref-fwreview" data-firmware="review" data-review={flow.phase} data-request-key={flow.phase !== "confirming" ? flow.request.request_key : undefined}>
      <div className="ref-fwstack" data-count={Math.min(n, 3)} aria-hidden="true">
        {art.map((a, i) => <span key={i} className="ref-fwstack__art"><SchematicArt art={a} decorative /></span>)}
      </div>
      <Title lead={lead}>Ready when you are.</Title>

      {opened && opened.dropped.length > 0 && flow.phase === "confirming" && (
        <StateNotice kind="info" title={`Left out: ${opened.dropped.map((d) => d.name).join(", ")}`} live={false}>
          {opened.dropped.map((d) => <span key={d.id} className="ref-fwdropped"><strong>{d.name}</strong>: {d.why} </span>)}
        </StateNotice>
      )}

      <section className="ref-fwreview__firmware" aria-labelledby="rv-fw" data-sha={bound!.sha256} data-role={boundEntry ? (boundEntry.current ? "current" : "stored") : undefined}>
        <h2 id="rv-fw" className="ref-fwreview__label">Firmware</h2>
        <p className="ref-fwreview__version">{bound!.version}</p>
        <p className="ref-fwreview__build">Build <span className="ref-mono">{bound!.build_hash}</span></p>
        {boundEntry && !boundEntry.current && <p className="ref-fwreview__context" data-context>Uploaded earlier · your hub's current firmware is {currentNow ? firmwareLabel(currentNow.version, currentNow.build_hash) : "none"}. Your hub checks this file again when you confirm.</p>}
        <p className="ref-fwreview__shalabel">SHA-256</p>
        <p className="ref-mono ref-fwsha ref-fwreview__sha" data-review-sha>{bound!.sha256}</p>
      </section>

      <section className="ref-fwreview__nodes" aria-labelledby="rv-nodes">
        <h2 id="rv-nodes" className="ref-fwreview__label">{plural(n, "node", "nodes")}</h2>
        <ul className="ref-fwrows" role="list">
          {ids.map((id) => {
            const node = byId.get(id);
            const result = done?.results.find((r) => r.node_id === id);
            return (
              <li key={id} className="ref-fwrow" data-node={id}>
                <span className="ref-fwrow__art"><HardwareStatusAnchor art={node?.art ?? look(id).art} status={node?.status ?? null} /></span>
                <span className="ref-fwrow__who">
                  <span className="ref-fwrow__name">{node?.name ?? id}</span>
                  <span className="ref-fwrow__ver">{node?.from ?? "Unknown firmware"}<ArrowRight aria-hidden="true" /><span className="ngds-sr-only"> to </span>{firmwareLabel(bound!.version, bound!.build_hash)}{olderFor.includes(id) && <span className="ref-fwrow__older" data-older> · older</span>}</span>
                  {result && <span className="ref-fwrow__result" data-result={result.status}>{presentResult(result).label}: {presentResult(result).message}</span>}
                </span>
              </li>
            );
          })}
        </ul>
      </section>

      <p className="ref-fwreview__restart"><RotateCw aria-hidden="true" /> Each node restarts to install; readings may pause.</p>

      {downgrade && flow.phase === "confirming" && (
        <div className="ref-fwwarn" data-downgrade>
          <TriangleAlert aria-hidden="true" />
          <div>
            <p className="ref-fwwarn__title">This installs an older release</p>
            <p>{olderFor.length === n ? (n === 1 ? "This node runs" : "These nodes run") : `${olderFor.length} of these nodes ${olderFor.length === 1 ? "runs" : "run"}`} newer firmware than {bound!.version}, so anything added since may no longer be there. Your hub checks this file and each node again, as for any update.</p>
          </div>
        </div>
      )}

      {changed && (
        why === "hub"
          ? (
              <StateNotice kind="info" title="The firmware on your hub changed" action={<ButtonLink variant="primary" href={BASE}>Back to firmware</ButtonLink>}>
                Your hub now has {currentNow ? `firmware ${firmwareLabel(currentNow.version, currentNow.build_hash)}` : "no firmware it can send"}. This review was for {firmwareLabel(bound!.version, bound!.build_hash)}, so it can't be confirmed any more. Nothing was sent.
              </StateNotice>
            )
          : (
              <StateNotice kind="info" title={why === "gone" ? "This firmware isn't listed any more" : "You selected different firmware"} action={<ButtonLink variant="primary" href={BASE}>Back to firmware</ButtonLink>}>
                This review was for {firmwareLabel(bound!.version, bound!.build_hash)}{selectedNow ? `; the selected firmware is now ${firmwareLabel(selectedNow.version, selectedNow.build_hash)}` : ""}, so it can't be confirmed. Nothing was sent.
              </StateNotice>
            )
      )}
      {!changed && stale.length > 0 && (
        <StateNotice kind="info" title={stale.length === 1 ? `${stale[0].name} isn't ready any more` : `${stale.length} nodes aren't ready any more`} action={<Button variant="primary" onClick={reviewAgain}>Review again</Button>}>
          {stale.map((d) => <span key={d.id} className="ref-fwdropped"><strong>{d.name}</strong>: {d.why} </span>)} Nothing was sent.
        </StateNotice>
      )}
      {!read.live && flow.phase === "confirming" && (
        <StateNotice kind="unavailable" title="Your hub isn't answering">You can confirm once it answers again. Nothing was sent.</StateNotice>
      )}
      {flow.phase === "failed" && (
        <StateNotice
          kind="error"
          title={flow.error.retryable ? "Your hub didn't confirm the request" : "Your hub refused the request"}
          action={flow.error.retryable
            ? <Button variant="primary" onClick={() => dispatch({ type: "retry" })}>Try again</Button>
            : <Button variant="primary" onClick={reviewAgain}>Start a new review</Button>}
        >
          {flow.error.message}
        </StateNotice>
      )}
      {doneWithout && (
        <StateNotice kind="info" title="No node was updated" live={false}>
          Your hub accepted none of these nodes; each one says why above.
        </StateNotice>
      )}
      {submitting && <p className="ngds-helper" role="status" data-sending>Sending your request to the hub…</p>}

      <div className="ref-done__actions ref-fwreview__actions">
        {flow.phase === "confirming" && (
          <Button
            variant="primary"
            block
            disabled={blocked}
            onClick={() => dispatch({ type: "confirm", request: buildUpdateRequest(flow.nodeIds, flow.artifact.sha256, newRequestKey()) })}
          >
            {confirmText}
          </Button>
        )}
        {submitting && <Button variant="primary" block disabled>{confirmText}</Button>}
        {doneWithout
          ? <BlockLink variant="secondary" href={BASE}>Back to firmware</BlockLink>
          : <BlockLink variant="secondary" href={BASE}>Not now</BlockLink>}
      </div>
    </div>
  );
}

/* =====================================================================
 * Living Update
 * ===================================================================== */

type Located = { nodeId: string | null; node: OtaNodeStatus | null; op: OtaOperationSummary | null; opId: string };

/** One operation, from the node's read-model entry, else from its own detail. */
function locate(status: OtaStatus | null, opId: string, live: boolean): Located {
  for (const n of status?.nodes ?? []) {
    if (n.pending_ota?.operation_id === opId) return { nodeId: n.node_id, node: n, op: n.pending_ota, opId };
    if (n.latest_terminal_ota?.operation_id === opId) return { nodeId: n.node_id, node: n, op: n.latest_terminal_ota, opId };
  }
  if (live) {
    const detail = otaHub.operation(opId);
    if (detail.ok) {
      const node = status?.nodes.find((n) => n.node_id === detail.body.node_id) ?? null;
      return { nodeId: detail.body.node_id, node, op: summaryFromDetail(detail.body), opId };
    }
  }
  return { nodeId: null, node: null, op: null, opId };
}

function LivingUpdate({ args, read, look }: { args: ManagePageArgs; read: OtaRead; look: Look }) {
  const opIds = useMemo(() => (args.location.params.ops ?? "").split(",").filter(Boolean), [args.location.params.ops]);
  const sent = fwMemory.result(args.browserSession, opIds.join(","));
  if (opIds.length === 1) {
    const at = locate(read.status, opIds[0], read.live);
    return <NodeFocus args={args} read={read} look={look} nodeId={at.nodeId ?? ""} opId={opIds[0]} sent={sent?.response} />;
  }
  return <FleetUpdate read={read} look={look} opIds={opIds} sent={sent} />;
}

const FLEET_SYMBOL: Record<ReturnType<typeof batchHeadline>["tone"], OperationSymbol> = {
  working: "working",
  confirmed: "confirmed",
  checking: "checking",
  attention: "attention",
  neutral: "history",
};

function FleetUpdate({ read, look, opIds, sent }: { read: OtaRead; look: Look; opIds: string[]; sent?: { response: OtaUpdateResponse; requestKey: string } }) {
  const titleRef = useRef<HTMLHeadingElement>(null);
  const entries = useMemo(() => opIds.map((id) => locate(read.status, id, read.live)), [opIds, read.status, read.live]);
  const counts = batchCounts(entries.map((e) => e.op));
  const verdict = batchHeadline(counts);
  const live = read.live;
  const tone = live ? verdict.tone : "neutral";
  const headline = live ? verdict.headline : "Your hub isn't answering.";
  useEffect(() => { titleRef.current?.focus({ preventScroll: true }); }, [headline]);
  const target = entries.find((e) => e.op)?.op;
  const affected = entries.filter((e) => ["unknown", "rolled_back", "not_installed", "closed", "missing"].includes(batchKind(e.op)));
  const rest = entries.filter((e) => !affected.includes(e));
  const arts = entries.slice(0, 3).map((e) => (e.nodeId ? look(e.nodeId).art : "node_generic" as const));
  const rejected = sent?.response.results.filter((r) => r.status === "rejected") ?? [];
  const replayed = sent ? countResults(sent.response).replayed : 0;

  return (
    <div className="ref-workspace ref-fwfleet" data-firmware="fleet" data-tone={tone} data-live={live || undefined}>
      <div className="ref-fwfleet__hero">
        <span className="ref-fwfleet__aura" aria-hidden="true" />
        <span className="ref-fwstack" data-count={arts.length} aria-hidden="true">
          {arts.map((a, i) => <span key={i} className="ref-fwstack__art"><SchematicArt art={a} decorative /></span>)}
        </span>
        <StageSymbol symbol={FLEET_SYMBOL[tone]} />
      </div>
      <div className="ref-title ref-fwfleet__title">
        <h1 id="page-title" ref={titleRef} tabIndex={-1} className="ref-title__h" aria-live="polite">{headline}</h1>
        <p className="ref-title__lead">
          {live
            ? `${plural(entries.length, "node", "nodes")}${target ? ` · to firmware ${firmwareLabel(target.target_version, target.target_build_hash)}` : ""}`
            : `This is the last we heard, at ${clockAt(read.at)}. It isn't current until your hub answers again.`}
        </p>
      </div>
      <ul className="ref-fwcounts" aria-label="Where the update stands" data-counts>
        {batchSummary(counts).map((s) => <li key={s} data-historical={!live || undefined}>{s}</li>)}
      </ul>
      {live && counts.updating > 0 && <p className="ngds-helper ref-fwfleet__leave">You can <a className="ref-link" href={BASE}>leave this page</a>; your hub keeps going. Each node restarts to install; readings may pause.</p>}

      {affected.length > 0 && (
        <section className="ref-section ref-fwfleet__group" aria-labelledby="fl-affected" data-group="affected">
          <h2 id="fl-affected" className="ref-section__title">{live ? "Needs a look" : "Needed a look"} <span className="ngds-helper">{affected.length}</span></h2>
          <MiniGrid entries={affected} live={live} look={look} />
        </section>
      )}
      <section className="ref-section ref-fwfleet__group" aria-labelledby="fl-rest" data-group="rest">
        <h2 id="fl-rest" className="ref-section__title">{counts.updating > 0 ? "Your nodes" : "Updated"} <span className="ngds-helper">{rest.length}</span></h2>
        {rest.length ? <MiniGrid entries={rest} live={live} look={look} /> : <p className="ngds-helper">None yet.</p>}
      </section>

      {rejected.length > 0 && (
        <StateNotice kind="info" title={`${plural(rejected.length, "node wasn't", "nodes weren't")} updated`} live={false}>
          {rejected.map((r) => {
            const name = read.status?.nodes.find((n) => n.node_id === r.node_id)?.name ?? r.node_id;
            return <span key={r.node_id} className="ref-fwdropped"><strong>{name}</strong>: {presentResult(r).message} </span>;
          })}
        </StateNotice>
      )}
      {replayed > 0 && <p className="ngds-helper" data-replayed>Your hub had already started {replayed === 1 ? "one of these updates" : `${replayed} of these updates`} from this same request, so nothing was sent twice.</p>}

      <div className="ref-done__actions ref-fwfleet__actions">
        <BlockLink variant={counts.updating > 0 ? "secondary" : "primary"} href={BASE}>Back to firmware</BlockLink>
      </div>
      <details className="ref-more ref-more--center ref-done__tech">
        <summary>Technical details</summary>
        <div className="ref-done__techbody">
          <dl className="ref-dl">
            {sent && <><dt>Request key</dt><dd className="ref-mono" data-request-key>{sent.requestKey}</dd></>}
            {sent && <><dt>Requested SHA-256</dt><dd className="ref-mono ref-fwsha" data-sent-sha>{sent.response.artifact_sha256}</dd></>}
            {target && <><dt>Target SHA-256</dt><dd className="ref-mono ref-fwsha" data-result-sha>{target.artifact_sha256}</dd></>}
            <dt>Operations</dt><dd>{entries.map((e) => <span key={e.opId} className="ref-fwtech__op">{e.opId}: {e.op ? technicalPhase(e.op) : "not found on the hub"}</span>)}</dd>
          </dl>
        </div>
      </details>
    </div>
  );
}

/** Compact cards: art, an individual indicator, the name; each opens its node's own Living Update. */
function MiniGrid({ entries, live, look }: { entries: Located[]; live: boolean; look: Look }) {
  return (
    <ul className="ref-fwmini-grid" role="list">
      {entries.map((e) => {
        const status: HardwareStatus = !e.op ? { tone: "neutral", symbol: "unknown", text: "Not found on your hub" } : live ? opStatus(e.op) : { tone: "neutral", symbol: "history", text: `Last known: ${opStatus(e.op).text.toLowerCase()}` };
        const name = e.node?.name ?? e.nodeId ?? "Unknown node";
        const art = e.nodeId ? look(e.nodeId).art : "node_generic";
        const body = (
          <>
            <span className="ref-fwmini__art"><HardwareStatusAnchor art={art} status={status} historical={!live} /></span>
            <span className="ref-fwmini__name">{name}</span>
            <span className="ref-fwmini__state" data-tone={status.tone}>{status.text}</span>
          </>
        );
        return (
          <li key={e.opId}>
            {e.nodeId
              ? <a className="ref-fwmini" href={`${BASE}/node/${encodeURIComponent(e.nodeId)}?op=${e.opId}`} data-node={e.nodeId} data-kind={batchKind(e.op)}>{body}</a>
              : <span className="ref-fwmini" data-kind="missing">{body}</span>}
          </li>
        );
      })}
    </ul>
  );
}

/* =====================================================================
 * One node: its Living Update, outcome and recovery
 * ===================================================================== */

function NodeFocus({ args, read, look, nodeId, opId, sent }: { args: ManagePageArgs; read: OtaRead; look: Look; nodeId: string; opId: string | null; sent?: OtaUpdateResponse }) {
  const session = args.browserSession;
  const titleRef = useRef<HTMLHeadingElement>(null);
  const node = read.status?.nodes.find((n) => n.node_id === nodeId) ?? null;
  const located = opId ? locate(read.status, opId, read.live) : null;
  const op = located?.op ?? node?.pending_ota ?? node?.latest_terminal_ota ?? null;
  const recovering = fwMemory.recovering(session, nodeId);
  const at = look(nodeId);
  const name = node?.name ?? p3.get().installation.nodes[nodeId]?.name ?? nodeId;
  const [step, setStep] = useState<"idle" | "confirm" | "sending" | "refused">("idle");
  const [refusal, setRefusal] = useState<string | null>(null);

  const living = op ? livingOta(op, { live: read.live, node }) : null;
  // Admission for a new update (OD-P42-2): the hub's read model for this node and the selected firmware.
  const library = read.library ?? EMPTY_LIBRARY;
  const selEntry = selectedOf(library, fwMemory.firmware(session)).entry;
  const selTarget = read.status && selEntry ? firmwareCard(read.status, library, selEntry).target : null;
  const fwNode = read.status ? firmwareNodes(read.status, look, selEntry).find((n) => n.id === nodeId) ?? null : null;
  const reviewHref = selTarget ? `${BASE}/review?nodes=${encodeURIComponent(nodeId)}&fw=${selTarget.sha256}` : null;
  const view = recovering ? `recovery-${recovering}` : living?.view ?? "idle";
  useEffect(() => { titleRef.current?.focus({ preventScroll: true }); }, [view, step]);

  // Success: the transition plays once, and only when this page load saw the update running.
  const opKey = op?.operation_id ?? null;
  const livingView = living?.view ?? null;
  useEffect(() => { if (opKey && livingView === "updating") fwMemory.markRunning(session, opKey); }, [session, opKey, livingView]);
  const [entry, setEntry] = useState<OperationEntry | null>(() => (livingView === "succeeded" && opKey ? (fwMemory.shown(session, opKey) ? "settled" : "reveal") : null));
  // Chosen once, when the success first appears (P3 Living Apply's rule): handed over from a running update, first seen here, or already shown.
  if (livingView === "succeeded" && opKey && entry === null) {
    setEntry(fwMemory.shown(session, opKey) ? "settled" : fwMemory.seenRunning(session, opKey) ? "transition" : "reveal");
  }
  const successEntry = entry;
  useEffect(() => { if (livingView === "succeeded" && opKey) fwMemory.markShown(session, opKey); }, [session, livingView, opKey]);

  if (!node && !op) {
    return (
      <div className="ref-workspace ref-narrow" data-firmware="node-missing">
        <Title>{read.status ? "This node isn't on your hub." : "Your hub isn't answering."}</Title>
        <StateNotice kind={read.status ? "empty" : "unavailable"} title={read.status ? "Nothing to show" : "Nothing can be shown"} live={false}>
          {read.status ? "Your hub doesn't list this node." : "Once your hub answers, this page shows the node's firmware."}
        </StateNotice>
        <div className="ref-actions"><ButtonLink variant="secondary" href={BASE}>Back to firmware</ButtonLink></div>
      </div>
    );
  }

  /* ---------- Recovery started here: until the node reports in ---------- */
  if (recovering && node) {
    const back = read.live && !node.ota_eligibility.reason_codes.includes("association_mismatch") && recoveryFor(node, null, true).kind === "none";
    const usb = recovering === "usb";
    return (
      <OperationStage
        view={back ? `recovered-${recovering}` : `recovering-${recovering}`}
        tone={!read.live ? "neutral" : back ? "confirmed" : "working"}
        symbol={!read.live ? "history" : back ? "confirmed" : "working"}
        entry={back ? "reveal" : null}
        art={at.art}
        titleRef={titleRef}
        headline={!read.live ? "Your hub isn't answering." : back ? (usb ? "Firmware reinstalled." : "Your node is back.") : usb ? "Reinstalling firmware." : "Reconnecting your node."}
        lead={!read.live
          ? "This is the last we heard. It isn't current until your hub answers again."
          : back
            ? "It reported in from its new registration. Its name, Garden and history stayed as they were."
            : usb ? "Your hub installed NodeGarden over USB. It's waiting for your node to report in." : "Your hub accepted. It's waiting for your node to report in."}
        nodeName={name}
        gardenName={at.garden}
        systemName={at.system}
        status={!read.live ? "Last known: waiting for the node" : back ? "Reported in" : "Waiting for the node"}
        readings={back ? `Running ${firmwareLabel(node.fw_version, node.fw_build_hash)}${node.ota_eligible ? " · updates over the air again" : ""}` : "Its settings are sent to it again through the usual commands."}
        readingsKind={back ? "confirmed" : "guidance"}
        actions={<div className="ref-done__actions"><BlockLink variant={back ? "primary" : "secondary"} href={BASE} onClick={() => { if (back) fwMemory.clearRecovering(session, nodeId); }}>Back to firmware</BlockLink></div>}
        notes={!back && read.live ? <p className="ngds-helper ref-done__leave">You can <a className="ref-link" href={BASE}>leave this page</a>; your hub keeps going.</p> : null}
        technical={<NodeTechnical node={node} op={null} />}
      />
    );
  }

  const recovery = recoveryFor(node, op, read.live);

  /* ---------- Re-anchor: a guided reconnection, intent only ---------- */
  if (recovery.kind === "reanchor" && (step === "confirm" || step === "sending")) {
    const send = () => {
      setStep("sending");
      window.setTimeout(() => {
        const answer = otaHub.reanchor(nodeId);
        if (answer.ok) {
          fwMemory.setRecovering(session, nodeId, "reanchor");
          setStep("idle");
        } else {
          setRefusal(answer.error.code === null ? "The hub did not answer. Nothing changed; you can try again." : presentReanchorRefusal(answer.error.code, answer.error.message).message);
          setStep("refused");
        }
      }, SEND_MS);
    };
    return (
      <div className="ref-workspace ref-narrow ref-fwreview ref-fwrecover" data-firmware="reanchor-confirm">
        <div className="ref-fwstack" data-count={1} aria-hidden="true"><span className="ref-fwstack__art"><SchematicArt art={at.art} decorative /></span></div>
        <Title lead="Your hub takes it back under its care and sends it its saved settings again.">Reconnect {name} to your hub?</Title>
        <ul className="ref-list ref-fwrecover__facts">
          <li>It stays the same node: its name, Garden and history are kept.</li>
          <li>It starts a new registration with your hub, so earlier update commands no longer apply.</li>
          <li>This tells your hub what you'd like. Your hub checks for itself whether it can, and nothing changes unless it agrees.</li>
        </ul>
        {step === "sending" && <p className="ngds-helper" role="status">Asking your hub…</p>}
        <div className="ref-done__actions">
          <Button variant="primary" block disabled={step === "sending" || !read.live} onClick={send}>Reconnect</Button>
          <Button variant="secondary" block disabled={step === "sending"} onClick={() => setStep("idle")}>Not now</Button>
        </div>
      </div>
    );
  }

  const recoveryActions = (primary: boolean): ReactNode => {
    if (step === "refused" && refusal) {
      return (
        <>
          <StateNotice kind="info" title="Your hub didn't reconnect it" live={false}>{refusal}</StateNotice>
          <Button variant="secondary" block onClick={() => { setStep("idle"); setRefusal(null); }}>OK</Button>
        </>
      );
    }
    if (recovery.kind === "reanchor") return <Button variant={primary ? "primary" : "secondary"} block onClick={() => setStep("confirm")}>Reconnect to your hub</Button>;
    if (recovery.kind === "usb_reinstall") return <BlockLink variant={primary ? "primary" : "secondary"} href={`${BASE}/node/${encodeURIComponent(nodeId)}/reinstall`}>Reinstall over USB</BlockLink>;
    if (recovery.kind === "reanchor_refused") return <StateNotice kind="info" title="Recovery isn't available right now" live={false}>{recovery.reason.message}</StateNotice>;
    return null;
  };

  /* ---------- No update on record: why, and recovery where the hub allows it ---------- */
  if (!op || !living) {
    const reason = node!.ota_eligibility.reason_codes[0] ?? node!.ota_blocked_reason;
    const fw = fwNode ?? firmwareNodes(read.status!, look).find((n) => n.id === nodeId)!;
    const needs = recovery.kind !== "none";
    const unconfirmed = at.configurationUnknown && fw.reasons[0]?.code === "config_pending";
    return (
      <OperationStage
        view={needs ? `recovery-${recovery.kind}` : "idle"}
        tone={!read.live ? "neutral" : needs ? "attention" : "neutral"}
        symbol={!read.live ? "history" : needs ? "attention" : "checking"}
        entry={null}
        art={at.art}
        titleRef={titleRef}
        headline={!read.live ? "Your hub isn't answering." : needs ? "Let's get this sorted."
          : unconfirmed ? "Update on hold." : fw.group === "ready" ? "Ready to update." : "Nothing to do right now."}
        lead={!read.live ? "This is the last we heard. It isn't current until your hub answers again." : fw.line}
        nodeName={name}
        gardenName={at.garden}
        systemName={at.system}
        status={!read.live ? `Last known: ${fw.status.text.toLowerCase()}` : fw.status.text}
        readings={`Runs ${fw.from}`}
        readingsKind="guidance"
        actions={(
          <div className="ref-done__actions">
            {read.live && recoveryActions(true)}
            {read.live && fw.group === "ready" && reviewHref && <BlockLink variant="primary" href={reviewHref}>Review the update</BlockLink>}
            <BlockLink variant="secondary" href={BASE}>Back to firmware</BlockLink>
          </div>
        )}
        notes={reason && needs ? <p className="ngds-helper">{recovery.kind === "usb_reinstall" ? "A USB reinstall keeps the node, its name, Garden and history." : recovery.kind === "reanchor" ? "Reconnecting needs your node to be online; your hub checks that itself." : null}</p> : null}
        technical={<NodeTechnical node={node} op={null} />}
      />
    );
  }

  /* ---------- The Living Update and its outcome ---------- */
  const terminalOther = living.tone === "attention" || living.view === "abandoned";
  const result = sent?.results.find((r) => r.node_id === nodeId);
  const next = nextStep(living.view, {
    selectable: read.live && !!selTarget && fwNode?.group === "ready",
    reason: read.live && fwNode && fwNode.group !== "ready" ? fwNode.line : null,
    target: selTarget ? firmwareLabel(selTarget.version, selTarget.build_hash) : null,
  });
  const recovers = terminalOther && read.live && (recovery.kind === "reanchor" || recovery.kind === "usb_reinstall");
  const backPrimary = living.view !== "updating" && !(next.kind === "new_update" && next.primary && recovery.kind === "none") && !recovers;
  return (
    <OperationStage
      view={living.view}
      tone={living.tone}
      symbol={living.symbol}
      entry={living.view === "succeeded" ? successEntry ?? "settled" : null}
      art={at.art}
      titleRef={titleRef}
      headline={living.headline}
      lead={living.lead}
      nodeName={name}
      gardenName={at.garden}
      systemName={at.system}
      status={living.status}
      readings={living.line}
      readingsKind={living.view === "succeeded" ? "confirmed" : "guidance"}
      extra={(
        <>
          <p className="ref-fwtarget" data-target-sha={op.artifact_sha256}>
            <Cpu aria-hidden="true" /> Firmware {firmwareLabel(op.target_version, op.target_build_hash)}
          </p>
          {living.view === "unknown" && (
            <div className="ref-fwguide" data-guide="unknown">
              <p className="ref-fwguide__title">Why there's no new update</p>
              <p>{UNKNOWN_BLOCKS}</p>
            </div>
          )}
          {next.kind === "new_update" && recovery.kind === "none" && (
            <div className="ref-fwguide" data-guide="new_update">
              <p className="ref-fwguide__title">What you can do</p>
              <p>Your hub would accept a new update to {next.target} for this node. Nothing is sent until you review and confirm it.</p>
            </div>
          )}
          {next.kind === "not_now" && recovery.kind === "none" && (
            <div className="ref-fwguide" data-guide="not_now">
              <p className="ref-fwguide__title">A new update isn't possible right now</p>
              <p>{next.reason}</p>
            </div>
          )}
        </>
      )}
      actions={(
        <div className="ref-done__actions">
          {terminalOther && read.live && recoveryActions(true)}
          {next.kind === "new_update" && recovery.kind === "none" && reviewHref && <BlockLink variant={next.primary ? "primary" : "secondary"} href={reviewHref}>Start a new update</BlockLink>}
          <BlockLink variant={backPrimary ? "primary" : "secondary"} href={BASE}>Back to firmware</BlockLink>
        </div>
      )}
      notes={(
        <>
          {living.leaveSafe && read.live && <p className="ngds-helper ref-done__leave">You can <a className="ref-link" href={BASE}>leave this page</a>; your hub keeps going.</p>}
          {result?.status === "replayed" && <p className="ngds-helper" data-replayed>Your hub had already started this update from the same request, so nothing was sent twice.</p>}
        </>
      )}
      technical={<NodeTechnical node={node} op={op} requestKey={located?.op && opId ? detailKey(opId, read.live) : null} />}
    />
  );
}

function detailKey(opId: string, live: boolean): string | null {
  if (!live) return null;
  const d = otaHub.operation(opId);
  return d.ok ? d.body.request_key : null;
}

function NodeTechnical({ node, op, requestKey }: { node: OtaNodeStatus | null; op: OtaOperationSummary | null; requestKey?: string | null }) {
  const running = node?.ota_session?.running;
  return (
    <dl className="ref-dl" data-technical>
      {op && (
        <>
          <dt>Phase</dt><dd data-phase>{technicalPhase(op)}</dd>
          <dt>Installation</dt><dd>{op.installation_outcome.replace(/_/g, " ")}</dd>
          <dt>Your hub says</dt><dd>{op.explanation}</dd>
          {op.outcome_class && <><dt>Outcome</dt><dd>{op.outcome_class}{op.outcome_reason ? ` · ${op.outcome_reason}` : ""}</dd></>}
          {op.unknown_reason && <><dt>Why unknown</dt><dd>{op.unknown_reason}</dd></>}
          <dt>Target</dt><dd>{firmwareLabel(op.target_version, op.target_build_hash)}</dd>
          <dt>Target SHA-256</dt><dd className="ref-mono ref-fwsha" data-result-sha>{op.artifact_sha256}</dd>
          <dt>Operation</dt><dd className="ref-mono">{op.operation_id}</dd>
          {requestKey && <><dt>Request key</dt><dd className="ref-mono" data-request-key>{requestKey}</dd></>}
          {op.delivery_status && <><dt>Delivery (transport only)</dt><dd>{op.delivery_status}</dd></>}
        </>
      )}
      {node && (
        <>
          <dt>Node</dt><dd>{node.name ?? node.node_id} · <span className="ref-mono">{node.node_id}</span></dd>
          <dt>Firmware (hub labels)</dt><dd>{firmwareLabel(node.fw_version, node.fw_build_hash)}</dd>
          {running && typeof running.app_sha256 === "string" && <><dt>Running image (node's report)</dt><dd className="ref-mono ref-fwsha">{running.app_sha256}</dd></>}
          <dt>Hub's assessment</dt><dd>{node.ota_eligible ? "can be updated" : node.ota_eligibility.reason_codes.join(", ") || node.ota_blocked_reason || "not eligible"}</dd>
          {node.ota_authority.fenced && <><dt>Hold</dt><dd>{node.ota_authority.fence ?? "fenced"}</dd></>}
        </>
      )}
    </dl>
  );
}

/* =====================================================================
 * USB reinstall — the P3 Hardware Entry, with reinstall intent (D-6)
 * ===================================================================== */

const REINSTALL_WORDS: Partial<Record<HardwarePath, { summary: string; body: string }>> = {
  hub_usb: { summary: "Reinstall it through your hub.", body: "Connect the node to a USB port on the hub. The hub installs NodeGarden again and checks the board's identity itself." },
  browser_usb: { summary: "Reinstall it from your browser.", body: "Connect the node to the computer you're using now and install NodeGarden again from this browser." },
};

function Reinstall({ args, read, look, nodeId }: { args: ManagePageArgs; read: OtaRead; look: Look; nodeId: string }) {
  const session = args.browserSession;
  const [path, setPath] = useState<HardwarePath | null>(null);
  const node = read.status?.nodes.find((n) => n.node_id === nodeId) ?? null;
  const at = look(nodeId);
  const name = node?.name ?? nodeId;
  const fw = read.status?.current_firmware ?? null;
  // Admission: only where the hub's read model says a reinstall addresses the cause, and there is firmware to install.
  const admitted = !!node && read.live && recoveryFor(node, node.pending_ota ?? node.latest_terminal_ota, true).kind === "usb_reinstall" && !!fw;

  if (!admitted) {
    return (
      <div className="ref-workspace ref-narrow" data-firmware="reinstall-refused">
        <Title>{!read.live ? "Your hub isn't answering." : "A reinstall isn't needed here."}</Title>
        <StateNotice kind="info" title={!read.live ? "Nothing can be reinstalled now" : !fw ? "Your hub has no firmware to install" : "Your hub doesn't ask for a USB reinstall for this node"} live={false}>
          {!read.live ? "Once your hub answers, its own page says what this node needs." : "Nothing was installed. The node's page says what it needs."}
        </StateNotice>
        <div className="ref-actions"><ButtonLink variant="secondary" href={`${BASE}/node/${encodeURIComponent(nodeId)}`}>Back to {name}</ButtonLink></div>
      </div>
    );
  }

  if (!path) {
    const options = pathOptions(args.state.hardware.connection, 0)
      .filter((o) => o.id !== "running")
      .map((o) => ({ ...o, ...REINSTALL_WORDS[o.id] }));
    return (
      <div className="ref-workspace ref-hwentry" data-firmware="reinstall">
        <div className="ref-hwentry__hero">
          <div className="ref-hwentry__art" aria-hidden="true">
            <span className="ref-hwentry__float"><SchematicArt art={at.art} decorative /></span>
          </div>
          <Title lead="How is it connected? It keeps its name, Garden and history.">Let's reinstall {name}.</Title>
        </div>
        <ul className="ref-hwentry__options" aria-label="How is your node connected?">
          {options.map((o) => <PathCard key={o.id} option={o} onChoose={setPath} />)}
        </ul>
        <p className="ref-secondary-path ref-hwentry__secondary"><a className="ref-link" href={`${BASE}/node/${encodeURIComponent(nodeId)}`}>Not now</a></p>
      </div>
    );
  }

  const confirm = () => {
    otaHub.reinstalled(nodeId);
    fwMemory.setRecovering(session, nodeId, "usb");
    go(`${BASE}/node/${encodeURIComponent(nodeId)}`);
  };
  return (
    <div className="ref-workspace ref-narrow ref-fwreview" data-firmware="reinstall-confirm">
      <div className="ref-fwstack" data-count={1} aria-hidden="true"><span className="ref-fwstack__art"><SchematicArt art={at.art} decorative /></span></div>
      <Title lead={`Firmware ${firmwareLabel(fw!.version, fw!.build_hash)}, ${path === "hub_usb" ? "through your hub" : "from this browser"}.`}>Reinstall {name} over USB?</Title>
      <ul className="ref-list ref-fwrecover__facts">
        <li>It stays the same node: its name, Garden, System and history are kept.</li>
        <li>It starts a new registration with your hub; its settings, wiring, scaling and calibration are sent to it again through the usual commands.</li>
        <li>Nothing is installed until you choose Reinstall.</li>
      </ul>
      <StateNotice kind="info" title="Simulated in this reference" live={false}>No USB device is touched: the fixture hub records the reinstall, and the node reports in after the next hub responses.</StateNotice>
      <div className="ref-done__actions">
        <Button variant="primary" block onClick={confirm}>Reinstall</Button>
        <Button variant="secondary" block onClick={() => setPath(null)}>Not now</Button>
      </div>
    </div>
  );
}
