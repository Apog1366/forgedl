// Tests for the centralized API client: URL building, response parsing,
// and ApiError conversion for backend error envelopes.

import { describe, it, expect, vi, afterEach } from "vitest";
import { api, ApiError } from "./client";
import type { Config } from "./types";

function mockFetch(impl: (url: unknown, init?: unknown) => Promise<unknown>) {
  return vi.fn().mockImplementation(impl);
}

describe("api client", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("listDownloads builds the request URL and parses the response", async () => {
    const fetchMock = mockFetch(async () => ({
      ok: true,
      json: async () => ({ downloads: [{ id: 1, status: "pending" }] }),
    }));
    vi.stubGlobal("fetch", fetchMock);

    const res = await api.listDownloads();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url] = fetchMock.mock.calls[0] as [unknown];
    expect(String(url)).toContain("/api/v1/downloads");
    expect(res.downloads[0].id).toBe(1);
  });

  it("listDownloads passes the statuses filter as a CSV param", async () => {
    const fetchMock = mockFetch(async () => ({
      ok: true,
      json: async () => ({ downloads: [] }),
    }));
    vi.stubGlobal("fetch", fetchMock);

    await api.listDownloads({ statuses: ["downloading", "paused"] });
    const [url] = fetchMock.mock.calls[0] as [unknown];
    const parsed = new URL(String(url));
    expect(parsed.searchParams.get("statuses")).toBe("downloading,paused");
  });

  it("addDownload passes url (and output_path) as query params", async () => {
    const fetchMock = mockFetch(async () => ({
      ok: true,
      json: async () => ({ download_id: 7, status: "queued" }),
    }));
    vi.stubGlobal("fetch", fetchMock);

    await api.addDownload("https://example.com/f.zip", "/tmp/f.zip");
    const [url] = fetchMock.mock.calls[0] as [unknown];
    const parsed = new URL(String(url));
    expect(parsed.searchParams.get("url")).toBe("https://example.com/f.zip");
    expect(parsed.searchParams.get("output_path")).toBe("/tmp/f.zip");
  });

  it("throws ApiError when the backend returns an error envelope", async () => {
    const fetchMock = mockFetch(async () => ({
      ok: false,
      status: 404,
      json: async () => ({ error: { code: "404", message: "Download 5 not found" } }),
    }));
    vi.stubGlobal("fetch", fetchMock);

    const promise = api.getDownload(5);
    await expect(promise).rejects.toMatchObject({ code: "404", status: 404, message: "Download 5 not found" });
  });

  it("throws ApiError on network failure", async () => {
    const fetchMock = mockFetch(async () => {
      throw new TypeError("Failed to fetch");
    });
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.getSystemStatus()).rejects.toMatchObject({ code: "NETWORK" });
  });

  it("getSettings returns the config including default_download_directory", async () => {
    const fetchMock = mockFetch(async () => ({
      ok: true,
      json: async () => ({ config: { chunk_size: 1, min_file_size: 1, min_chunk_size: 1, max_concurrent_files: 1, max_concurrent_chunks_per_file: 1, max_http_requests: 1, timeout: 1, retry_attempts: 1, retry_backoff_base: 1.5, retry_backoff_max: 1, max_redirects: 0, bandwidth_limit: null, default_download_directory: "/tmp/dl" } }),
    }));
    vi.stubGlobal("fetch", fetchMock);

    const res = await api.getSettings();
    expect(res.config.default_download_directory).toBe("/tmp/dl");
  });

  it("updateSettings sends the config (including default_download_directory) as the JSON body", async () => {
    const fetchMock = mockFetch(async () => ({ ok: true, json: async () => ({ config: {} }) }));
    vi.stubGlobal("fetch", fetchMock);

    const config: Config = {
      chunk_size: 1,
      min_file_size: 1,
      min_chunk_size: 1,
      max_concurrent_files: 1,
      max_concurrent_chunks_per_file: 1,
      max_http_requests: 1,
      timeout: 1,
      retry_attempts: 1,
      retry_backoff_base: 1.5,
      retry_backoff_max: 1,
      max_redirects: 0,
      bandwidth_limit: null,
      default_download_directory: "/tmp/dl",
    };
    await api.updateSettings(config);

    const init = fetchMock.mock.calls[0][1] as RequestInit;
    expect(init.body).toBe(JSON.stringify(config));
  });
});
