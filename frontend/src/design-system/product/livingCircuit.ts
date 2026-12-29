/**
 * Living Circuit (DS-M01, supersedes the UX V03 outward pulse visually).
 *
 * Trigger: an explicitly represented receipt event of a sensor reading,
 * identified by a monotonically increasing sequence number. Never a timer,
 * an online state or a page visit: receipts that happened before the view
 * mounted do not replay. A burst coalesces into the pulse already playing;
 * a further receipt during the pulse neither restarts nor queues it.
 * Reduced motion swaps the travelling pulse for a brief static glow of the
 * same trace. The assessment aura is independent and never animates.
 */
import { useEffect, useReducer, useRef } from "react";
import type { CircuitSignal } from "./SchematicArt";

/** Event motion duration; mirrors the --motion-circuit token (1100 ms candidate). */
export const CIRCUIT_MS = 1100;

export type CircuitState = {
  signal: CircuitSignal;
  /** Highest receipt sequence already consumed. */
  seenSeq: number;
  /** Pulses played since mount. */
  pulses: number;
  /** Receipts merged into a pulse that was already playing. */
  coalesced: number;
};

export type CircuitAction =
  /** `silent`: consume the receipt without motion (circuit disabled). */
  | { type: "receipt"; seq: number; reducedMotion: boolean; silent?: boolean }
  | { type: "settle" };

export function initialCircuit(seq: number): CircuitState {
  return { signal: "idle", seenSeq: seq, pulses: 0, coalesced: 0 };
}

export function circuitReducer(state: CircuitState, action: CircuitAction): CircuitState {
  if (action.type === "settle") return state.signal === "idle" ? state : { ...state, signal: "idle" };
  if (action.seq <= state.seenSeq) return state;
  if (action.silent) return { ...state, seenSeq: action.seq };
  if (state.signal !== "idle") return { ...state, seenSeq: action.seq, coalesced: state.coalesced + 1 };
  return {
    ...state,
    seenSeq: action.seq,
    signal: action.reducedMotion ? "glow" : "travel",
    pulses: state.pulses + 1,
  };
}

/**
 * @param receiptSeq Sequence of the latest receipt for this node, or 0.
 * @param enabled False when receipts cannot be genuine (hub unavailable,
 *   camera-only node); receipts are then consumed without motion.
 */
export function useLivingCircuit(receiptSeq: number, reducedMotion: boolean, enabled = true): CircuitState {
  const [state, dispatch] = useReducer(circuitReducer, receiptSeq, initialCircuit);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);

  useEffect(() => {
    dispatch({ type: "receipt", seq: receiptSeq, reducedMotion, silent: !enabled });
  }, [receiptSeq, reducedMotion, enabled]);

  useEffect(() => {
    if (state.signal === "idle") return;
    timer.current = setTimeout(() => dispatch({ type: "settle" }), CIRCUIT_MS);
    return () => clearTimeout(timer.current);
    // A new pulse starts only from idle, so `pulses` identifies it.
  }, [state.signal, state.pulses]);

  return state;
}
