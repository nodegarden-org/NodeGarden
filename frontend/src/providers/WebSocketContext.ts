import { createContext } from "react";

export type ConnectionStatus =
  | "connecting"
  | "connected"
  | "reconnecting"
  | "disconnected";

export type EventCallback = (payload: Record<string, unknown>) => void;

export type WSContextValue = {
  status: ConnectionStatus;
  reconnectedAt: number;
  subscribe: (channel: string) => void;
  unsubscribe: (channel: string) => void;
  addListener: (
    channel: string,
    event: string,
    cb: EventCallback,
  ) => () => void;
};

export const WSContext = createContext<WSContextValue | null>(null);
