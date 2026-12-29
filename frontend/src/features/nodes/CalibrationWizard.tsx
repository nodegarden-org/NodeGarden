/**
 * pH / EC calibration — the calibration adapter over the shared
 * interpretation wizard.
 *
 * Everything the user sees and does lives in InterpretationWizard; this file
 * only maps the calibration session API onto the adapter contract and keeps
 * the apply/ack lifecycle honest (a saved candidate is NOT an applied
 * calibration until the node acknowledges it).
 */

import { useState } from "react";
import { ApiClientError } from "../../api/client";
import type { CalibrationSaveResult } from "../../api/calibration";
import type {
  ActionAvailability,
  CalibrationSummary,
  CalibrationWorkflow,
} from "../../api/nodeDetail";
import { useCalibrationRecord, useCalibrationSession } from "../../hooks/useCalibrationSession";
import { calibrationCandidateCopy } from "./calibrationPresentation";
import {
  InterpretationWizard,
  type InterpretationAdapter,
  type InterpretationBlocker,
  type InterpretationResult,
} from "./interpretation/InterpretationWizard";
import {
  calibrationSignal,
  formatCoefficient,
  type CapturedPoint,
} from "./interpretation/interpretationModel";
import { interpretationProfile } from "./interpretation/sensorProfiles";

type Props = {
  nodeId: string;
  deviceId: string;
  /** The device's configured type — analog_ph or analog_ec. */
  sensorClass: string;
  availability: ActionAvailability | null;
  activeCalibration: CalibrationSummary | null;
  workflow: CalibrationWorkflow | null;
  onClose: () => void;
};

export function CalibrationWizard({
  nodeId,
  deviceId,
  sensorClass,
  availability,
  activeCalibration,
  workflow,
  onClose,
}: Props) {
  const cal = useCalibrationSession(nodeId);
  const [startError, setStartError] = useState<string | null>(null);
  const [pendingCalibrationId, setPendingCalibrationId] = useState<string | null>(null);
  const [captureError, setCaptureError] = useState<string | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);
  // The hook clears the session on save, so the result screen is pinned here.
  const [saveResult, setSaveResult] = useState<CalibrationSaveResult | null>(null);
  const savedRecord = useCalibrationRecord(nodeId, saveResult?.calibration_id ?? null);

  const profile = interpretationProfile(sensorClass);

  // A session belongs to this wizard only if it is for this device.
  const rawSession = cal.session;
  const session = rawSession?.device_id === deviceId ? rawSession : null;
  const otherDevice = rawSession && rawSession.device_id !== deviceId ? rawSession.device_id : null;

  if (!profile) {
    // Defensive: ConfigTab only offers calibratable devices.
    return null;
  }

  const points: CapturedPoint[] = (session?.reference_points ?? []).map((point) => ({
    referenceValue: point.reference_value,
    raw: point.raw_adc,
    stddev: point.stable_stddev,
  }));

  const blockers: InterpretationBlocker[] = [];
  if (otherDevice) {
    blockers.push({
      message: `Another device (${otherDevice}) is calibrating on this node. Only one calibration can run at a time — finish or cancel that one first.`,
    });
  }
  if (workflow?.state === "pending_apply") {
    blockers.push({
      message: "A saved calibration is still waiting for the node to apply it. The current calibration remains active.",
    });
  }
  if (pendingCalibrationId) {
    blockers.push({
      message: "A previous calibration for this device is still waiting for the node to confirm it.",
      action: {
        label: "Discard the stuck calibration & retry",
        run: () => void handleInvalidateAndStart(pendingCalibrationId),
      },
    });
  }

  async function handleStart() {
    setStartError(null);
    setPendingCalibrationId(null);
    try {
      await cal.start.mutateAsync(deviceId);
    } catch (err) {
      const parsed = toStartError(err);
      setStartError(parsed.message);
      setPendingCalibrationId(parsed.pendingCalibrationId);
    }
  }

  async function handleInvalidateAndStart(calibrationId: string) {
    setStartError(null);
    try {
      await cal.invalidate.mutateAsync(calibrationId);
      setPendingCalibrationId(null);
      await cal.start.mutateAsync(deviceId);
    } catch (err) {
      setStartError(toStartError(err).message);
    }
  }

  async function handleCapture(_index: 0 | 1, reference: number) {
    setCaptureError(null);
    try {
      await cal.confirmPoint.mutateAsync(reference);
    } catch (err) {
      setCaptureError(toCaptureMessage(err));
    }
  }

  async function handleApply() {
    setSaveError(null);
    try {
      setSaveResult(await cal.save.mutateAsync());
    } catch (err) {
      setSaveError(toSaveMessage(err));
    }
  }

  async function handleStartOver() {
    setCaptureError(null);
    setSaveError(null);
    try {
      await cal.abort.mutateAsync();
    } catch {
      // The node leaves calibration on its own timeout even if abort fails to
      // deliver; nothing was persisted, so returning to Prepare is safe.
    }
  }

  const adapter: InterpretationAdapter = {
    loading: cal.isLoading && !cal.session,
    loadError: Boolean(cal.error),
    retry: () => void cal.refetch(),
    availability,
    blockers,
    started: session !== null,
    signal: calibrationSignal({
      raw: cal.currentRaw,
      streaming: cal.currentRaw != null,
      isStable: cal.stability?.is_stable ?? session?.status === "stable",
      samples: session?.samples_received ?? 0,
      driftPercent: cal.stability?.drift_percent ?? null,
      stddev: null,
      timedOut: Boolean(session?.timeout_warning),
    }),
    points,
    result: saveResult
      ? buildResult(saveResult, savedRecord.data?.status ?? saveResult.status,
                    Boolean(activeCalibration), savedRecord.isError)
      : null,
    busy: {
      start: cal.start.isPending || cal.invalidate.isPending,
      capture: cal.confirmPoint.isPending,
      apply: cal.save.isPending,
    },
    errors: { start: startError, capture: captureError, apply: saveError },
    start: () => void handleStart(),
    capture: (index, reference) => void handleCapture(index, reference),
    apply: () => void handleApply(),
    startOver: () => void handleStartOver(),
    advanced: buildAdvanced(activeCalibration, saveResult),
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

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function buildAdvanced(
  active: CalibrationSummary | null,
  saved: CalibrationSaveResult | null,
): { label: string; value: string }[] {
  const rows: { label: string; value: string }[] = [];
  if (active) {
    rows.push({ label: "Active slope", value: formatCoefficient(active.slope) });
    rows.push({ label: "Active offset", value: formatCoefficient(active.offset) });
  }
  if (saved) {
    rows.push({ label: "Saved slope", value: formatCoefficient(saved.slope) });
    rows.push({ label: "Saved offset", value: formatCoefficient(saved.offset) });
    rows.push({ label: "Calibration id", value: saved.calibration_id });
  }
  return rows;
}

/**
 * The result screen reports the ACTUAL record status. Calculation success is
 * not apply success — a candidate stays pending until the node acknowledges.
 */
function buildResult(
  saved: CalibrationSaveResult,
  recordStatus: string,
  hasActive: boolean,
  recordUnavailable: boolean,
): InterpretationResult {
  const candidate = calibrationCandidateCopy(recordStatus, hasActive);
  if (candidate.phase === "active") {
    return {
      tone: "applied",
      title: candidate.title,
      body: "The node acknowledged this calibration and it is now active. The previous calibration moved to history.",
      footnote: recordUnavailable
        ? "Candidate reconciliation is temporarily unavailable. No applied success is being assumed."
        : null,
    };
  }
  if (candidate.phase === "invalid") {
    return {
      tone: "rejected",
      title: candidate.title,
      body: `The candidate is invalid. ${candidate.activeTruth} The command lifecycle in Config shows the node's acknowledgement reason when it provides one.`,
      footnote: "The rejected candidate remains in history for technical review.",
    };
  }
  return {
    tone: "pending",
    title: candidate.title,
    body: `The calibration was saved and sent to ${saved.device_id}. ${candidate.activeTruth} It becomes active only once the node's apply acknowledgement is reconciled.`,
    footnote: recordUnavailable
      ? "Candidate reconciliation is temporarily unavailable. No applied success is being assumed."
      : "You can close this dialog; the current and pending calibrations stay visible together in Config.",
  };
}

function toStartError(err: unknown): { message: string; pendingCalibrationId: string | null } {
  if (err instanceof ApiClientError) {
    const pendingId = typeof err.detail?.calibration_id === "string"
      ? (err.detail.calibration_id as string)
      : null;
    if (err.status === 409) {
      if (pendingId || err.code === "pending_apply_exists") {
        return {
          message: "A previous calibration for this device is still waiting for the node to confirm it. Discard it to start fresh, or check the Config tab's calibration list.",
          pendingCalibrationId: pendingId,
        };
      }
      if (err.code === "not_on_demand") {
        return {
          message: "This battery node isn't in on-demand mode. Send it an on-demand command first, then start calibration.",
          pendingCalibrationId: null,
        };
      }
      return {
        message: err.message || "A calibration session is already active for this node. Finish or cancel it before starting another.",
        pendingCalibrationId: pendingId,
      };
    }
    if (err.status === 422) {
      return {
        message: err.message || "This device can't be calibrated. It must be an applied pH or EC sensor in the node's current configuration.",
        pendingCalibrationId: null,
      };
    }
    return { message: err.message || "Could not start calibration.", pendingCalibrationId: null };
  }
  return { message: "Could not start calibration.", pendingCalibrationId: null };
}

function toCaptureMessage(err: unknown): string {
  if (err instanceof ApiClientError) {
    if (err.code === "insufficient_signal_separation") {
      return err.message || "The sensor signal did not change enough between the two references. Check that the probe is in a clearly different liquid, then capture again.";
    }
    if (err.status === 409) {
      return "The reading wasn't stable when it was captured. Let it settle, then capture again.";
    }
    if (err.status === 422) {
      return err.message || "The second reference must differ from the first.";
    }
    return err.message || "Could not capture this reference.";
  }
  return "Could not capture this reference.";
}

function toSaveMessage(err: unknown): string {
  if (err instanceof ApiClientError) {
    if (err.code === "insufficient_signal_separation") {
      return err.message || "The sensor signal did not change enough between the two references. Start over with clearly different conditions.";
    }
    if (err.status === 409) {
      return "Both references are needed before saving. Start over if one is missing.";
    }
    return err.message || "Could not save the calibration.";
  }
  return "Could not save the calibration.";
}
