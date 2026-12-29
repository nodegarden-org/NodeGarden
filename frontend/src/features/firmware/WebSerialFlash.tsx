import { Link } from "react-router-dom";
import { InstallBoard } from "../onboarding/InstallBoard";
import { installKey, installable, serialSupport } from "../onboarding/connection";
import { useState, useRef, useCallback, useEffect } from "react";
import { ESPLoader, Transport } from "esptool-js";
import {
  downloadFlashArtifact,
  downloadNvsImage,
  getFlashContext,
  getFlashPlan,
  type FlashContext,
} from "../../api/firmware";
import { chipFamilyMismatch } from "./chipCompatibility";
import { FlashArtifactError, prepareFlashImages } from "./flashArtifacts";
import "./FlashProgress.css";

type Props = {
  context: FlashContext;
  discover?: string;
};

type FlashState = "idle" | "connecting" | "connected" | "flashing" | "done" | "error";

/**
 * WebSerial Flash: ESP32 plugged into this computer's USB.
 * Uses the Web Serial API + esptool-js to flash directly
 * from the browser. Only works in Chromium-based browsers.
 */
export function WebSerialFlash({ context, discover }: Props) {
  const [state, setState] = useState<FlashState>("idle");
  const [selectedBoard, setSelectedBoard] = useState("");
  const [wifiSsid, setWifiSsid] = useState(context.wifi_ssid ?? "");
  const [wifiPassword, setWifiPassword] = useState("");
  const [chipInfo, setChipInfo] = useState("");
  const [progress, setProgress] = useState(0);
  const [statusMsg, setStatusMsg] = useState("");
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const transportRef = useRef<Transport | null>(null);
  const loaderRef = useRef<ESPLoader | null>(null);

  const portRef = useRef<SerialPort | null>(null);
  const active = useRef(false);
  const writing = useRef(false);
  const hasWebSerial = serialSupport() === "supported";
  const key = installKey(context, selectedBoard);

  useEffect(() => {
    active.current = true;
    function disconnected(event: Event) {
      if (event.target !== portRef.current) return;
      portRef.current = null;
      loaderRef.current = null;
      setState("error");
      setErrorMsg("The USB connection ended. Check the board and reconnect.");
    }
    navigator.serial?.addEventListener("disconnect", disconnected);
    return () => {
      active.current = false;
      navigator.serial?.removeEventListener("disconnect", disconnected);
      if (!writing.current) void transportRef.current?.disconnect().catch(() => {});
    };
  }, []);


  const handleConnect = useCallback(async () => {
    setErrorMsg(null);
    setState("connecting");
    setStatusMsg("Requesting serial port...");

    try {
      const serial = (navigator as unknown as { serial: { requestPort: (opts?: object) => Promise<SerialPort> } }).serial;
      const port = await serial.requestPort({
        filters: [
          { usbVendorId: 0x10c4 }, // CP2102/CP2104
          { usbVendorId: 0x1a86 }, // CH340/CH341
          { usbVendorId: 0x0403 }, // FTDI
          { usbVendorId: 0x303a }, // Espressif native USB
        ],
      });

      if (!active.current) return;
      portRef.current = port;
      setStatusMsg("Opening serial connection...");
      const transport = new Transport(port, false); // Never trace credential-bearing NVS packets.
      transportRef.current = transport;

      setStatusMsg("Connecting to ESP32...");
      const loader = new ESPLoader({
        transport,
        baudrate: 115200,
      });

      await loader.main();
      if (!active.current || portRef.current !== port) {
        await transport.disconnect();
        return;
      }
      loaderRef.current = loader;

      const name = loader.chip?.CHIP_NAME ?? "ESP32";
      setChipInfo(name);
      setStatusMsg(`Connected to ${name}`);
      setState("connected");
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Connection failed";
      if (msg.includes("No port selected") || msg.includes("cancelled")) {
        setState("idle");
        return;
      }
      setErrorMsg(msg);
      setState("error");
    }
  }, []);

  const handleFlash = useCallback(async () => {
    const loader = loaderRef.current;
    const port = portRef.current;
    if (!loader || !port || !key || state !== "connected" || writing.current) return;
    writing.current = true;

    setState("flashing");
    setProgress(0);
    setErrorMsg(null);
    setStatusMsg("Resolving flash plan...");

    try {
      const selectedProfile = context.board_profiles.find(
        (bp) => bp.board_profile_id === selectedBoard,
      );

      if (!selectedProfile) {
        throw new Error("Select a board profile first.");
      }

      if (!wifiSsid.trim()) {
        throw new Error("Enter the WiFi SSID before flashing.");
      }

      if (!wifiPassword) {
        throw new Error("Enter the WiFi password before flashing.");
      }

      // The hub decides what a complete flash is. We execute its plan —
      // bootloader, partition table, otadata, application, provisioning —
      // and never assemble a file list or an offset of our own.
      if (key !== installKey(await getFlashContext(), selectedBoard)) {
        throw new Error("The firmware or board changed. Check the board again.");
      }
      const plan = await getFlashPlan(selectedProfile.board_profile_id);

      // The board in hand must be the chip family the plan was built for.
      // The connect handshake already read CHIP_NAME; until now nothing
      // compared it to anything, so an ESP32-S3 would happily accept an ESP32
      // bootloader and become a board that does not boot and cannot be
      // recognised. Checked here, before the erase — after it there is
      // nothing left to refuse on behalf of.
      if (plan.board_profile_id !== selectedBoard || plan.target_id !== selectedProfile.firmware_target ||
          !loader.chip?.CHIP_NAME) throw new Error("Could not confirm the target board.");
      const mismatch = chipFamilyMismatch(loader.chip?.CHIP_NAME, plan.chip);
      if (mismatch) throw new ChipMismatchError(mismatch);

      // Every byte must be in hand, and match the plan, before the chip is
      // touched. The plan is written after a full erase, so a fetch that
      // failed halfway through would leave a node with no boot code at all,
      // and bytes a browser cached from an earlier hub (issue #48: the old
      // UNDEFINED otadata seed) must never reach the chip: each static
      // artifact's length and SHA-256 are checked against the plan, the
      // provisioning image's length against its partition.
      setStatusMsg("Fetching firmware artifacts from hub...");
      const fileArray = await prepareFlashImages(plan, {
        fetchStatic: async (step) => {
          const resp = await downloadFlashArtifact(step);
          return new Uint8Array(await resp.arrayBuffer());
        },
        fetchGenerated: async () => {
          setStatusMsg("Building node configuration...");
          const nvsResp = await downloadNvsImage({
            board_profile_id: selectedProfile.board_profile_id,
            wifi_ssid: wifiSsid.trim(),
            wifi_password: wifiPassword,
            hub_address: context.hub_address,
          });
          return new Uint8Array(await nvsResp.arrayBuffer());
        },
      });

      setStatusMsg(
        plan.erase_before_write ? "Erasing flash..." : "Writing flash...",
      );
      setProgress(5);

      const ports = await navigator.serial.getPorts();
      if (!active.current || loaderRef.current !== loader || portRef.current !== port || !ports.includes(port)) {
        throw new Error("USB access changed. Reconnect and confirm this board again.");
      }
      await loader.writeFlash({
        fileArray,
        // The plan's flash parameters are the ones the firmware was built
        // with, so the bootloader header is written exactly as the toolchain
        // produced it — the same bytes the other two flash paths write.
        flashSize: asFlashSize(plan.flash_size),
        flashMode: asFlashMode(plan.flash_mode),
        flashFreq: asFlashFreq(plan.flash_freq),
        eraseAll: plan.erase_before_write,
        compress: true,
        reportProgress: (_fileIndex: number, written: number, total: number) => {
          const pct = Math.round((written / total) * 90) + 10;
          setProgress(pct);
          setStatusMsg(`Writing firmware and provisioning... ${Math.round((written / total) * 100)}%`);
        },
      });

      setProgress(100);
      setStatusMsg("Flash complete! Disconnect and power cycle the node. It should appear in onboarding after it joins WiFi.");
      setState("done");
    } catch (err) {
      setErrorMsg(formatWebSerialError(err));
      setState("error");
    } finally {
      writing.current = false;
      if (!active.current) void transportRef.current?.disconnect().catch(() => {});
    }
  }, [context.board_profiles, context.hub_address, state, key,
      selectedBoard, wifiPassword, wifiSsid]);

  const handleDisconnect = useCallback(async () => {
    try {
      if (transportRef.current) {
        await transportRef.current.disconnect();
      }
    } catch {
      // Ignore disconnect errors
    }
    portRef.current = null;
    setSelectedBoard("");
    setWifiPassword("");
    transportRef.current = null;
    loaderRef.current = null;
    setState("idle");
    setProgress(0);
    setStatusMsg("");
    setErrorMsg(null);
    setChipInfo("");
  }, []);

  if (!hasWebSerial) {
    return (
      <div className="fp-empty">
        Web Serial is not available in this browser.
        Use Chrome, Edge, or Brave, or use Hub-Direct Flash instead.
      </div>
    );
  }

  if (!context.firmware_version) {
    return (
      <div className="fp-empty">
        No firmware uploaded yet. <a href="/firmware/upload">Upload firmware</a> before using Web Serial flash.
      </div>
    );
  }

  const credentials = (
    <>
          <div className="fp-field">
            <label htmlFor="serial-ssid" className="fp-label">WiFi SSID</label>
            <input
              id="serial-ssid" type="text"
              className="fp-input"
              placeholder="Your WiFi network name"
              value={wifiSsid}
              onChange={(e) => setWifiSsid(e.target.value)}
            />
          </div>

          <div className="fp-field">
            <label htmlFor="serial-password" className="fp-label">WiFi Password</label>
            <input
              id="serial-password" type="password" autoComplete="off"
              className="fp-input"
              placeholder="Enter WiFi password"
              value={wifiPassword}
              onChange={(e) => setWifiPassword(e.target.value)}
            />
            <span className="fp-hint">The config is written next to the firmware so the node can join your hub after flashing.</span>
          </div>

    </>
  );
  return (
    <div className={discover && state === "connected" ? "fe-stack-tight" : "fp-section"}>
      {state === "idle" && (
        <>
          <p className="fp-desc">
            Connect an ESP32 to this computer via USB. Your browser
            will ask you to select the serial port.
          </p>
          <button className="fp-flash-btn" onClick={handleConnect}>
            Connect to ESP32
          </button>
        </>
      )}

      {state === "connecting" && (
        <div className="fp-status">
          <span className="fp-spinner" />
          <span>{statusMsg}</span>
        </div>
      )}

      {state === "connected" && (
        <>
          <div className="fp-status fp-status--ok">
            <span>✓ Connected to {chipInfo}</span>
          </div>

          {discover ? (
            <InstallBoard key={key} context={context} selected={selectedBoard} select={setSelectedBoard}
              path="this computer" canFlash={!!key && !!wifiSsid.trim() && !!wifiPassword}
              onInstall={handleFlash}>{credentials}</InstallBoard>
          ) : (
            <>
          <div className="fp-field">
            <label className="fp-label">Board Profile</label>
            <select
              className="fp-select" aria-label="Board Profile"
              value={selectedBoard}
              onChange={(e) => setSelectedBoard(e.target.value)}
            >
              <option value="">Select a board…</option>
              {installable(context).map((bp) => (
                <option key={bp.board_profile_id} value={bp.board_profile_id}>
                  {bp.display_name}
                </option>
              ))}
            </select>
          </div>

          {credentials}
          <p>Installing NodeGarden replaces the existing firmware and data on this board.</p>
          <button className="fp-flash-btn" onClick={handleFlash} disabled={!key || !wifiSsid.trim() || !wifiPassword}>
            Erase &amp; install NodeGarden
          </button>
            </>
          )}
          <div className="fp-actions">
            <button className="fp-cancel-btn" onClick={handleDisconnect}>
              Disconnect
            </button>
          </div>
        </>
      )}

      {(state === "flashing" || state === "done") && (
        <div className="fp-progress">
          <div className="fp-progress-header">
            <span className="fp-progress-phase">
              {state === "done" ? "Complete" : "Flashing"}
            </span>
            <span className="fp-progress-pct">{progress}%</span>
          </div>
          <div className="fp-progress-bar">
            <div
              className={`fp-progress-fill ${state === "done" ? "fp-progress-fill--done" : ""}`}
              style={{ width: `${progress}%` }}
            />
          </div>
          <p className="fp-progress-msg">{statusMsg}</p>

          {state === "done" && (
            <div className="fp-done-actions">
              <Link to={discover ?? "/onboarding?path=running"}>Choose your node by its Node ID</Link>
              <button className="fp-flash-btn" onClick={handleDisconnect}>
                Flash Another
              </button>
            </div>
          )}
        </div>
      )}

      {state === "error" && (
        <div>
          <div className="fp-error">{errorMsg}</div>
          <div className="fp-done-actions">
            <button className="fp-flash-btn" onClick={handleDisconnect}>
              Try Again
            </button>
          </div>
        </div>
      )}
    </div>
  );
}


// The hub reports the flash parameters esptool would use. esptool-js accepts a
// closed set of values, so anything outside it falls back to "keep" — which
// leaves the bootloader header exactly as the toolchain built it. That is
// byte-identical to writing the built-in values, so the fallback is safe
// rather than merely tolerant.
const FLASH_SIZES = ["detect", "keep", "256KB", "512KB", "1MB", "2MB", "2MB-c1",
  "4MB", "4MB-c1", "8MB", "16MB", "32MB", "64MB", "128MB"] as const;
const FLASH_MODES = ["keep", "dio", "qio", "dout", "qout"] as const;
const FLASH_FREQS = ["keep", "80m", "60m", "48m", "40m", "30m", "26m", "24m",
  "20m", "16m", "15m", "12m"] as const;

function asFlashSize(value: string): (typeof FLASH_SIZES)[number] {
  return FLASH_SIZES.includes(value as (typeof FLASH_SIZES)[number])
    ? (value as (typeof FLASH_SIZES)[number]) : "keep";
}

function asFlashMode(value: string): (typeof FLASH_MODES)[number] {
  return FLASH_MODES.includes(value as (typeof FLASH_MODES)[number])
    ? (value as (typeof FLASH_MODES)[number]) : "keep";
}

function asFlashFreq(value: string): (typeof FLASH_FREQS)[number] {
  return FLASH_FREQS.includes(value as (typeof FLASH_FREQS)[number])
    ? (value as (typeof FLASH_FREQS)[number]) : "keep";
}


class ChipMismatchError extends Error {
  constructor(detail: string) {
    super(
      `The connected board is ${detail}. Nothing was erased. Pick the board ` +
      `that matches your hardware, or connect the board you meant to flash.`,
    );
    this.name = "ChipMismatchError";
  }
}

function formatWebSerialError(err: unknown) {
  // A refused artifact says which one and that nothing was erased.
  if (err instanceof FlashArtifactError) return err.message;
  if (err instanceof Error) {
    if (err.message.includes("Not found") || err.message.includes("404")) {
      return "No firmware uploaded yet. Upload a firmware binary before flashing.";
    }
    return err.message;
  }
  return "Flash failed";
}
