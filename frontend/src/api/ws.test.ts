// Tests for the WebSocket manager: single connection, INITIAL_SYNC
// message handling, controlled backoff reconnection, and dispose.

import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { WebSocketManager } from "./ws";

class FakeWebSocket {
  static instances: FakeWebSocket[] = [];
  static readonly CONNECTING = 0;
  static readonly OPEN = 1;
  static readonly CLOSING = 2;
  static readonly CLOSED = 3;
  url: string;
  readyState = 0;
  onopen: (() => void) | null = null;
  onmessage: ((ev: { data: unknown }) => void) | null = null;
  onclose: ((ev: unknown) => void) | null = null;
  onerror: (() => void) | null = null;

  constructor(url: string) {
    this.url = url;
    FakeWebSocket.instances.push(this);
  }

  close() {
    this.onclose?.({});
  }
}

const INITIAL_SYNC = JSON.stringify({
  event: "INITIAL_SYNC",
  data: { downloads: [], active: {}, timestamp: 0.0, dirty_downloads: {} },
});

describe("WebSocketManager", () => {
  beforeEach(() => {
    FakeWebSocket.instances = [];
    vi.stubGlobal("WebSocket", FakeWebSocket as unknown as typeof WebSocket);
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("connects once and dispatches the INITIAL_SYNC message", () => {
    const mgr = new WebSocketManager("ws://test/api/v1/ws");
    mgr.connect();
    // Duplicate connect must not open a second socket.
    mgr.connect();
    expect(FakeWebSocket.instances.length).toBe(1);
    expect(FakeWebSocket.instances[0].url).toContain("/api/v1/ws");

    const ws = FakeWebSocket.instances[0];
    ws.onopen?.();
    const handler = vi.fn();
    const unsub = mgr.onMessage(handler);

    ws.onmessage?.({ data: INITIAL_SYNC });
    expect(handler).toHaveBeenCalledWith(
      expect.objectContaining({ event: "INITIAL_SYNC" })
    );
    unsub();
  });

  it("reconnects with exponential backoff after close", async () => {
    vi.useFakeTimers();
    const mgr = new WebSocketManager("ws://test/api/v1/ws");
    mgr.connect();
    expect(FakeWebSocket.instances.length).toBe(1);
    const ws = FakeWebSocket.instances[0];
    ws.onclose?.({});
    expect(FakeWebSocket.instances.length).toBe(1);
    vi.advanceTimersByTime(1000);
    expect(FakeWebSocket.instances.length).toBe(2);
    mgr.dispose();
  });

  it("dispose stops reconnection", async () => {
    vi.useFakeTimers();
    const mgr = new WebSocketManager("ws://test/api/v1/ws");
    mgr.connect();
    const ws = FakeWebSocket.instances[0];
    ws.onclose?.({});
    mgr.dispose();
    vi.advanceTimersByTime(10000);
    expect(FakeWebSocket.instances.length).toBe(1);
  });
});
