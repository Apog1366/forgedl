// App shell: header, tab navigation, page switching.

import React, { useState } from "react";
import { ForgeProvider, useForge } from "./state/ForgeContext";
import Dashboard from "./pages/Dashboard";
import Downloads from "./pages/Downloads";
import History from "./pages/History";
import Settings from "./pages/Settings";
import SystemStatus from "./pages/SystemStatus";

type Page = "dashboard" | "downloads" | "history" | "settings" | "system";

function Shell() {
  const [page, setPage] = useState<Page>("dashboard");
  const { wsConnected } = useForge();

  const tabs: { key: Page; label: string }[] = [
    { key: "dashboard", label: "Dashboard" },
    { key: "downloads", label: "Downloads" },
    { key: "history", label: "History" },
    { key: "settings", label: "Settings" },
    { key: "system", label: "System" },
  ];

  return (
    <div className="min-h-screen bg-gray-100">
      <header className="border-b bg-white p-4">
        <div className="mx-auto flex max-w-4xl flex-wrap items-center justify-between gap-2">
          <h1 className="text-lg font-semibold">Forge-DL Web</h1>
          <div className="text-sm">WebSocket: {wsConnected ? "connected" : "disconnected"}</div>
        </div>
        <nav className="mx-auto flex max-w-4xl gap-1 p-2">
          {tabs.map((t) => (
            <button
              key={t.key}
              className={`rounded px-3 py-1 ${page === t.key ? "bg-blue-500 text-white" : "bg-white"}`}
              onClick={() => setPage(t.key)}
            >
              {t.label}
            </button>
          ))}
        </nav>
      </header>
      <main className="mx-auto max-w-4xl p-4">
        {page === "dashboard" && <Dashboard />}
        {page === "downloads" && <Downloads />}
        {page === "history" && <History />}
        {page === "settings" && <Settings />}
        {page === "system" && <SystemStatus />}
      </main>
    </div>
  );
}

export default function App() {
  return (
    <ForgeProvider>
      <Shell />
    </ForgeProvider>
  );
}
