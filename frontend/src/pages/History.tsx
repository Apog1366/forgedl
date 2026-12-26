// History page: terminal-status downloads (completed/verified/failed/cancelled).

import React from "react";
import { useForge } from "../state/ForgeContext";
import { Loading } from "../components/ui";
import { DownloadList } from "../components/DownloadList";

const TERMINAL = new Set(["completed", "verified", "failed", "cancelled"]);

export default function History() {
  const { downloads, loading, loadError } = useForge();

  if (loading) {
    return <Loading />;
  }
  if (loadError) {
    return <div className="text-red-500">Failed to load data: {loadError}</div>;
  }

  const history = downloads.filter((d) => TERMINAL.has(d.status));

  return (
    <div>
      <div className="mb-2 font-medium">History</div>
      <DownloadList downloads={history} />
    </div>
  );
}
