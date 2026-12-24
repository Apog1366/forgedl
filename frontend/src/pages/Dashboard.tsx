// Dashboard page: summary statistics, active download progress, recent activity.

import React from "react";
import { useForge } from "../state/ForgeContext";
import { Loading, EmptyState, StatusBadge, ProgressBar } from "../components/ui";
import { formatSpeed } from "../utils/formatSpeed";

export default function Dashboard() {
  const { downloads, speeds, activity, loading, loadError } = useForge();

  if (loading) {
    return <Loading />;
  }
  if (loadError) {
    return <div className="text-red-500">Failed to load data: {loadError}</div>;
  }

  const total = downloads.length;
  const activeList = downloads.filter((d) => d.status === "downloading" || d.status === "verifying");
  const completed = downloads.filter((d) => d.status === "completed" || d.status === "verified").length;
  const failed = downloads.filter((d) => d.status === "failed").length;

  const lastSpeedKey = Object.keys(speeds).pop();
  const overallSpeed = lastSpeedKey !== undefined ? speeds[Number(lastSpeedKey)] : undefined;

  return (
    <div className="space-y-6">
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <div className="rounded border p-4">
          <div className="text-sm text-gray-500">Total downloads</div>
          <div className="text-2xl font-semibold">{total}</div>
        </div>
        <div className="rounded border p-4">
          <div className="text-sm text-gray-500">Active downloads</div>
          <div className="text-2xl font-semibold">{activeList.length}</div>
        </div>
        <div className="rounded border p-4">
          <div className="text-sm text-gray-500">Completed</div>
          <div className="text-2xl font-semibold">{completed}</div>
        </div>
        <div className="rounded border p-4">
          <div className="text-sm text-gray-500">Failed</div>
          <div className="text-2xl font-semibold">{failed}</div>
        </div>
      </div>

      <div className="rounded border p-4">
        <div className="text-sm text-gray-500">Overall download speed</div>
        <div className="text-2xl font-semibold">
          {formatSpeed(overallSpeed)}
        </div>
      </div>

      <div className="rounded border p-4">
        <div className="mb-2 text-sm text-gray-500">Active download progress</div>
        {activeList.length === 0 ? (
          <EmptyState message="No active downloads." />
        ) : (
          <div className="space-y-3">
            {activeList.map((d) => (
              <div key={d.id}>
                <div className="flex justify-between text-sm">
                  <span className="truncate">{d.url}</span>
                  <span className="text-gray-500">{Math.round(d.progress)}%</span>
                </div>
                <ProgressBar value={d.progress} max={100} />
              </div>
            ))}
          </div>
        )}
      </div>

      <div className="rounded border p-4">
        <div className="mb-2 text-sm text-gray-500">Recent activity</div>
        {activity.length === 0 ? (
          <EmptyState message="No activity yet." />
        ) : (
          <ul className="space-y-1 text-sm">
            {activity.slice(0, 10).map((a, i) => (
              <li key={i}>
                <span className="font-medium">{a.event}</span>{" "}
                <span className="text-gray-500">{new Date(a.at).toLocaleTimeString()}</span>
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
