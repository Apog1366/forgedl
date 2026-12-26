// Download details: metadata, status, progress, chunks, verification.

import React, { useEffect, useState } from "react";
import { useForge } from "../state/ForgeContext";
import { api } from "../api/client";
import type { Download, VerifyResult } from "../api/types";
import { StatusBadge, ProgressBar, Loading } from "../components/ui";
import { formatSpeed } from "../utils/formatSpeed";

export default function DownloadDetails({ id }: { id: number }) {
  const { getDownload, speeds, refresh } = useForge();
  const [download, setDownload] = useState<Download | null>(null);
  const [verifyResult, setVerifyResult] = useState<VerifyResult | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    getDownload(id).then((d) => {
      if (!cancelled && d) {
        setDownload(d);
      }
    });
    return () => {
      cancelled = true;
    };
  }, [id, getDownload]);

  if (download === null) {
    return <Loading />;
  }

  const handleVerify = async () => {
    setError(null);
    try {
      setVerifyResult(await api.verifyDownload(id));
      await refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Verification failed");
    }
  };

  return (
    <div className="space-y-4 rounded border p-4">
      <div className="flex items-center justify-between">
        <div className="font-medium">Download #{id}</div>
        <StatusBadge status={download.status} />
      </div>

      <table className="text-sm">
        <tbody>
          <tr>
            <td className="pr-4">URL</td>
            <td>{download.url}</td>
          </tr>
          <tr>
            <td className="pr-4">Output path</td>
            <td>{download.output_path}</td>
          </tr>
          <tr>
            <td className="pr-4">Created</td>
            <td>{new Date(download.created_at * 1000).toLocaleString()}</td>
          </tr>
          <tr>
            <td className="pr-4">Updated</td>
            <td>{new Date(download.updated_at * 1000).toLocaleString()}</td>
          </tr>
        </tbody>
      </table>

      <div>
        <div className="mb-1 text-sm">Progress: {Math.round(download.progress)}%</div>
        <ProgressBar value={download.progress} max={100} />
      </div>

      <div className="text-sm">
        Speed: {formatSpeed(speeds[download.id])}
      </div>

      <div>
        <div className="mb-1 text-sm">Chunks</div>
        {download.chunks.length === 0 ? (
          <div className="text-sm text-gray-500">No chunk information available.</div>
        ) : (
          <table className="w-full text-sm">
            <thead>
              <tr className="text-left">
                <th>ID</th>
                <th>Range</th>
                <th>Downloaded</th>
                <th>Status</th>
                <th>Progress</th>
              </tr>
            </thead>
            <tbody>
              {download.chunks.map((c) => (
                <tr key={c.id}>
                  <td>{c.id}</td>
                  <td>
                    {c.start_byte}-{c.end_byte}
                  </td>
                  <td>{c.downloaded_bytes}</td>
                  <td>{c.status}</td>
                  <td>{Math.round(c.progress)}%</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      <div>
        <div className="mb-1 text-sm">Verification</div>
        <table className="text-sm">
          <tbody>
            <tr>
              <td className="pr-4">actual_size</td>
              <td>{download.actual_size ?? "—"}</td>
            </tr>
            <tr>
              <td className="pr-4">verified_size</td>
              <td>{download.verified_size ?? "—"}</td>
            </tr>
            <tr>
              <td className="pr-4">sha256</td>
              <td>{download.sha256 ?? "—"}</td>
            </tr>
            <tr>
              <td className="pr-4">verified_at</td>
              <td>{download.verified_at ? new Date(download.verified_at * 1000).toLocaleString() : "—"}</td>
            </tr>
            <tr>
              <td className="pr-4">verification_error</td>
              <td>{download.verification_error ?? "—"}</td>
            </tr>
          </tbody>
        </table>
      </div>

      {download.error && (
        <div className="text-sm text-red-500">
          Error: {download.error}
        </div>
      )}

      <button className="rounded bg-blue-500 px-3 py-1 text-white" onClick={() => void handleVerify()}>
        Verify
      </button>
      {verifyResult && (
        <div className="text-sm">
          Verification result: verified={String(verifyResult.verified)}
          {verifyResult.verification_error ? ` (${verifyResult.verification_error})` : ""}
        </div>
      )}
      {error && <div className="text-sm text-red-500">{error}</div>}
    </div>
  );
}
