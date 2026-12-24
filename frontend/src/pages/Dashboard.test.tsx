// Loading and error state tests for the Dashboard (data loading via fetch).

import React from "react";
import { describe, it, expect, vi, afterEach } from "vitest";
import { render, screen } from "@testing-library/react";
import { ForgeProvider } from "../state/ForgeContext";
import Dashboard from "./Dashboard";

class StubWebSocket {
  static instances: StubWebSocket[] = [];
  readyState = 0;
  constructor() {
    StubWebSocket.instances.push(this);
  }
  close() {}
}

describe("Dashboard loading/error states", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("shows a loading indicator while data is pending", async () => {
    vi.stubGlobal("WebSocket", StubWebSocket);
    vi.stubGlobal("fetch", vi.fn(() => new Promise(() => {})));
    render(
      <ForgeProvider>
        <Dashboard />
      </ForgeProvider>
    );
    expect(await screen.findByText(/Loading/)).toBeTruthy();
  });

  it("shows an error message when loading fails", async () => {
    vi.stubGlobal("WebSocket", StubWebSocket);
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
    render(
      <ForgeProvider>
        <Dashboard />
      </ForgeProvider>
    );
    expect(await screen.findByText(/Failed to load data/)).toBeTruthy();
  });
});
