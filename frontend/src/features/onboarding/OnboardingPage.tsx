import { useEffect, useId, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { ChevronRight, Laptop, Server, Wifi } from "lucide-react";
import { useQueryClient } from "@tanstack/react-query";
import { getNode } from "../../api/nodes";
import type { DiscoveredNodeItem } from "../../api/types";
import { Button } from "../../design-system/primitives/Button";
import { StateNotice } from "../../design-system/primitives/StateNotice";
import { TextField } from "../../design-system/primitives/Field";
import { SchematicArt } from "../../design-system/product/SchematicArt";
import { nodeKeys, useDiscoveredNodes } from "../../hooks/useNodes";
import { useDraftGuard } from "../../hooks/useDraftGuard";
import { useFlashContext } from "../../hooks/useFirmware";
import { useCreateGarden, useGardens } from "../../hooks/useGardens";
import { useSetupState } from "../../hooks/useSetupState";
import { useChannel, useConnectionStatus } from "../../providers/useWebSocket";
import { HubDirectFlash } from "../firmware/HubDirectFlash";
import { WebSerialFlash } from "../firmware/WebSerialFlash";
import { BoardIllustration } from "../illustrations/Illustration";
import { gardenLabel } from "../nodes/configurationModel";
import { resolveOnboardingContextFromSearch } from "./onboardingContext";
import { Title } from "./FirstPieces";
import { Steps } from "./hardware/common";
import { boardTile } from "./boardTile";
import { pathOptions, RECOMMENDATION_REASON, sameDiscovery, serialSupport, type HardwarePath, type PathOption } from "./connection";

// Carry only the optional placement. A pasted discovery URL cannot preselect
// hardware, replay a flash, or smuggle an Apply step into a new setup.
function placement(params: URLSearchParams) {
  const query = new URLSearchParams();
  for (const key of ["garden_id", "system_id"]) {
    const values = params.getAll(key);
    if (values.length === 1 && values[0]) query.set(key, values[0]);
  }
  return query;
}

export default function OnboardingPage() {
  const [params] = useSearchParams();
  const origin = placement(params);
  const path = params.get("path");
  if (path === "garden") return <GardenFirst />;
  if (path === "running") return <Discovery origin={origin} />;
  if (path === "hub_usb" || path === "browser_usb") return <Install key={path} path={path} origin={origin} />;
  return <Start origin={origin} />;
}

function Start({ origin }: { origin: URLSearchParams }) {
  const navigate = useNavigate();
  const setup = useSetupState();
  const gardens = useGardens();
  const flash = useFlashContext();
  const nodes = useDiscoveredNodes();
  useChannel("nodes");
  const available = flash.isSuccess && flash.isFetchedAfterMount && !flash.isPaused ? flash.data : undefined;
  const count = nodes.isSuccess && nodes.isFetchedAfterMount && !nodes.isPaused ? nodes.data.items.length : null;
  const options = pathOptions(available, serialSupport(), count);
  const firstRun = setup.isSuccess && setup.isFetchedAfterMount && !setup.isPaused && setup.data.show_first_run;
  const list = gardens.data?.items ?? [];
  const current = resolveOnboardingContextFromSearch(origin, list);
  const labels = list.map(g => ({ id: g.garden_id, name: g.name }));
  const garden = labels.find(g => g.id === current.gardenId);

  function choose(path: HardwarePath) {
    const query = new URLSearchParams(origin);
    query.set("path", path);
    navigate({ search: query.toString() });
  }
  return (
    <div className="fe-workspace fe-hwentry">
      <div className="fe-hwentry__hero">
        <div className="fe-hwentry__art" aria-hidden="true">
          <span className="fe-hwentry__float"><SchematicArt art="node" decorative /></span>
        </div>
        <Title lead="How would you like to get started?">
          {firstRun ? "Let's connect your first node." : "Let's connect a node."}
        </Title>
        {garden && <p className="ngds-helper fe-hwentry__origin">It will go into {gardenLabel(garden, labels)}. You can change that during setup.</p>}
      </div>
      <ul className="fe-hwentry__options" aria-label="How is your board connected?">
        {options.map(option => <PathCard key={option.id} option={option} onChoose={choose} />)}
      </ul>
      {firstRun && <p className="fe-secondary-path fe-hwentry__secondary">
        <Link className="fe-link" to="?path=garden">I'd rather create a garden first.</Link>
      </p>}
      {available && !available.firmware_version && <p className="ngds-helper">To install via USB, <Link to="/firmware/upload">upload firmware</Link> first.</p>}
      {setup.isError && <StateNotice kind="unavailable" title="First-run status unavailable"
        action={<Button onClick={() => void setup.refetch()}>Check again</Button>} />}
    </div>
  );
}

const ICON: Record<HardwarePath, ReactNode> = {
  hub_usb: <Server aria-hidden="true" />,
  browser_usb: <Laptop aria-hidden="true" />,
  running: <Wifi aria-hidden="true" />,
};

function PathCard({ option: o, onChoose }: { option: PathOption; onChoose: (path: HardwarePath) => void }) {
  const id = useId();
  const unavailable = !o.available;
  return (
    <li className="fe-conn" data-path={o.id} data-recommended={o.recommended || undefined} data-available={o.available}>
      <button
        type="button"
        className="fe-conn__card"
        aria-disabled={unavailable || undefined}
        aria-labelledby={`${id}-title`}
        aria-describedby={[o.recommended && `${id}-tag`, `${id}-summary`, o.indicator && `${id}-indicator`].filter(Boolean).join(" ")}
        onClick={() => { if (!unavailable) onChoose(o.id); }}
      >
        <span className="fe-conn__icon">{ICON[o.id]}</span>
        <span className="fe-conn__text">
          <span className="fe-conn__head">
            <span className="fe-conn__title" id={`${id}-title`}>{o.title}</span>
            {o.recommended && <span className="fe-conn__tag" id={`${id}-tag`}>Suggested</span>}
          </span>
          <span className="fe-conn__summary" id={`${id}-summary`}>{o.summary}</span>
          {o.indicator && <span className="fe-conn__indicator" id={`${id}-indicator`} data-tone={o.indicator.tone}>{o.indicator.text}</span>}
        </span>
        <ChevronRight className="fe-conn__chevron" aria-hidden="true" />
      </button>
      <details className="fe-conn__details">
        <summary>Connection details<span className="ngds-sr-only">: {o.title}</span></summary>
        <div className="fe-conn__details-body">
          <p>{o.body}</p>
          <p className="fe-conn__evidence">{o.evidence}</p>
          {o.recommended && <p>{RECOMMENDATION_REASON[o.id]}</p>}
          <ul className="fe-list">
            {o.requirements.map((r) => <li key={r}>{r}</li>)}
          </ul>
        </div>
      </details>
    </li>
  );
}

function GardenFirst() {
  const [name, setName] = useState("");
  const create = useCreateGarden();
  const connected = useConnectionStatus() === "connected";
  const navigate = useNavigate();
  useDraftGuard(!create.isSuccess && name !== "");
  // The successful creation releases the guard before we leave the page.
  useEffect(() => {
    if (create.data) navigate("/gardens/" + encodeURIComponent(create.data.garden_id), { replace: true });
  }, [create.data, navigate]);
  return (
    <div className="fe-workspace fe-narrow">
      <Title lead="A Garden is a place you grow in: a balcony, a greenhouse, a raised bed. You can add nodes to it whenever you're ready.">Create a garden</Title>
      <TextField label="Garden name" value={name} maxLength={100} disabled={create.isPending}
        onChange={e => setName(e.target.value)} placeholder="Kitchen Garden" />
      {create.isError
        ? <StateNotice kind="error" title="Creation not confirmed">Check your gardens before trying again. {create.error.message}</StateNotice>
        : connected
          ? <StateNotice kind="info" title="Saved right away" live={false}>Creating the Garden saves it on your hub immediately.</StateNotice>
          : <StateNotice kind="info" title="Connection unavailable">Reconnect, then choose Create garden.</StateNotice>}
      <div className="fe-actions">
        <Button variant="primary" disabled={!connected || !name.trim() || create.isPending || create.isSuccess}
          onClick={() => create.mutate({ name: name.trim() })}>Create garden</Button>
        <Link className="fe-link" to="/onboarding">Add a node instead</Link>
      </div>
    </div>
  );
}

function Install({ path, origin }: { path: "hub_usb" | "browser_usb"; origin: URLSearchParams }) {
  const flash = useFlashContext();
  const context = flash.isSuccess && !flash.isPaused && flash.isFetchedAfterMount ? flash.data : undefined;
  const [params] = useSearchParams();
  const running = new URLSearchParams(origin);
  running.set("path", "running");
  const discover = "/onboarding?" + running;
  const waiting = context && path === "hub_usb" && !context.hub_usb_devices.length && !params.get("flash_session");
  return (
    <div className="fe-workspace fe-wizard">
      <Steps current="discover" />
      {!context ? <StateNotice kind={flash.isFetching ? "loading" : "unavailable"} title={flash.isFetching ? "Checking USB…" : "Installation status unavailable"}
        action={<Button onClick={() => void flash.refetch()}>Check again</Button>} />
      : waiting ? <>
          <Title lead="Connect the board to your hub first.">Find your node.</Title>
          <StateNotice kind="empty" title="Your hub doesn't see a USB board" live={false}>
            Plug the board in with a data-capable USB cable. If the board already runs NodeGarden, <Link to={discover}>find it on your network</Link>.
          </StateNotice>
        </>
      : path === "hub_usb"
        ? <HubDirectFlash context={context} discover={discover} />
        : <WebSerialFlash context={context} discover={discover} />}
      <Link className="fe-link" to={{ pathname: "/onboarding", search: origin.toString() }}>Use another connection</Link>
    </div>
  );
}

function Discovery({ origin }: { origin: URLSearchParams }) {
  useChannel("nodes");
  const query = useDiscoveredNodes();
  const navigate = useNavigate();
  const cache = useQueryClient();
  const [checking, setChecking] = useState(false);
  const [error, report] = useState("");
  const pending = useRef<DiscoveredNodeItem | null>(null);
  useLayoutEffect(() => () => { pending.current = null; }, []);
  const nodes = query.isSuccess && query.isFetchedAfterMount && !query.isPaused ? query.data.items : null;
  const lead = !nodes ? undefined : nodes.length > 1 ? "Choose the node you want to set up."
    : nodes.length === 1 ? "Choose this node by its Node ID." : "Waiting for a node to announce itself.";

  async function choose(node: DiscoveredNodeItem) {
    if (pending.current) return;
    pending.current = node;
    setChecking(true);
    report("");
    try {
      const [read, detail] = await Promise.all([query.refetch(), getNode(node.node_id)]);
      if (pending.current !== node) return;
      if (!read.isSuccess || read.isPaused || !sameDiscovery(node, read.data.items, detail)) {
        report("The registration or board changed. Check the Node ID and choose again.");
        return;
      }
      cache.setQueryData(nodeKeys.detail(node.node_id), detail);
      const search = origin.toString();
      navigate({ pathname: `/onboarding/${encodeURIComponent(node.node_id)}`, search, }, {
        state: { selectedRegistration: detail.registration_id, selectedBoard: detail.board_profile_id },
      });
    } catch {
      if (pending.current === node) report("Couldn’t confirm this node. Check the connection and choose again.");
    } finally {
      if (pending.current === node) {
        pending.current = null;
        setChecking(false);
      }
    }
  }

  return (
    <div className="fe-workspace fe-wizard fe-discovery">
      <Steps current="discover" />
      <Title lead={lead}>Find your node.</Title>
      {error && <StateNotice kind="error" title={error} />}
      {!nodes ? <StateNotice kind={query.isFetching ? "loading" : "unavailable"} title={query.isFetching ? "Checking nodes…" : "Discovery unavailable"}
        action={<Button onClick={() => void query.refetch()}>Check again</Button>} />
      : !nodes.length ? (
        <StateNotice kind="empty" title="Nothing has announced itself" live={false}>
          Power the board and keep it within reach of your Wi-Fi. New nodes usually appear within a few seconds of starting.
        </StateNotice>
      ) : (
        <section className="fe-nodelist" aria-labelledby="nodes-title" aria-busy={checking}>
          <h2 id="nodes-title" className="ngds-sr-only">{nodes.length} {nodes.length === 1 ? "node" : "nodes"} found</h2>
          <ul className="fe-nodecards">
            {nodes.map((node, i) => {
              const ambiguous = !node.node_id?.trim() || !node.registration_id ||
                nodes.filter(n => n.node_id?.toLowerCase() === node.node_id?.toLowerCase()).length !== 1;
              const twin = nodes.some(n => n !== node && n.board_profile_id === node.board_profile_id);
              return <NodeChoice key={ambiguous ? i : node.registration_id} node={node} twin={twin} ambiguous={ambiguous}
                checking={checking} onChoose={() => void choose(node)} />;
            })}
          </ul>
          {nodes.length > 1 && (
            <details className="fe-help">
              <summary>How do I tell them apart?</summary>
              <ul className="fe-list">
                <li>Boards of the same model look alike. Compare Node IDs, not Wi-Fi strength.</li>
                <li>Write the Node ID on a label on each board so you'll recognise it later.</li>
                <li>Identification lights aren’t available for these boards.</li>
              </ul>
            </details>
          )}
        </section>
      )}
      <Link className="fe-link" to={{ pathname: "/onboarding", search: origin.toString() }}>Use another connection</Link>
    </div>
  );
}

function NodeChoice({ node, twin, ambiguous, checking, onChoose }: {
  node: DiscoveredNodeItem; twin: boolean; ambiguous: boolean; checking: boolean; onChoose: () => void;
}) {
  const tile = node.board_profile_id && node.board_identity_source !== "unknown"
    ? boardTile({ board_profile_id: node.board_profile_id, display_name: node.board_display_name ?? node.board_profile_id }) : null;
  const titleId = useId();
  const hintId = useId();
  return (
    <li className="fe-nodecard" data-node={node.node_id} data-twin={twin || undefined}>
      <button type="button" className="fe-nodecard__card" onClick={onChoose} disabled={ambiguous || checking}
        aria-labelledby={titleId} aria-describedby={hintId}>
        <span className="fe-nodecard__art" aria-hidden="true"><BoardIllustration node={node} /></span>
        <span className="fe-nodecard__text">
          <span id={titleId} className="fe-nodecard__title">
            <span className="fe-nodecard__model">{tile?.label ?? "Board not reported"}</span>
            <span className="fe-nodecard__id"><span className="ngds-helper">Node ID</span> <span className="fe-mono">{node.node_id || "Unavailable"}</span></span>
          </span>
          <span id={hintId} className="fe-nodecard__hint">
            {ambiguous ? "Your hub couldn’t identify a unique registration. Check Hardware."
              : !tile ? "You'll confirm the board next." : twin ? "Same model as another node here. Check the Node ID."
              : node.board_identity_source === "reported" ? "Board reported by the node" : "Board confirmed by a person"}
          </span>
        </span>
        <ChevronRight aria-hidden="true" className="fe-conn__chevron" />
      </button>
      <details className="fe-conn__details">
        <summary>Identity details<span className="ngds-sr-only">: Node {node.node_id}</span></summary>
        <div className="fe-conn__details-body">
          <dl className="fe-dl">
            <dt>Node ID</dt><dd className="fe-mono">{node.node_id}</dd>
            <dt>Board</dt><dd>{node.board_identity_source}</dd>
            <dt>First seen</dt><dd>{node.discovered_at}</dd>
            <dt>Firmware</dt><dd>{node.fw_version || "—"}</dd>
            <dt>Registration</dt><dd>{node.registration_id || "—"}</dd>
          </dl>
        </div>
      </details>
    </li>
  );
}
