import { InstallBoard } from "../onboarding/InstallBoard";
import { installKey } from "../onboarding/connection";
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import {
  getHubDirectFlashStatus, getFlashContext,
  startHubDirectFlash,
  type FlashContext,
  type HubDirectFlashStatus,
} from "../../api/firmware";
import { ApiClientError } from "../../api/client";
import { BoardPicker } from "./BoardPicker";
import { FlashProgress } from "./FlashProgress";
import { FlashFailureNotice } from "./FlashFailureNotice";
import { NodeHandoff } from "./NodeHandoff";
import "./FlashProgress.css";

type Props = {
  context: FlashContext;
  discover?: string;
  /** Set when repairing a node the hub already knows. */
  reinstallNodeId?: string;
  reinstallNodeName?: string | null;
};

// Never hand off a different session or an unverified device as our repair.
function matchesTarget(status: HubDirectFlashStatus, target?: string) {
  if (target === undefined) return status.intent === "install" && status.node_id === null;
  return status.intent === "reinstall" && status.node_id === target &&
    (status.status !== "completed" ||
      status.detected_node_id?.toLowerCase() === target.toLowerCase());
}

/**
 * Hub-Direct flash: the ESP32 is plugged into the hub's USB port and the hub
 * runs the flashing tool. The primary path for a Pi-hosted Alpha install.
 *
 * The session id lives in the URL. A flash takes long enough that people
 * switch tabs and reload, and losing the view while esptool kept running was
 * how someone ended up unplugging a board mid-write.
 */
export function HubDirectFlash({
  context, discover,
  reinstallNodeId,
  reinstallNodeName,
}: Props) {
  const [searchParams, setSearchParams] = useSearchParams();
  const sessionId = searchParams.get("flash_session");

  const [selectedPort, setSelectedPort] = useState("");
  const [selectedBoard, setSelectedBoard] = useState("");
  const key = installKey(context, selectedBoard, selectedPort);
  const sending = useRef(false);
  const current = useRef(key);
  useLayoutEffect(() => {
    current.current = key;
    return () => { current.current = null; };
  }, [key]);

  const [wifiSsid, setWifiSsid] = useState(context.wifi_ssid ?? "");
  const [wifiPassword, setWifiPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);

  const [observed, setStatus] = useState<HubDirectFlashStatus | null>(null);
  const status = observed?.session_id === sessionId ? observed : null;
  const [starting, setStarting] = useState(false);
  const [startError, setStartError] = useState<string | null>(null);
  const [sessionLost, setSessionLost] = useState(false);

  const terminalRef = useRef<HTMLDivElement | null>(null);
  const announcedTerminal = useRef(false);

  const isTerminal =
    status?.status === "completed" || status?.status === "failed";

  // ── Polling ───────────────────────────────────────────────
  useEffect(() => {
    if (!sessionId) return;
    let cancelled = false;

    async function poll() {
      try {
        const next = await getHubDirectFlashStatus(sessionId!);
        if (cancelled) return;
        if (next.session_id !== sessionId || !matchesTarget(next, reinstallNodeId)) {
          setSessionLost(true);
          return true;
        }
        setSessionLost(false);
        setStatus(next);
        return next.status !== "running";
      } catch (err) {
        if (cancelled) return true;
        if (err instanceof ApiClientError && err.status === 404) {
          // The hub does not know this flash. Either it restarted mid-write or
          // the session aged out — and neither of those is "it worked".
          setSessionLost(true);
          return true;
        }
        return false;
      }
    }

    let timer: number | undefined;
    const tick = async () => {
      const done = await poll();
      if (!cancelled && !done) timer = window.setTimeout(tick, 1000);
    };
    void tick();

    return () => {
      cancelled = true;
      if (timer !== undefined) window.clearTimeout(timer);
    };
  }, [sessionId, reinstallNodeId]);

  // Move focus to the outcome once, so a keyboard or screen-reader user is
  // not left at the top of a form that is no longer there.
  useEffect(() => {
    if (isTerminal && !announcedTerminal.current) {
      announcedTerminal.current = true;
      terminalRef.current?.focus();
    }
  }, [isTerminal]);

  const reset = useCallback(() => {
    announcedTerminal.current = false;
    setSelectedPort("");
    setSelectedBoard("");
    setWifiPassword("");
    setStatus(null);
    setSessionLost(false);
    setStartError(null);
    const next = new URLSearchParams(searchParams);
    next.delete("flash_session");
    setSearchParams(next, { replace: true });
  }, [searchParams, setSearchParams]);

  async function handleFlash() {
    if (sending.current || !key || !wifiSsid.trim() || sessionId) return;
    sending.current = true;
    setStartError(null);
    setStarting(true);
    try {
      const fresh = await getFlashContext();
      if (key !== current.current || key !== installKey(fresh, selectedBoard, selectedPort)) {
        setSelectedPort("");
        throw new Error("The USB device or firmware changed. Check the port and board again.");
      }
      const started = await startHubDirectFlash({
        port: selectedPort,
        board_profile_id: selectedBoard,
        wifi_ssid: wifiSsid.trim(),
        wifi_password: wifiPassword,
        ...(reinstallNodeId !== undefined
          ? { intent: "reinstall" as const, node_id: reinstallNodeId }
          : { intent: "install" as const }),
      });
      if (!started.session_id || !matchesTarget(started, reinstallNodeId)
          || started.port !== selectedPort || started.board_profile_id !== selectedBoard) {
        setSessionLost(true);
        return;
      }
      setStatus(started);
      const next = new URLSearchParams(searchParams);
      next.set("flash_session", started.session_id);
      setSearchParams(next, { replace: true });
    } catch (err) {
      setStartError(startErrorMessage(err));
    } finally {
      sending.current = false;
      setStarting(false);
    }
  }

  // ── Preconditions ─────────────────────────────────────────

  if (!sessionId && !context.firmware_version) {
    return (
      <div className="fp-empty" role="status">
        This hub has no firmware to install. <a href="/firmware/upload">Upload firmware</a> to get started.
      </div>
    );
  }

  if (sessionLost) {
    return (
      <div className="fp-outcome fp-outcome--warn" role="alert" tabIndex={-1}>
        <h3>The result of that flash is unknown</h3>
        <p>
          The hub restarted while flashing, so NodeGarden cannot say whether the
          firmware finished writing. Check the Node before starting another installation.
        </p>
        <button className="fp-flash-btn" type="button" onClick={reset}>
          Start again
        </button>
      </div>
    );
  }

  // ── Active or finished flash ──────────────────────────────

  if (status) {
    return (
      <div className="fp-section">
        <FlashProgress status={status} />

        {status.status === "failed" && status.error && (
          <div ref={terminalRef} tabIndex={-1}>
            <FlashFailureNotice
              failure={status.error}
              technicalLog={status.technical_log}
              onRetry={reset}
            />
          </div>
        )}

        {status.status === "completed" && (
          <div ref={terminalRef} tabIndex={-1}>
            <NodeHandoff key={status.session_id} status={status} discover={discover} onFlashAnother={reset} />
          </div>
        )}

        {status.status === "running" && (
          <p className="fp-hint fp-keep-connected">
            Keep the Node plugged in until this finishes.
          </p>
        )}
      </div>
    );
  }

  if (sessionId) return <p role="status">Checking the installation…</p>;

  // ── The form ──────────────────────────────────────────────

  const noDevices = context.hub_usb_devices.length === 0;
  const canFlash = !!key && wifiSsid.trim().length > 0;

  const port = (
      <div className="fp-field">
        <label className="fp-label" htmlFor="fp-port">
          USB port
        </label>
        {noDevices ? (
          <p className="fp-empty" id="fp-port-empty">
            No USB devices detected. Plug the Node into the hub with a USB
            cable that carries data — charge-only cables will not work.
          </p>
        ) : (
          <>
            <select
              id="fp-port"
              className="fp-select"
              value={selectedPort} disabled={starting}
              aria-describedby="fp-port-hint"
              onChange={(e) => setSelectedPort(e.target.value)}
            >
              <option value="">Select a port…</option>
              {context.hub_usb_devices.map((device) => (
                <option key={device.port} value={device.port}>
                  {device.port} — {device.description}
                  {device.serial ? ` (${device.serial})` : ""}
                </option>
              ))}
            </select>
            <span className="fp-hint" id="fp-port-hint">
              If you are not sure which one, unplug the Node and see which entry
              disappears.
            </span>
          </>
        )}
      </div>

  );
  const error = startError && <div className="fp-error" role="alert">{startError}</div>;
  const credentials = (
    <>
      <div className="fp-field">
        <label className="fp-label" htmlFor="fp-ssid">
          Wi-Fi network
        </label>
        <input
          id="fp-ssid"
          type="text"
          className="fp-input"
          placeholder="Your Wi-Fi network name"
          value={wifiSsid} disabled={starting}
          maxLength={32}
          aria-describedby="fp-ssid-hint"
          onChange={(e) => setWifiSsid(e.target.value)}
        />
        <span className="fp-hint" id="fp-ssid-hint">
          The Node joins this network after flashing. It can only use 2.4 GHz
          Wi-Fi — if your router names its bands separately, use the 2.4 GHz one.
        </span>
      </div>

      <div className="fp-field">
        <label className="fp-label" htmlFor="fp-wifi-password">
          Wi-Fi password
        </label>
        <div className="fp-password-row">
          <input
            id="fp-wifi-password"
            type={showPassword ? "text" : "password"}
            className="fp-input"
            placeholder="Wi-Fi password"
            value={wifiPassword} disabled={starting}
            autoComplete="off"
            aria-describedby="fp-wifi-password-hint"
            onChange={(e) => setWifiPassword(e.target.value)}
          />
          <button
            type="button"
            className="fp-reveal-btn"
            aria-pressed={showPassword}
            onClick={() => setShowPassword((value) => !value)}
          >
            {showPassword ? "Hide" : "Show"}
          </button>
        </div>
        <span className="fp-hint" id="fp-wifi-password-hint">
          Leave empty only if the network has no password. NodeGarden writes it
          onto the Node and never shows it again.
        </span>
      </div>

    </>
  );
  if (discover) return (
    <InstallBoard key={JSON.stringify([selectedBoard, selectedPort, key])} port={<>{port}{error}</>} context={context}
      selected={selectedBoard} select={setSelectedBoard} path="your hub" canFlash={canFlash}
      busy={starting} onInstall={handleFlash}>{credentials}</InstallBoard>
  );

  return (
    <div className="fp-section">
      {reinstallNodeId && (
        <div className="fp-reinstall-banner" role="note">
          <strong>
            Reinstalling firmware on {reinstallNodeName || reinstallNodeId}
          </strong>
          <p>
            This erases the software and local settings on this Node.
            NodeGarden keeps its name, Garden assignment and history, and puts
            back the configuration it has on record.
          </p>
        </div>
      )}

      {port}
      <BoardPicker
        profiles={context.board_profiles}
        value={selectedBoard}
        onChange={setSelectedBoard}
      />

      {credentials}
      {error}
      {!reinstallNodeId && <p>Installing NodeGarden replaces the existing firmware and data on this board.</p>}
      <button
        className="fp-flash-btn"
        type="button"
        disabled={!canFlash || starting}
        onClick={handleFlash}
      >
        {starting
          ? "Starting…"
          : reinstallNodeId
            ? "Erase and reinstall firmware"
            : "Install firmware"}
      </button>
    </div>
  );
}

function startErrorMessage(err: unknown): string {
  if (err instanceof ApiClientError) {
    const detail = err.detail as
      | { error?: string; message?: string; field?: string }
      | undefined;
    if (detail?.message) return detail.message;
    if (err.status === 409) {
      return "A flash is already running on that USB port. Wait for it to finish.";
    }
    if (err.status === 422) {
      return "Check the USB port, board and Wi-Fi details, then try again.";
    }
    return err.message;
  }
  return err instanceof Error ? err.message : "Could not start the flash.";
}
