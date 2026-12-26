// Settings page: edit configuration via PUT /api/v1/settings.

import React, { useEffect, useState } from "react";
import { useForge } from "../state/ForgeContext";
import type { Config } from "../api/types";
import { Loading } from "../components/ui";

const FIELDS: { key: keyof Config; label: string }[] = [
  { key: "chunk_size", label: "chunk_size" },
  { key: "min_file_size", label: "min_file_size" },
  { key: "min_chunk_size", label: "min_chunk_size" },
  { key: "max_concurrent_files", label: "max_concurrent_files" },
  { key: "max_concurrent_chunks_per_file", label: "max_concurrent_chunks_per_file" },
  { key: "max_http_requests", label: "max_http_requests" },
  { key: "timeout", label: "timeout" },
  { key: "retry_attempts", label: "retry_attempts" },
  { key: "retry_backoff_base", label: "retry_backoff_base" },
  { key: "retry_backoff_max", label: "retry_backoff_max" },
  { key: "max_redirects", label: "max_redirects" },
  { key: "bandwidth_limit", label: "bandwidth_limit (empty = null)" },
  { key: "default_download_directory", label: "Default Download Directory (empty = derive from URL)" },
];

export default function Settings() {
  const { settings, updateSettings, loading, loadError } = useForge();
  const [draft, setDraft] = useState<Config | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);

  useEffect(() => {
    if (settings && draft === null) {
      setDraft(settings);
    }
  }, [settings, draft]);

  if (loading) {
    return <Loading />;
  }
  if (loadError || draft === null || !settings) {
    return <div className="text-red-500">Failed to load settings: {loadError ?? "no settings"}</div>;
  }

  const setField = (key: keyof Config, value: string) => {
    setDraft((prev) => {
      if (!prev) return prev;
      let parsed: string | number | null = value;
      if (key === "bandwidth_limit") {
        parsed = value === "" ? null : Number(value);
      } else if (key === "default_download_directory") {
        parsed = value === "" ? null : value;
      } else {
        parsed = Number(value);
      }
      return { ...prev, [key]: parsed as Config[typeof key] };
    });
  };

  const handleSave = async () => {
    setError(null);
    setSuccess(null);
    if (draft === null) return;
    try {
      await updateSettings(draft);
      setSuccess("Settings saved.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to update settings");
    }
  };

  return (
    <div className="space-y-4">
      <div className="rounded border p-4">
        <div className="mb-2 font-medium">Settings</div>
        <div className="mb-2 text-sm text-gray-500">
          Note: changing max_http_requests requires a service restart to take effect. The
          default download directory applies to new downloads that do not specify an
          output path; existing download records are not modified.
        </div>
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
          {FIELDS.map(({ key, label }) => (
            <div key={key}>
              <label className="block text-sm">{label}</label>
              <input
                className="w-full rounded border p-1"
                value={
                  key === "bandwidth_limit" || key === "default_download_directory"
                    ? draft[key] === null || draft[key] === undefined
                      ? ""
                      : String(draft[key])
                    : String(draft[key])
                }
                onChange={(e) => setField(key, e.target.value)}
              />
            </div>
          ))}
        </div>
        <button className="mt-3 rounded bg-blue-500 px-3 py-1 text-white" onClick={handleSave}>
          Save
        </button>
        {error && <div className="mt-2 text-sm text-red-500">{error}</div>}
        {success && <div className="mt-2 text-sm text-green-600">{success}</div>}
      </div>
    </div>
  );
}
