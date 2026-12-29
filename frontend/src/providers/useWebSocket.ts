import { useContext, useEffect, useRef, useState } from "react";
import {
  WSContext,
  type ConnectionStatus,
  type WSContextValue,
} from "./WebSocketContext";

function useWS(): WSContextValue {
  const ctx = useContext(WSContext);
  if (!ctx) {
    throw new Error("useWS must be used within <WebSocketProvider>");
  }
  return ctx;
}

/**
 * Subscribe to a WebSocket channel for the lifetime of the
 * component. No return value — events flow through React Query
 * invalidation, not directly to the component.
 */
export function useChannel(channel: string): void {
  const { subscribe, unsubscribe } = useWS();

  useEffect(() => {
    subscribe(channel);
    return () => unsubscribe(channel);
  }, [channel, subscribe, unsubscribe]);
}

/**
 * Subscribe to a channel AND receive the latest event payload
 * directly. For live-streaming use cases only (calibration
 * readings, flash progress).
 */
export function useChannelData<T = Record<string, unknown>>(
  channel: string,
  eventName: string,
): T | null {
  const { subscribe, unsubscribe, addListener } = useWS();
  const [data, setData] = useState<T | null>(null);

  useEffect(() => {
    subscribe(channel);
    const removeListener = addListener(channel, eventName, (payload) => {
      setData(payload as T);
    });

    return () => {
      removeListener();
      unsubscribe(channel);
    };
  }, [channel, eventName, subscribe, unsubscribe, addListener]);

  return data;
}

/**
 * Subscribe to a channel and run a handler for each event of the
 * given name. For components reacting to multiple event types on
 * the same channel (e.g. sensor_reading AND sensor_error) or
 * accumulating state across events. The handler is kept in a ref,
 * so a new handler identity does not cause resubscription.
 */
export function useChannelEvent(
  channel: string,
  eventName: string,
  handler: (payload: Record<string, unknown>) => void,
): void {
  const { subscribe, unsubscribe, addListener } = useWS();
  const handlerRef = useRef(handler);

  useEffect(() => {
    handlerRef.current = handler;
  }, [handler]);

  useEffect(() => {
    subscribe(channel);
    const removeListener = addListener(channel, eventName, (payload) => {
      handlerRef.current(payload);
    });
    return () => {
      removeListener();
      unsubscribe(channel);
    };
  }, [channel, eventName, subscribe, unsubscribe, addListener]);
}

/**
 * Get the current WebSocket connection status.
 * Use for UI banners ("Reconnecting to hub...").
 */
export function useConnectionStatus(): ConnectionStatus {
  return useWS().status;
}

/** Shared route boundary for a node that is removed in another client. */
export function useNodeRemovedSignal(
  nodeId: string,
  handler: (payload: Record<string, unknown>) => void,
): void {
  useChannelEvent("nodes", "node_removed", (payload) => {
    if (payload.node_id === nodeId) handler(payload);
  });
}
