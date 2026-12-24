// Small presentational helpers shared by the pages.

import React from "react";

const STATUS_STYLES: Record<string, string> = {
  pending: "bg-gray-500",
  downloading: "bg-blue-500",
  completed: "bg-green-500",
  verifying: "bg-purple-500",
  verified: "bg-green-500",
  paused: "bg-amber-500",
  cancelled: "bg-red-500",
  failed: "bg-red-500",
};

export function StatusBadge({ status }: { status: string }) {
  return (
    <span className={`inline-block rounded-full px-2 py-0.5 text-xs font-medium text-white ${STATUS_STYLES[status] ?? "bg-gray-500"}`}>
      {status}
    </span>
  );
}

export function ProgressBar({ value, max }: { value: number; max?: number }) {
  const pct = max !== undefined && max > 0 ? Math.min(100, (value / max) * 100) : Math.min(100, value);
  return (
    <div className="w-full overflow-hidden rounded bg-gray-200 dark:bg-gray-700" role="progressbar" aria-valuenow={Math.round(pct)}>
      <div className="h-2 rounded-full bg-blue-500 transition-all" style={{ width: `${pct}%` }} />
    </div>
  );
}

export function Spinner() {
  return <span className="inline-block h-4 w-4 animate-spin rounded-full border-2 border-blue-500 border-t-transparent" aria-label="loading" />;
}

export function Loading() {
  return (
    <div className="flex items-center gap-2 text-sm text-gray-500">
      <Spinner /> Loading...
    </div>
  );
}

export function EmptyState({ message }: { message: string }) {
  return <div className="rounded border border-dashed p-6 text-center text-sm text-gray-500">{message}</div>;
}

export function ConfirmButton({
  label,
  confirmMessage,
  onConfirm,
  className = "",
}: {
  label: React.ReactNode;
  confirmMessage: string;
  onConfirm: () => void;
  className?: string;
}) {
  return (
    <button
      className={`rounded border px-3 py-1 text-sm ${className}`}
      onClick={() => {
        if (window.confirm(confirmMessage)) {
          onConfirm();
        }
      }}
    >
      {label}
    </button>
  );
}
