// System status page: service health, connection status, statistics.

import React from "react";
import { useForge } from "../state/ForgeContext";
import { Loading } from "../components/ui";

export default function SystemStatus() {
  const { systemStatus, wsConnected, downloads, loading, loadError } = useForge();

  if (loading) {
    return <Loading />;
  }
  if (loadError) {
    return <div className="text-red-500">Failed to load data: {loadError}</div>;
  }

  const total = downloads.length;
  const active = downloads.filter((d) => d.status === "downloading" || d.status === "verifying").length;
  const completed = downloads.filter((d) => d.status === "completed" || d.status === "verified").length;
  const failed = downloads.filter((d) => d.status === "failed").length;

  return (
    <div className="space-y-4">
      <div className="rounded border p-4">
        <div className="mb-2 font-medium">Service health</div>
        {systemStatus ? (
          <table className="text-sm">
            <tbody>
              <tr>
                <td>running</td>
                <td>{String(systemStatus.running)}</td>
              </tr>
              <tr>
                <td>pid</td>
                <td>{String(systemStatus.pid)}</td>
              </tr>
              <tr>
                <td>lock_fd</td>
                <td>{String(systemStatus.lock_fd)}</td>
              </tr>
              <tr>
                <td>active_downloads</td>
                <td>{String(systemStatus.active_downloads)}</td>
              </tr>
            </tbody>
          </table>
        ) : (
          <div>no data</div>
        )}
      </div>

      <div className="rounded border p-4">
        <div className="mb-2 font-medium">Connection status</div>
        <div>WebSocket connected: {String(wsConnected)}</div>
      </div>

      <div className="rounded border p-4">
        <div className="mb-2 font-medium">Statistics</div>
        <div>Total: {total}</div>
        <div>Active: {active}</div>
        <div>Completed: {completed}</div>
        <div>Failed: {failed}</div>
      </div>
    </div>
  );
}
