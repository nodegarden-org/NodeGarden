import { useCallback, useEffect, useRef, useState } from "react";
import { useLocation, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { Check, ChevronDown, Upload, Usb } from "lucide-react";
import { Button, ButtonLink } from "../../design-system/primitives/Button";
import { StateNotice } from "../../design-system/primitives/StateNotice";
import { HardwareStatusAnchor } from "../../design-system/product/HardwareStatus";
import { BoardIllustration } from "../illustrations/Illustration";
import { useFleet } from "../../hooks/useFleet";
import { useChannel } from "../../providers/useWebSocket";
import { HardwareHeader, HardwareToolbar } from "../nodes/HardwareHeader";
import { firmwareLabel } from "./otaPresentation";
import {
  MAX_UPDATE_NODES, firmwareNodes, gateNotice, grouped, lastOutcome,
  lookOf, opStatus, plural, revalidate, reviewLabel, selectAllReady,
  type FirmwareNode, type Look,
} from "./firmwareModel";
import { firmwareCard, selectedOf, type Library } from "./library";
import { clockAt, fwMemory, session, useOtaRead, type OtaRead } from "./firmwareMemory";
import { Place, Versions } from "./FirmwarePrimitives";
import { FirmwareLibrary, SelectedFirmware } from "./FirmwareLibrary";
import { Review, LivingUpdate, NodeFocus } from "./FirmwareOperations";
import { UploadPage } from "./UploadPage";
import { UsbInstall } from "./UsbInstall";
import "./FirmwarePage.css";

const BASE = "/firmware";
const EMPTY_LIBRARY: Library = { listable: false, entries: [] };

export default function FirmwarePage() {
  const { pathname } = useLocation();
  const [params] = useSearchParams();
  useChannel("nodes");
  // USB keeps its own context and polling lifecycle. A status failure on
  // either transport cannot interrupt a flash or erase an OTA request.
  if (pathname.replace(/\/$/, "") === BASE + "/usb" || params.has("reinstall_node") || params.has("flash_session")) {
    return <UsbInstall />;
  }
  return <FirmwareWorkspace />;
}

function FirmwareWorkspace() {
  const location = useLocation();
  const { nodeId } = useParams();
  const pathname = location.pathname.replace(/\/$/, "");
  const search = location.search;
  const [params] = useSearchParams();
  const [explicit, setExplicit] = useState<string | null>(() => fwMemory.firmware(session));
  const [gone, setGone] = useState<string | null>(null);
  const review = pathname === BASE + "/review";
  const read = useOtaRead(review ? params.get("fw") : explicit);
  const fleet = useFleet();
  const look: Look = useCallback((id) => lookOf(fleet.data, id, read.status), [fleet.data, read.status]);
  if (pathname === BASE && explicit && read.live && read.library?.listable && selectedOf(read.library, explicit).gone) {
    setGone(explicit);
    setExplicit(null);
  }
  useEffect(() => { fwMemory.setFirmware(session, explicit); }, [explicit]);
  const chooseFirmware = (sha: string | null) => {
    setGone(null);
    fwMemory.setFirmware(session, sha);
    fwMemory.markChosen(session);
    setExplicit(sha);
  };
  if (pathname === BASE + "/upload") return <UploadPage read={read} onPublished={() => chooseFirmware(null)} />;
  if (review) return <Review key={search} read={read} look={look} />;
  if (pathname === BASE + "/update") return <LivingUpdate key={search} read={read} look={look} />;
  if (nodeId) return <NodeFocus key={nodeId + search} read={read} look={look} nodeId={nodeId} opId={params.get("op")} />;
  const head = <HardwareHeader counts={fleet.counts} historical={fleet.countsHistorical} attention={{ view: "firmware" }} />;
  return <Overview read={read} look={look} head={head} explicit={explicit} onChoose={chooseFirmware} gone={gone} />;
}

export function Overview({ read, look, head, explicit, onChoose, gone }: {
  read: OtaRead;
  look: Look;
  head: React.ReactElement;
  gone?: string | null;
  explicit: string | null;
  onChoose: (sha: string | null) => void;
}) {
  const navigate = useNavigate();
  const library = read.library ?? EMPTY_LIBRARY;
  const picked = selectedOf(library, explicit);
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
  const nodes = read.status ? firmwareNodes(read.status, look, entry) : [];
  const groups = grouped(nodes);

  // A node selection belongs to the firmware it was made for: another file (chosen here, or the
  // hub's current firmware changing under it) clears it, said aloud. Nothing carries over.
  function changeTarget(next: string | null, to: string | null) {
    if (selected.length) {
      const was = library.entries.find((e) => e.sha256 === selectedFor);
      setCleared({ from: was ? firmwareLabel(was.version, was.build_hash) : "another firmware", to });
      setSelected([]);
      setDropped([]);
      setLimitHit(false);
    }
    setSelectedFor(next);
  }
  if (read.live && read.status && selectedFor !== targetSha) {
    changeTarget(targetSha, entry ? firmwareLabel(entry.version, entry.build_hash) : null);
  }

  // Each new hub answer: a node that is no longer ready leaves the selection, said aloud.
  // Nothing is ever added, so a node that becomes ready again stays unselected.
  if (read.live && read.status && selected.length && selectedFor === targetSha) {
    const r = revalidate(selected, nodes);
    if (r.dropped.length) {
      setSelected(r.kept);
      setDropped([...dropped.filter((x) => !r.dropped.some((y) => y.id === x.id)), ...r.dropped]);
    }
  }
  // The selection and the chosen file outlive a visit to a node (this page load only, OD-P42-1).
  useEffect(() => { fwMemory.setSelected(session, selectedFor, selected); }, [selectedFor, selected]);

  if (!read.status || !card) {
    return (
      <div className="hw-workspace hw-workshop hw-fw" data-firmware="no-answer" aria-busy={read.loading || undefined}>
        {head}
        {read.loading
          ? <StateNotice kind="loading" title="Checking firmware…" />
          : <StateNotice kind="unavailable" title="Hub unavailable" action={<Button onClick={read.refresh}>Check again</Button>}>
              Your hub isn't answering, and this browser has no earlier answer. Nothing about firmware is shown until it answers again.
            </StateNotice>}
        <UsbLink />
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
    if (!chosen || historical) return;
    // Withdraw prior intent immediately, even if the next read never returns.
    if (selectedFor !== sha) changeTarget(sha, firmwareLabel(chosen.version, chosen.build_hash));
    onChoose(chosen.current ? null : sha);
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
  const allCurrent = nodes.length > 0 && nodes.every((n) => n.reasons[0]?.code === "already_current");
  const reviewHref = `${BASE}/review?nodes=${selected.map(encodeURIComponent).join(",")}&fw=${targetSha ?? ""}`;

  return (
    <div className="hw-workspace hw-workshop hw-fw" data-firmware="overview" aria-busy={read.loading || undefined} data-historical={historical || undefined} data-selecting={selected.length > 0 || undefined} data-selected-sha={entry?.sha256}>
      {head}
      {read.loading && <StateNotice kind="loading" title="Checking firmware…" />}
      {historical && !read.loading && (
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
              else if (e.key === "ArrowDown") document.querySelector<HTMLElement>("#fw-library [data-fwopt]")?.focus();
            }
          },
        }}
        action={historical
          ? <button type="button" className="hw-filter" data-action="upload" aria-label="Upload firmware" disabled><Upload aria-hidden="true" /></button>
          : <a className="hw-filter" data-action="upload" data-return-id="firmware-upload" href={`${BASE}/upload`} aria-label="Upload firmware" title="Upload firmware"><Upload aria-hidden="true" /></a>}
      >
        {libraryOpen && (
          <FirmwareLibrary
            library={library}
            query={query}
            selected={entry?.sha256 ?? null}
            disabled={historical}
            focusOnOpen={openedBy === "toggle"}
            onChoose={choose}
            onClearSearch={() => { setQuery(""); searchRef.current?.focus(); }}
            onLeave={() => searchRef.current?.focus()}
            onDismiss={() => dismiss(true)}
          />
        )}
      </HardwareToolbar>

      <section className="hw-fw__group hw-fw__selected" aria-labelledby="fw-sel-title" data-group="selected">
        <div className="hw-fw__grouphead">
          <h2 id="fw-sel-title" className="hw-section__title" tabIndex={-1} ref={titleRef}>Selected firmware</h2>
          <button
            type="button"
            ref={toggleRef}
            className="hw-sectionaction hw-fwlibtoggle"
            aria-expanded={libraryOpen}
            aria-controls="fw-library"
            disabled={!canBrowse}
            onClick={() => (libraryOpen ? dismiss(false) : openLibrary("toggle"))}
          >
            Library<ChevronDown aria-hidden="true" className="hw-fwlibtoggle__chev" />
          </button>
        </div>
        <SelectedFirmware status={status} card={card} library={library} historical={historical} />
      </section>
      {!status.library && <StateNotice kind="partial" title="Firmware library unavailable">Your hub did not report which nodes can install the selected file.</StateNotice>}
      {gate && <StateNotice kind="info" title={gate.title} live={false}>{gate.body}</StateNotice>}
      {gone && (
        <StateNotice kind="info" title="The firmware you chose isn't listed any more" action={<Button onClick={() => onChoose(null)}>OK</Button>}>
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
          <span className="hw-fwdropped">
            {dropped.map((d) => <span key={d.id}><strong>{d.name}</strong>: {d.why}</span>)}
          </span>
          {" "}Nothing else was added to it.
        </StateNotice>
      )}

      {groups.updating.length > 0 && (
        <section className="hw-section hw-fw__group" aria-labelledby="fw-updating" data-group="updating">
          <h2 id="fw-updating" className="hw-section__title">Updating <span className="ngds-helper">{groups.updating.length}</span></h2>
          <ul className="hw-fwgrid" role="list">
            {groups.updating.map((n) => <li key={n.id}><LinkCard node={n} historical={historical} /></li>)}
          </ul>
        </section>
      )}

      {showReady && (
        <section className="hw-section hw-fw__group" aria-labelledby="fw-ready" data-group="ready">
          <div className="hw-fw__grouphead">
            <h2 id="fw-ready" className="hw-section__title">Ready to update <span className="ngds-helper">{groups.ready.length}</span></h2>
            {/* A compact section action in the Library's style (P4.2-OE3): Select all ready, or Clear selection once any node is selected. */}
            {groups.ready.length > 1 && !historical && (
              selected.length > 0
                ? <button type="button" className="hw-sectionaction" data-action="clear" onClick={() => { setSelected([]); setLimitHit(false); }}>Clear selection</button>
                : <button type="button" className="hw-sectionaction" data-action="select-all" onClick={() => { setSelected(all.ids); setLimitHit(all.capped); }}>Select all ready</button>
            )}
          </div>
          {groups.ready.length === 0
            ? (
                <p className="ngds-helper hw-fw__empty" data-empty="ready">
                  {allCurrent ? "All nodes are running this firmware."
                    : groups.updating.length > 0 ? "No other node is ready right now." : "No node is ready to update right now."}
                  {!allCurrent && groups.other.length > 0 && " The reasons are under Other nodes."}
                </p>
              )
            : (
                <>
                  <p className="ngds-helper">Choose the nodes to update to {entry ? firmwareLabel(entry.version, entry.build_hash) : "this firmware"}. Nothing is sent until you review and confirm.</p>
                  <ul className="hw-fwgrid" role="list" aria-label="Ready to update">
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
        <section className="hw-section hw-fw__group" aria-labelledby="fw-other" data-group="other">
          <h2 id="fw-other" className="hw-section__title">Other nodes <span className="ngds-helper">{groups.other.length}</span></h2>
          <ul className="hw-fwgrid" role="list">
            {groups.other.map((n) => <li key={n.id}><OtherCard node={n} historical={historical} /></li>)}
          </ul>
        </section>
      )}

      {nodes.length === 0 && <StateNotice kind="empty" title="No nodes yet" live={false}>Once a node is set up, its firmware shows here.</StateNotice>}

      <UsbLink />

      {/* The selection's action, in reach while there is a selection; the count is announced. */}
      <p className="ngds-sr-only" aria-live="polite" data-selection-count>{showReady && groups.ready.length ? (selected.length ? plural(selected.length, "node selected", "nodes selected") : "No node selected") : ""}</p>
      {showReady && selected.length > 0 && (
        <div className="hw-fwbar" data-count={selected.length}>
          <p className="hw-fwbar__count">{plural(selected.length, "node selected", "nodes selected")}</p>
          <Button variant="primary" data-return-id="firmware-review" disabled={historical} onClick={() => navigate(reviewHref)}>
            {reviewLabel(selected.length)}
          </Button>
        </div>
      )}
    </div>
  );
}

function UsbLink() {
  return (
    <div className="hw-actions">
      <ButtonLink href="/firmware/usb" data-return-id="firmware-usb"><Usb aria-hidden="true" /> Install firmware over USB</ButtonLink>
    </div>
  );
}

/** A ready node: the whole card is the selection (P3 selection treatment); its status anchor stays its own. */
function SelectCard({ node, selected, disabled, onToggle }: { node: FirmwareNode; selected: boolean; disabled: boolean; onToggle: () => void }) {
  const id = `fw-sel-${node.id}`;
  return (
    <button
      type="button"
      className="hw-fwcard hw-fwcard--select"
      data-node={node.id}
      data-tone={node.status.tone}
      aria-pressed={selected}
      data-return-id={`firmware-select:${node.id}`}
      aria-labelledby={`${id}-name`}
      aria-describedby={`${id}-ver ${id}-state`}
      disabled={disabled}
      onClick={onToggle}
    >
      <span className="hw-fwcard__anchor"><HardwareStatusAnchor art={<BoardIllustration node={node.art} />} status={node.status} /></span>
      <span className="hw-fwcard__main">
        <span className="hw-fwcard__name" id={`${id}-name`}>{node.name}</span>
        <Place node={node} />
        <Versions node={node} id={`${id}-ver`} />
        <span className="hw-fwcard__state" id={`${id}-state`}>{node.status.text}</span>
      </span>
      <span className="hw-fwcard__mark" aria-hidden="true">{selected && <Check />}</span>
    </button>
  );
}

/** An updating node: opens its Living Update. */
function LinkCard({ node, historical }: { node: FirmwareNode; historical: boolean }) {
  const status = historical ? { ...node.status, tone: "neutral" as const, symbol: "history" as const } : node.status;
  return (
    <a className="hw-fwcard hw-fwcard--link" href={`${BASE}/node/${encodeURIComponent(node.id)}`} data-return-id={`firmware:${node.id}`} data-node={node.id} data-tone={status.tone}>
      <span className="hw-fwcard__anchor"><HardwareStatusAnchor art={<BoardIllustration node={node.art} />} status={status} historical={historical} /></span>
      <span className="hw-fwcard__main">
        <span className="hw-fwcard__name">{node.name}</span>
        <Place node={node} />
        <Versions node={node} />
        <span className="hw-fwcard__state">{historical ? `Last known: ${node.status.text.toLowerCase()}` : node.line}</span>
      </span>
    </a>
  );
}

/** A node that can't be updated now: its real reason; it opens only where there is something to see or do. */
function OtherCard({ node, historical }: { node: FirmwareNode; historical: boolean }) {
  const opens = !historical && (node.recovery.kind === "reanchor" || node.recovery.kind === "usb_reinstall" || node.recovery.kind === "reanchor_refused" || node.op !== null);
  const inner = (
    <>
      <span className="hw-fwcard__anchor"><HardwareStatusAnchor art={<BoardIllustration node={node.art} />} status={node.status} historical={historical} /></span>
      <span className="hw-fwcard__main">
        <span className="hw-fwcard__name">{node.name}</span>
        <Place node={node} />
        <span className="hw-fwcard__versions"><span className="ngds-sr-only">Runs </span><span>{node.from}</span></span>
        <span className="hw-fwcard__state">{node.status.text}</span>
        <span className="hw-fwcard__why">{node.line}{node.reasons.length > 1 ? ` (+${node.reasons.length - 1} more)` : ""}</span>
      </span>
    </>
  );
  return opens
    ? <a className="hw-fwcard hw-fwcard--link" href={`${BASE}/node/${encodeURIComponent(node.id)}`} data-return-id={`firmware:${node.id}`} data-node={node.id} data-tone={node.status.tone}>{inner}</a>
    : <div className="hw-fwcard" data-node={node.id} data-tone={node.status.tone}>{inner}</div>;
}

/** A finished update that did not succeed, beside the card (never inside the selection button). */
function LastOutcomeLink({ node }: { node: FirmwareNode }) {
  const last = lastOutcome(node);
  if (!last) return null;
  return (
    <a className="hw-fwcard__last" data-return-id={`firmware-outcome:${node.id}`} href={`${BASE}/node/${encodeURIComponent(node.id)}`}>
      Last update: {opStatus(last).text.toLowerCase()}<span className="ngds-sr-only"> on {node.name}</span>
    </a>
  );
}
