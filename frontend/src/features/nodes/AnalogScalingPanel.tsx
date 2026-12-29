/**
 * Soil / generic analog range-setting — the scaling adapter over the shared
 * interpretation wizard.
 *
 * Calibration and scaling still persist through different backends in this
 * pass (calibration coefficients vs. a config revision). That difference stops
 * here: the interaction the user learns is the same one.
 *
 * There is no live calibration stream for these devices — the node publishes
 * on its normal reading interval and the hub captures the latest stored raw
 * with a freshness guard. "Settled" therefore means "a fresh enough reading
 * exists", which is the honest physical reading of the same three states.
 */

import { useEffect, useState } from "react";
import { ApiClientError } from "../../api/client";
import type { ApplyResult } from "../../api/analogScaling";
import type { ActionAvailability, MeasurementInventoryItem } from "../../api/nodeDetail";
import {
  useAnalogScalingStatus,
  useApplyScaling,
  useCaptureAnchor,
  useResetScaling,
} from "../../hooks/useAnalogScaling";
import { useChannelEvent } from "../../providers/useWebSocket";
import {
  InterpretationWizard,
  type InterpretationAdapter,
  type InterpretationBlocker,
} from "./interpretation/InterpretationWizard";
import {
  scalingSignal,
  type CapturedPoint,
  type ReferenceInputSpec,
} from "./interpretation/interpretationModel";
import { interpretationProfile } from "./interpretation/sensorProfiles";

/** Mirrors the hub's analog-scaling capture freshness window. */
const CAPTURE_MAX_AGE_SECONDS = 60;

type Props = {
  nodeId: string;
  deviceId: string;
  deviceType: string;
  syncStatus: string;
  /** Latest inventory row for this device, used to seed the live raw signal. */
  item?: MeasurementInventoryItem | null;
  onClose: () => void;
};

type LiveRaw = { raw: number; at: number };

export function AnalogScalingPanel({
  nodeId,
  deviceId,
  deviceType,
  syncStatus,
  item,
  onClose,
}: Props) {
  const status = useAnalogScalingStatus(nodeId, deviceId);
  const capture = useCaptureAnchor(nodeId, deviceId);
  const apply = useApplyScaling(nodeId, deviceId);
  const reset = useResetScaling(nodeId, deviceId);

  const profile = interpretationProfile(deviceType);
  const isGeneric = deviceType === "generic_analog";

  // generic_analog outputs are the user's own, so its reference control is
  // built here rather than baked into the profile.
  const [genericUnit, setGenericUnit] = useState("");
  const [started, setStarted] = useState(false);
  const [result, setResult] = useState<ApplyResult | null>(null);
  const [captureError, setCaptureError] = useState<string | null>(null);
  const [applyError, setApplyError] = useState<string | null>(null);
  const [genericOutputs, setGenericOutputs] = useState<(number | null)[]>([null, null]);

  // Seed from the stored latest reading, then follow the live stream.
  const [live, setLive] = useState<LiveRaw | null>(null);
  useChannelEvent(`data:${nodeId}`, "sensor_reading", (payload) => {
    const event = payload as unknown as { measurement_id?: string; raw?: number | null };
    if (event.measurement_id !== deviceId || typeof event.raw !== "number") return;
    setLive({ raw: event.raw, at: Date.now() });
  });

  // Reading freshness decides whether a capture can succeed, so the panel has
  // to age its own view of "now" rather than read the clock during render.
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);

  if (!profile) return null;

  const seededRaw = typeof item?.latest?.raw === "number" ? item.latest.raw : null;
  const seededAt = item?.latest?.timestamp ? Date.parse(item.latest.timestamp) : null;
  const currentRaw = live?.raw ?? seededRaw;
  const currentAt = live?.at ?? (seededAt !== null && !Number.isNaN(seededAt) ? seededAt : null);
  const ageSeconds = currentAt !== null ? Math.max(0, (now - currentAt) / 1000) : null;

  const anchors = status.data?.anchors;
  const points: CapturedPoint[] = [];
  for (const [index, spec] of profile.points.entries()) {
    const anchor = spec.anchorKey === "wet" ? anchors?.wet : anchors?.dry;
    if (!anchor) break; // points are captured in order
    points.push({
      referenceValue: spec.fixedValue ?? genericOutputs[index] ?? 0,
      raw: anchor.raw,
      stddev: null,
    });
  }

  const inSync = syncStatus === "in_sync";
  const availability: ActionAvailability = inSync
    ? { availability: "immediate", reason_code: null, reason_message: null }
    : {
        availability: "blocked",
        reason_code: "config_not_in_sync",
        reason_message:
          "The node has not confirmed its current configuration yet. Saving a range is locked until it is back in sync.",
      };

  const blockers: InterpretationBlocker[] = [];
  if (isGeneric && genericUnit.trim() === "") {
    blockers.push({
      message: "Choose the unit this sensor should report in before capturing references.",
    });
  }

  async function handleCapture(index: 0 | 1, reference: number) {
    setCaptureError(null);
    const anchorKey = profile!.points[index].anchorKey === "wet" ? "wet" : "dry";
    if (isGeneric) {
      setGenericOutputs((current) => {
        const next = [...current];
        next[index] = reference;
        return next;
      });
    }
    try {
      await capture.mutateAsync(anchorKey);
    } catch (err) {
      setCaptureError(captureErrorMessage(err));
    }
  }

  async function handleApply() {
    setApplyError(null);
    const body = isGeneric
      ? {
          out_dry: genericOutputs[0] ?? 0,
          out_wet: genericOutputs[1] ?? 0,
          unit: genericUnit.trim(),
        }
      : {
          out_dry: profile!.points[0].fixedValue ?? 0,
          out_wet: profile!.points[1].fixedValue ?? 100,
          unit: "%",
        };
    try {
      setResult(await apply.mutateAsync(body));
    } catch (err) {
      setApplyError(applyErrorMessage(err));
    }
  }

  async function handleStartOver() {
    setCaptureError(null);
    setApplyError(null);
    setGenericOutputs([null, null]);
    setStarted(false);
    try {
      await reset.mutateAsync();
    } catch {
      // Captured anchors are hub-side scratch state; failing to clear them is
      // not a data-integrity problem and re-capturing overwrites them anyway.
    }
  }

  const adapter: InterpretationAdapter = {
    loading: status.isPending,
    loadError: status.isError,
    retry: () => void status.refetch(),
    availability,
    blockers,
    // No session exists for scaling — Prepare is a local step, so that the
    // user still meets the same "read this, then begin" shape.
    started: started || points.length > 0,
    signal: scalingSignal({
      raw: currentRaw,
      ageSeconds,
      maxAgeSeconds: CAPTURE_MAX_AGE_SECONDS,
    }),
    points,
    result: result
      ? {
          tone: "pending",
          title: "Range saved as desired configuration",
          // Saving is not applying: the node keeps running its current
          // configuration until it acknowledges the new revision.
          body: `The applied configuration has not changed. ${profile.resultPendingCopy}`,
          footnote:
            result.config_push?.sync_status === "pending_ack"
              ? "The desired revision was delivered and is waiting for the node to confirm it."
              : "The desired revision follows the normal delivery and acknowledgement lifecycle.",
        }
      : null,
    busy: { start: false, capture: capture.isPending, apply: apply.isPending },
    errors: { start: null, capture: captureError, apply: applyError },
    start: () => setStarted(true),
    capture: (index, reference) => void handleCapture(index, reference),
    apply: () => void handleApply(),
    startOver: () => void handleStartOver(),
    advanced: result
      ? [
          { label: "Raw anchors", value: `${result.params.v_min}–${result.params.v_max} ADC` },
          { label: "Output range", value: `${result.params.out_min}–${result.params.out_max} ${result.params.unit}` },
        ]
      : [],
    referenceOverride: isGeneric ? genericReference(genericUnit) : undefined,
    referenceExtras: isGeneric
      ? <GenericUnitField value={genericUnit} onChange={setGenericUnit} />
      : undefined,
  };

  return (
    <InterpretationWizard
      profile={profile}
      deviceId={deviceId}
      adapter={adapter}
      onClose={onClose}
    />
  );
}

/**
 * generic_analog has no canonical unit — the user defines both the outputs and
 * the unit, so the reference control passes values through untouched.
 */
function genericReference(unit: string): ReferenceInputSpec {
  const shown = unit.trim() || "units";
  return {
    label: "This reading should show",
    helper: "Enter the value this sensor reports at this condition.",
    displayUnit: shown,
    canonicalUnit: shown,
    inputStep: "any",
    presets: [],
    allowCustom: true,
    toCanonical: (value) => value,
    formatDisplay: (value) => String(value),
  };
}

/** Rendered under the reference field — the unit applies to both points. */
function GenericUnitField({ value, onChange }: {
  value: string;
  onChange: (value: string) => void;
}) {
  return (
    <div className="calw-field" style={{ marginTop: "var(--space-sm)" }}>
      <label className="calw-field-label" htmlFor="interp-generic-unit">Unit</label>
      <div className="calw-field-input">
        <input
          id="interp-generic-unit"
          type="text"
          value={value}
          placeholder="e.g. ppm"
          onChange={(event) => onChange(event.target.value)}
        />
      </div>
      <p className="calw-field-hint">The unit both reference values are given in.</p>
    </div>
  );
}

function captureErrorMessage(err: unknown): string {
  if (err instanceof ApiClientError) {
    if (err.code === "stale_reading") {
      const age = err.detail?.age_seconds;
      return `The node's last reading is too old to capture${
        typeof age === "number" ? ` (${formatAge(age)} ago)` : ""
      }. Wait for its next reading, then capture again.`;
    }
    if (err.code === "no_raw") {
      return "This sensor has not published a reading yet. Wait for its first reading, then capture.";
    }
    if (err.code === "device_not_configured") {
      return "This sensor is not part of the node's current configuration yet.";
    }
    return err.message || "Could not capture this reference.";
  }
  return "Could not capture this reference.";
}

function applyErrorMessage(err: unknown): string {
  if (err instanceof ApiClientError) {
    switch (err.code) {
      case "config_not_in_sync":
        return "The node has not confirmed its current configuration yet. Wait until it is back in sync, then save the range.";
      case "raw_equality":
        return "Both references produced the same sensor reading. Put the sensor in clearly different conditions and capture again.";
      case "incomplete":
        return "Capture both references before saving.";
      case "params_required":
        return "Enter both output values and a unit before saving.";
      case "unsupported_type":
        return "This sensor type does not use an analog scaling range.";
      case "device_not_configured":
        return "This sensor is not part of the node's current configuration yet.";
      default:
        return err.message || "Could not save the range.";
    }
  }
  return "Could not save the range.";
}

function formatAge(seconds: number): string {
  if (seconds < 90) return `${Math.round(seconds)} seconds`;
  const minutes = seconds / 60;
  if (minutes < 90) return `${Math.round(minutes)} minutes`;
  const hours = minutes / 60;
  if (hours < 48) return `${Math.round(hours)} hours`;
  return `${Math.round(hours / 24)} days`;
}
