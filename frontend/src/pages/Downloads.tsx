// Downloads page: add-download form plus the download list (with actions).

import React, { useState } from "react";
import { useForge } from "../state/ForgeContext";
import { Loading, EmptyState } from "../components/ui";
import { DownloadList } from "../components/DownloadList";
import DownloadDetails from "./DownloadDetails";
import { parseUrlList, readFileText } from "../utils/urlList";
import type { InvalidUrlLine } from "../utils/urlList";

interface BatchResult {
  url: string;
  ok: boolean;
  id?: number;
  error?: string;
}

export default function Downloads() {
  const { downloads, loading, loadError, addDownload } = useForge();
  const [url, setUrl] = useState("");
  const [outputPath, setOutputPath] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [selectedId, setSelectedId] = useState<number | null>(null);

  // .txt batch upload state.
  const [txtFile, setTxtFile] = useState<File | null>(null);
  const [parsedUrls, setParsedUrls] = useState<string[] | null>(null);
  const [parseError, setParseError] = useState<string | null>(null);
  const [invalidEntries, setInvalidEntries] = useState<InvalidUrlLine[]>([]);
  const [batchResults, setBatchResults] = useState<BatchResult[] | null>(null);
  const [parsing, setParsing] = useState(false);

  if (loading) {
    return <Loading />;
  }
  if (loadError) {
    return <div className="text-red-500">Failed to load data: {loadError}</div>;
  }

  const isValidHttpUrl = (value: string): boolean => {
    try {
      const parsed = new URL(value);
      return parsed.protocol === "http:" || parsed.protocol === "https:";
    } catch {
      return false;
    }
  };

  const handleAdd = async (e: React.FormEvent) => {
    e.preventDefault();
    if (submitting) {
      return;
    }
    if (!url.trim()) {
      setError("URL is required");
      return;
    }
    if (!isValidHttpUrl(url.trim())) {
      setError("Invalid URL: only http and https URLs are supported");
      return;
    }
    setError(null);
    setSuccess(null);
    setSubmitting(true);
    try {
      const result = await addDownload(url.trim(), outputPath.trim() || undefined);
      setUrl("");
      setOutputPath("");
      setSuccess(`Download added (id ${result.download_id})`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to add download");
    } finally {
      setSubmitting(false);
    }
  };

  const handleTxtFileChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    setTxtFile(e.target.files && e.target.files.length > 0 ? e.target.files[0] : null);
    setParsedUrls(null);
    setParseError(null);
    setInvalidEntries([]);
    setBatchResults(null);
  };

  // Parse the selected .txt file (same rules as the CLI `-i` parser).
  const handleParse = async () => {
    if (!txtFile) {
      return;
    }
    setParsing(true);
    setParseError(null);
    setInvalidEntries([]);
    setParsedUrls(null);
    try {
      const text = await readFileText(txtFile);
      const { urls, invalid } = parseUrlList(text);
      if (invalid.length > 0) {
        setInvalidEntries(invalid);
        setParseError(`Invalid URL on line(s): ${invalid.map((e) => e.line).join(", ")}`);
        return;
      }
      if (urls.length === 0) {
        setParseError("The input file contains no URLs.");
        return;
      }
      setParsedUrls(urls);
    } catch (err) {
      setParseError(err instanceof Error ? err.message : "Failed to read file");
    } finally {
      setParsing(false);
    }
  };

  // Submit every parsed URL (one request per URL, same as the single form).
  const handleAddAll = async () => {
    if (!parsedUrls || submitting) {
      return;
    }
    setSubmitting(true);
    setError(null);
    setSuccess(null);
    const results: BatchResult[] = [];
    try {
      for (const url of parsedUrls) {
        try {
          const result = await addDownload(url, outputPath.trim() || undefined);
          results.push({ url, ok: true, id: result.download_id });
        } catch (err) {
          results.push({
            url,
            ok: false,
            error: err instanceof Error ? err.message : "Failed to add download",
          });
        }
      }
      setBatchResults(results);
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="space-y-6">
      <form onSubmit={handleAdd} className="space-y-2 rounded border p-4">
        <div className="font-medium">Add download</div>
        <div>
          <label className="block text-sm">URL</label>
          <input
            className="w-full rounded border p-1"
            value={url}
            onChange={(e) => setUrl(e.target.value)}
            placeholder="https://example.com/file.zip"
          />
        </div>
        <div>
          <label className="block text-sm">Output path (optional)</label>
          <input
            className="w-full rounded border p-1"
            value={outputPath}
            onChange={(e) => setOutputPath(e.target.value)}
            placeholder="Auto-derived from URL if empty"
          />
        </div>
        <button className="rounded bg-blue-500 px-3 py-1 text-white" type="submit" disabled={submitting}>
          Add
        </button>
        {error && <div className="text-sm text-red-500">{error}</div>}
        {success && <div className="text-sm text-green-600">{success}</div>}
      </form>

      <div className="space-y-2 rounded border p-4">
        <div className="font-medium">Add from .txt file</div>
        <div>
          <label className="block text-sm" htmlFor="txt-file-input">File (.txt)</label>
          <input
            id="txt-file-input"
            data-testid="txt-file-input"
            type="file"
            accept=".txt"
            className="w-full rounded border p-1"
            onChange={handleTxtFileChange}
            disabled={submitting}
          />
        </div>
        <div>
          <button
            className="rounded bg-blue-500 px-3 py-1 text-white"
            type="button"
            onClick={handleParse}
            disabled={parsing || submitting || !txtFile}
          >
            Parse
          </button>
        </div>
        {txtFile && <div className="text-sm">Selected file: {txtFile.name}</div>}
        {parsing && <div className="text-sm">Parsing…</div>}
        {parseError && <div className="text-sm text-red-500">{parseError}</div>}
        {invalidEntries.length > 0 && (
          <ul className="text-sm text-red-500">
            {invalidEntries.map((entry) => (
              <li key={entry.line}>{`Line ${entry.line}: ${entry.text}`}</li>
            ))}
          </ul>
        )}
        {parsedUrls && (
          <div className="space-y-1">
            <div className="text-sm">{parsedUrls.length} URLs found</div>
            <ul className="text-sm">
              {parsedUrls.map((u) => (
                <li key={u}>{u}</li>
              ))}
            </ul>
          </div>
        )}
        <div>
          <button
            className="rounded bg-blue-500 px-3 py-1 text-white"
            type="button"
            onClick={handleAddAll}
            disabled={!parsedUrls || submitting}
          >
            Add all
          </button>
        </div>
        {batchResults && (
          <div className="space-y-1">
            <div className="text-sm">
              {batchResults.filter((r) => r.ok).length} of {batchResults.length} added
            </div>
            <ul className="text-sm">
              {batchResults.map((r) => (
                <li key={r.url}>
                  {r.ok ? `Added (id ${r.id})` : `Failed: ${r.error}`}
                </li>
              ))}
            </ul>
          </div>
        )}
      </div>

      {selectedId !== null && <DownloadDetails id={selectedId} />}

      <div>
        <div className="mb-2 font-medium">Downloads</div>
        <DownloadList
          downloads={downloads}
          onSelect={(id) => {
            setSelectedId(id);
          }}
        />
      </div>
    </div>
  );
}
