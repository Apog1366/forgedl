// Download list shared by the Downloads and History pages.

import React from "react";
import type { Download } from "../api/types";
import { useForge } from "../state/ForgeContext";
import { StatusBadge, ProgressBar, EmptyState } from "./ui";
import { formatSpeed } from "../utils/formatSpeed";

function formatBytes(n: number): string {
  if (n >= 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(2)} MB`;
  if (n >= 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${n} B`;
}

function basename(path: string): string {
  const parts = path.split("/");
  return parts[parts.length - 1] || path;
}

export function DownloadList({
  downloads,
  onSelect,
}: {
  downloads: Download[];
  onSelect?: (id: number) => void;
}) {
  const {
    speeds,
    pauseDownload,
    resumeDownload,
    retryDownload,
    cancelDownload,
    deleteDownload,
  } = useForge();

  if (downloads.length === 0) {
    return <EmptyState message="No downloads yet." />;
  }

  return (
    <div className="space-y-2">
      {downloads.map((d) => {
        const speed = speeds[d.id];
        const total = d.total_bytes ?? null;
        const doneChunks = d.chunks.filter((c) => c.status === "completed" || c.status === "verified").length;
        const totalChunks = d.chunks.length;

        const actionButtons: React.ReactNode[] = [];

        if (d.status === "downloading" || d.status === "verifying" || d.status === "pending") {
          actionButtons.push(
            <button
              key="pause"
              className="rounded border px-2 py-0.5 text-xs"
              onClick={() => void pauseDownload(d.id)}
            >
              Pause
            </button>
          );
        }
        if (d.status === "paused") {
          actionButtons.push(
            <button
              key="resume"
              className="rounded border px-2 py-0.5 text-xs"
              onClick={() => void resumeDownload(d.id)}
            >
              Resume
            </button>
          );
          actionButtons.push(
            <button
              key="cancel"
              className="rounded border px-2 py-0.5 text-xs"
              onClick={() => {
                if (window.confirm(`Cancel download "${basename(d.output_path)}"? This removes the record's active state.`)) {
                  void cancelDownload(d.id);
                }
              }}
            >
              Cancel
            </button>
          );
        }
        if (d.status === "failed" || d.status === "cancelled") {
          actionButtons.push(
            <button
              key="retry"
              className="rounded border px-2 py-0.5 text-xs"
              onClick={() => void retryDownload(d.id)}
            >
              Retry
            </button>
          );
        }
        actionButtons.push(
          <button
            key="delete"
            className="rounded border px-2 py-0.5 text-xs"
            onClick={() => {
              if (window.confirm(`Delete history record for "${basename(d.output_path)}"? The downloaded file is not deleted.`)) {
                void deleteDownload(d.id);
              }
            }}
          >
            Delete
          </button>
        );

        return (
          <div key={d.id} className="rounded border p-3">
            <div className="flex items-center justify-between gap-2">
              <div className="min-w-0">
                <div className="truncate font-medium">{basename(d.output_path) || d.url}</div>
                <div className="truncate text-xs text-gray-500">{d.url}</div>
              </div>
              <StatusBadge status={d.status} />
            </div>
            <div className="mt-2">
              <ProgressBar value={d.progress} max={100} />
            </div>
            <div className="mt-1 flex flex-wrap gap-x-4 gap-y-1 text-xs text-gray-600">
              <span>
                Progress: {Math.round(d.progress)}%
              </span>
              <span>Size: {formatBytes(d.downloaded_bytes)}{total !== null ? ` / ${formatBytes(total)}` : ""}</span>
              <span>Speed: {formatSpeed(speed)}</span>
              <span>
                Chunks: {doneChunks}/{totalChunks}
              </span>
            </div>
            {actionButtons.length > 0 && (
              <div className="mt-2 flex flex-wrap gap-1">{actionButtons}</div>
            )}
            {onSelect && (
              <div className="mt-1">
                <button className="text-xs text-blue-500 underline" onClick={() => onSelect(d.id)}>
                  Details
                </button>
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}
