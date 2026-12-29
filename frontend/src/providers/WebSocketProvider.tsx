import { nodeDetailKeys } from "../hooks/nodeDetailKeys";
import type { NodeSnapshot } from "../api/nodeDetail";
/**
 * NodeGarden WebSocket Provider
 *
 * Single multiplexed WebSocket connection per browser tab.
 * Manages connection lifecycle, subscriptions via reference
 * counting, and event dispatch to React Query.
 */

import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { useQueryClient, type QueryClient } from "@tanstack/react-query";
import { fleetKeys } from "../hooks/fleetKeys";
import { WS_EVENT_MAP } from "./wsEventMap";
import {
  applyQueryInvalidation,
  cancelAssessmentReads,
  clearQueryInvalidationTimers,
} from "./queryInvalidation";
import {
  WS_URL,
  WS_RECONNECT_BASE_MS,
  WS_RECONNECT_MAX_MS,
} from "../lib/constants";
import {
  removeNodeDetailQueries,
} from "./nodeDetailInvalidation";
import {
  WSContext,
  type ConnectionStatus,
  type EventCallback,
  type WSContextValue,
} from "./WebSocketContext";

export function WebSocketProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const [status, setStatus] = useState<ConnectionStatus>("disconnected");

  const [reconnectedAt, setReconnectedAt] = useState(0);

  const connectRef = useRef<() => void>(() => undefined);

  const state = useRef({
    socket: null as WebSocket | null,
    sessionId: null as string | null,
    refCounts: new Map<string, number>(),
    serverChannels: new Set<string>(),
    pendingSubscribe: new Set<string>(),
    pendingUnsubscribe: new Set<string>(),
    flushScheduled: false,
    debounceTimers: new Map<string, ReturnType<typeof setTimeout>>(),
    listeners: new Map<string, Set<EventCallback>>(),
    reconnectAttempts: 0,
    reconnectTimer: null as ReturnType<typeof setTimeout> | null,
    intentionallyClosed: false,
  });

  const sendMessage = useCallback((msg: Record<string, unknown>) => {
    const ws = state.current.socket;
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify(msg));
    }
  }, []);

  const handleEventMessage = useCallback(
    (
      channel: string,
      event: string,
      payload: Record<string, unknown>,
      qc: QueryClient,
    ) => {
      const ruleFactory = WS_EVENT_MAP[event];
      if (ruleFactory) {
        const rule = ruleFactory(payload);
        applyQueryInvalidation(rule, qc, state.current.debounceTimers);
      }

      if (event === "node_removed" && typeof payload.node_id === "string") {
        const key = nodeDetailKeys.node(payload.node_id);
        const snapshot = qc.getQueryData<NodeSnapshot>(key);
        if (payload.registration_id && snapshot?.registration_id === payload.registration_id) {
          removeNodeDetailQueries(qc, payload.node_id);
        } else {
          void qc.invalidateQueries({queryKey:key});
        }
      }

      const listenerKey = `${channel}:${event}`;
      const cbs = state.current.listeners.get(listenerKey);
      if (cbs) {
        for (const cb of cbs) {
          try {
            cb(payload);
          } catch {
            // Keep provider alive even if a consumer callback fails.
          }
        }
      }
    },
    [],
  );

  const handleControlMessage = useCallback(
    (msg: Record<string, unknown>) => {
      const s = state.current;

      switch (msg.type) {
        case "connected": {
          const wasReconnect = s.serverChannels.size > 0 || s.reconnectAttempts > 0;

          s.sessionId = msg.session_id as string;
          s.reconnectAttempts = 0;
          setStatus("connected");

          const activeChannels = Array.from(s.refCounts.entries())
            .filter(([, count]) => count > 0)
            .map(([ch]) => ch);

          if (activeChannels.length > 0) {
            sendMessage({
              action: "subscribe",
              channels: activeChannels,
            });
          }

          if (wasReconnect) {
            // Reconcile every mounted surface after a connection gap. This
            // includes every active Node Detail family and preserves the
            // existing Overview/Garden recovery boundary.
            setReconnectedAt(Date.now());
            void cancelAssessmentReads(queryClient).then(() => queryClient.invalidateQueries());
          }
          break;
        }

        case "subscribed":
          for (const ch of (msg.channels as string[]) ?? []) {
            s.serverChannels.add(ch);
          }
          break;

        case "unsubscribed":
          for (const ch of (msg.channels as string[]) ?? []) {
            s.serverChannels.delete(ch);
          }
          break;
      }
    },
    [queryClient, sendMessage],
  );

  const connect = useCallback(() => {
    const s = state.current;
    if (s.socket && s.socket.readyState <= WebSocket.OPEN) return;

    setStatus(s.reconnectAttempts > 0 ? "reconnecting" : "connecting");

    const ws = new WebSocket(WS_URL);

    ws.onopen = () => {
      // Wait for the hub's "connected" control message.
    };

    ws.onmessage = (ev) => {
      let msg: Record<string, unknown>;
      try {
        msg = JSON.parse(ev.data as string);
      } catch {
        return;
      }

      if ("type" in msg) {
        handleControlMessage(msg);
        return;
      }

      if ("channel" in msg && "event" in msg) {
        handleEventMessage(
          msg.channel as string,
          msg.event as string,
          (msg.payload as Record<string, unknown>) ?? {},
          queryClient,
        );
      }
    };

    ws.onclose = () => {
      s.socket = null;
      s.sessionId = null;
      s.serverChannels.clear();

      if (s.intentionallyClosed) {
        setStatus("disconnected");
        return;
      }

      // Keep the last confirmed list. A response started before the gap
      // must not replace it, even while waiting for the next handshake.
      void queryClient.cancelQueries({ queryKey: fleetKeys.lists() });
      setStatus("reconnecting");
      const delay = Math.min(
        WS_RECONNECT_BASE_MS * 2 ** s.reconnectAttempts,
        WS_RECONNECT_MAX_MS,
      );
      s.reconnectAttempts++;
      s.reconnectTimer = setTimeout(() => connectRef.current(), delay);
    };

    ws.onerror = () => {
      // onerror is followed by onclose — reconnect there.
    };

    s.socket = ws;
  }, [handleControlMessage, handleEventMessage, queryClient]);

  useEffect(() => {
    connectRef.current = connect;
  }, [connect]);

  const scheduleFlush = useCallback(() => {
    const s = state.current;
    if (s.flushScheduled) return;
    s.flushScheduled = true;

    queueMicrotask(() => {
      s.flushScheduled = false;

      const toSubscribe = Array.from(s.pendingSubscribe);
      const toUnsubscribe = Array.from(s.pendingUnsubscribe);
      s.pendingSubscribe.clear();
      s.pendingUnsubscribe.clear();

      if (toSubscribe.length > 0) {
        sendMessage({ action: "subscribe", channels: toSubscribe });
      }
      if (toUnsubscribe.length > 0) {
        sendMessage({ action: "unsubscribe", channels: toUnsubscribe });
      }
    });
  }, [sendMessage]);

  const subscribe = useCallback(
    (channel: string) => {
      const s = state.current;
      const prev = s.refCounts.get(channel) ?? 0;
      s.refCounts.set(channel, prev + 1);

      if (prev === 0) {
        s.pendingUnsubscribe.delete(channel);
        s.pendingSubscribe.add(channel);
        scheduleFlush();
      }
    },
    [scheduleFlush],
  );

  const unsubscribe = useCallback(
    (channel: string) => {
      const s = state.current;
      const prev = s.refCounts.get(channel) ?? 0;
      if (prev <= 0) return;

      const next = prev - 1;
      s.refCounts.set(channel, next);

      if (next === 0) {
        s.pendingSubscribe.delete(channel);
        s.pendingUnsubscribe.add(channel);
        scheduleFlush();
      }
    },
    [scheduleFlush],
  );

  const addListener = useCallback(
    (channel: string, event: string, cb: EventCallback) => {
      const key = `${channel}:${event}`;
      const s = state.current;

      let set = s.listeners.get(key);
      if (!set) {
        set = new Set();
        s.listeners.set(key, set);
      }
      set.add(cb);

      return () => {
        set!.delete(cb);
        if (set!.size === 0) {
          s.listeners.delete(key);
        }
      };
    },
    [],
  );

  useEffect(() => {
    const s = state.current;
    s.intentionallyClosed = false;
    connect();

    return () => {
      s.intentionallyClosed = true;
      if (s.reconnectTimer) clearTimeout(s.reconnectTimer);
      if (s.socket) s.socket.close();

      clearQueryInvalidationTimers(s.debounceTimers);
    };
  }, [connect]);

  const value: WSContextValue = useMemo(
    () => ({
      status,
      reconnectedAt,
      subscribe,
      unsubscribe,
      addListener,
    }),
    [addListener, status, reconnectedAt, subscribe, unsubscribe],
  );

  return <WSContext.Provider value={value}>{children}</WSContext.Provider>;
}
