// WebSocket client for /api/v1/ws.
// The backend (src/forgedl/web/ws.py) sends a JSON text frame; the first
// frame on connect is {"event": "INITIAL_SYNC", "data": snapshot}.
// This module guarantees a single connection (singleton) and applies a
// controlled exponential backoff for reconnections.

import type { WsMessage } from "./types";

export type WsMessageHandler = (msg: WsMessage) => void;

export type StatusListener = (connected: boolean) => void;

export class WebSocketManager {
  private static instance: WebSocketManager | null = null;

  private ws: WebSocket | null = null;
  private handlers = new Set<WsMessageHandler>();
  private statusListeners = new Set<StatusListener>();
  private reconnectAttempts = 0;
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  private disposed = false;
  private manuallyClosed = false;
  private url: string;

  constructor(url: string) {
    this.url = url;
  }

  static getInstance(url?: string): WebSocketManager {
    if (!WebSocketManager.instance) {
      WebSocketManager.instance = new WebSocketManager(
        url ?? `${typeof window !== "undefined" ? window.location.origin : ""}/api/v1/ws`
      );
    }
    return WebSocketManager.instance;
  }

  onMessage(handler: WsMessageHandler): () => void {
    this.handlers.add(handler);
    return () => {
      this.handlers.delete(handler);
    };
  }

  onStatusChange(listener: StatusListener): () => void {
    this.statusListeners.add(listener);
    return () => {
      this.statusListeners.delete(listener);
    };
  }

  connect(): void {
    // Prevent duplicate connections: if a socket exists and is
    // CONNECTING or OPEN, do nothing.
    if (this.ws && (this.ws.readyState === WebSocket.OPEN || this.ws.readyState === WebSocket.CONNECTING)) {
      return;
    }
    this.manuallyClosed = false;
    const ws = new WebSocket(this.url);
    this.ws = ws;

    ws.onopen = () => {
      this.reconnectAttempts = 0;
      this.notifyStatus(true);
    };

    ws.onmessage = (ev: MessageEvent) => {
      let msg: unknown = ev.data;
      if (typeof msg === "string") {
        try {
          msg = JSON.parse(msg);
        } catch {
          return;
        }
      }
      if (msg !== null && typeof msg === "object" && "event" in (msg as object)) {
        const handlers = Array.from(this.handlers);
        for (const h of handlers) {
          try {
            h(msg as WsMessage);
          } catch {
            // A handler must never break the socket loop.
          }
        }
      }
    };

    ws.onclose = () => {
      this.ws = null;
      if (this.disposed || this.manuallyClosed) {
        this.notifyStatus(false);
        return;
      }
      this.scheduleReconnect();
    };

    ws.onerror = () => {
      // Errors are followed by onclose; nothing to do here.
    };
  }

  private scheduleReconnect(): void {
    if (this.disposed) {
      return;
    }
    // Controlled exponential backoff: 1s, 2s, 4s, ... capped at 5s.
    const delay = Math.min(1000 * 2 ** this.reconnectAttempts, 5000);
    this.reconnectAttempts++;
    this.reconnectTimer = setTimeout(() => {
      this.reconnectTimer = null;
      this.connect();
    }, delay);
  }

  dispose(): void {
    this.disposed = true;
    if (this.reconnectTimer !== null) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    if (this.ws) {
      this.manuallyClosed = true;
      try {
        this.ws.close();
      } catch {
        // ignore
      }
      this.ws = null;
    }
  }

  private notifyStatus(connected: boolean): void {
    for (const listener of this.statusListeners) {
      try {
        listener(connected);
      } catch {
        // ignore
      }
    }
  }
}

export const webSocketManager = WebSocketManager.getInstance();
