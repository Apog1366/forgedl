// Tests for the Downloads page Add Download form (Phase 8):
// URL validation, optional output path, duplicate-submission prevention,
// backend error display, and success/list refresh behavior.

import React from "react";
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, fireEvent, cleanup, waitFor } from "@testing-library/react";
import { ForgeProvider } from "../state/ForgeContext";
import Downloads from "./Downloads";
import type { Download } from "../api/types";

class StubWebSocket {
  static instances: StubWebSocket[] = [];
  readyState = 0;
  constructor() {
    StubWebSocket.instances.push(this);
  }
  close() {}
}

// Mutable fetch mock configuration.
let added = false;
let postBehavior: "success" | "hang" | "error" = "success";
let failUrls: string[] = [];
let postResponse: { download_id: number; status: string } = { download_id: 1, status: "pending" };
let fetchCalls: Array<{ url: string; method: string }> = [];

function makeConfig() {
  return {
    chunk_size: 4,
    min_file_size: 1,
    min_chunk_size: 1,
    max_concurrent_files: 2,
    max_concurrent_chunks_per_file: 2,
    max_http_requests: 4,
    timeout: 30,
    retry_attempts: 1,
    retry_backoff_base: 0.5,
    retry_backoff_max: 5,
    max_redirects: 5,
    bandwidth_limit: null,
  };
}

function makeDownload(url: string, outputPath: string): Download {
  return {
    id: 1,
    url,
    output_path: outputPath,
    status: "pending",
    downloaded_bytes: 0,
    total_bytes: null,
    error: null,
    progress: 0,
    created_at: 1700000000,
    updated_at: 1700000000,
    chunks: [],
    actual_size: null,
    verified_size: null,
    sha256: null,
    expected_sha256: null,
    verified_at: null,
    verification_error: null,
  };
}

function installFetch() {
  return vi.fn(async (input: unknown, init?: unknown) => {
    const url = input instanceof URL ? input.href : String(input);
    const method = (init as RequestInit | undefined)?.method ?? "GET";
    fetchCalls.push({ url, method });
    if (method === "POST" && url.includes("/api/v1/downloads")) {
      added = true;
      if (failUrls.length > 0) {
        const requestedUrl = new URL(url).searchParams.get("url");
        if (failUrls.includes(requestedUrl ?? "")) {
          return Promise.resolve({
            ok: false,
            status: 400,
            json: async () => ({
              error: { code: "400", message: "Invalid URL: only HTTP and HTTPS URLs are supported" },
            }),
          });
        }
      }
      if (postBehavior === "hang") {
        return new Promise(() => {});
      }
      if (postBehavior === "error") {
        return Promise.resolve({
          ok: false,
          status: 400,
          json: async () => ({
            error: { code: "400", message: "Invalid URL: only HTTP and HTTPS URLs are supported" },
          }),
        });
      }
      return Promise.resolve({ ok: true, status: 200, json: async () => postResponse });
    }
    if (url.includes("/api/v1/downloads")) {
      return Promise.resolve({
        ok: true,
        status: 200,
        json: async () => ({ downloads: added ? [makeDownload("http://127.0.0.1:8125/file.txt", "file.txt")] : [] }),
      });
    }
    if (url.includes("/api/v1/settings")) {
      return Promise.resolve({ ok: true, status: 200, json: async () => ({ config: makeConfig() }) });
    }
    if (url.includes("/api/v1/system/status")) {
      return Promise.resolve({
        ok: true,
        status: 200,
        json: async () => ({ running: true, pid: 1, lock_fd: false, active_downloads: 0 }),
      });
    }
    return Promise.resolve({ ok: true, status: 200, json: async () => ({}) });
  });
}

async function submitForm() {
  const form = document.querySelector("form");
  if (form) {
    fireEvent.submit(form as HTMLFormElement);
  }
}

function renderDownloads() {
  return render(
    <ForgeProvider>
      <Downloads />
    </ForgeProvider>
  );
}

describe("Downloads Add form", () => {
  beforeEach(() => {
    vi.stubGlobal("WebSocket", StubWebSocket);
    vi.stubGlobal("fetch", installFetch());
    added = false;
    postBehavior = "success";
    failUrls = [];
    fetchCalls = [];
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it("submits a valid HTTP URL and shows a success result", async () => {
    renderDownloads();
    const urlInput = await screen.findByPlaceholderText("https://example.com/file.zip");
    fireEvent.change(urlInput, { target: { value: "http://127.0.0.1:8125/file.txt" } });
    await submitForm();

    await waitFor(() => {
      expect(
        fetchCalls.some((c) => c.method === "POST" && c.url.includes("url=http%3A%2F%2F127.0.0.1%3A8125%2Ffile.txt"))
      ).toBe(true);
    });
    expect(await screen.findByText("Download added (id 1)")).toBeTruthy();

    // The refreshed list contains the new download.
    expect(await screen.findByText("http://127.0.0.1:8125/file.txt")).toBeTruthy();
  });

  it("submits a valid HTTPS URL", async () => {
    renderDownloads();
    const urlInput = await screen.findByPlaceholderText("https://example.com/file.zip");
    fireEvent.change(urlInput, { target: { value: "https://example.com/file.zip" } });
    await submitForm();

    await waitFor(() => {
      expect(
        fetchCalls.some((c) => c.method === "POST" && c.url.includes("url=https%3A%2F%2Fexample.com%2Ffile.zip"))
      ).toBe(true);
    });
  });

  it("passes the optional output path when provided", async () => {
    renderDownloads();
    const urlInput = await screen.findByPlaceholderText("https://example.com/file.zip");
    fireEvent.change(urlInput, { target: { value: "http://127.0.0.1:8125/file.txt" } });
    const outInput = screen.getByPlaceholderText("Auto-derived from URL if empty");
    fireEvent.change(outInput, { target: { value: "/tmp/opencode/out.bin" } });
    await submitForm();

    await waitFor(() => {
      expect(
        fetchCalls.some((c) => c.method === "POST" && c.url.includes("output_path=%2Ftmp%2Fopencode%2Fout.bin"))
      ).toBe(true);
    });
  });

  it("shows a validation error for an invalid URL", async () => {
    renderDownloads();
    const urlInput = await screen.findByPlaceholderText("https://example.com/file.zip");
    fireEvent.change(urlInput, { target: { value: "notaurl" } });
    await submitForm();

    expect(await screen.findByText("Invalid URL: only http and https URLs are supported")).toBeTruthy();
    expect(fetchCalls.filter((c) => c.method === "POST")).toHaveLength(0);
  });

  it("shows a validation error for an empty URL", async () => {
    renderDownloads();
    await screen.findByPlaceholderText("https://example.com/file.zip");
    await submitForm();
    expect(await screen.findByText("URL is required")).toBeTruthy();
    expect(fetchCalls.filter((c) => c.method === "POST")).toHaveLength(0);
  });

  it("displays the backend error message", async () => {
    postBehavior = "error";
    renderDownloads();
    const urlInput = await screen.findByPlaceholderText("https://example.com/file.zip");
    fireEvent.change(urlInput, { target: { value: "http://127.0.0.1:8125/file.txt" } });
    await submitForm();

    expect(await screen.findByText("Invalid URL: only HTTP and HTTPS URLs are supported")).toBeTruthy();
    expect(screen.queryByText(/Download added/)).toBeNull();
  });

  it("prevents duplicate submissions while a request is pending", async () => {
    postBehavior = "hang";
    renderDownloads();
    const urlInput = await screen.findByPlaceholderText("https://example.com/file.zip");
    fireEvent.change(urlInput, { target: { value: "http://127.0.0.1:8125/file.txt" } });
    await submitForm();
    // Second submit while the first request is still pending.
    await submitForm();

    await waitFor(() => {
      expect(fetchCalls.filter((c) => c.method === "POST")).toHaveLength(1);
    });
    expect((screen.getByRole("button", { name: "Add" }) as HTMLButtonElement).disabled).toBe(true);
  });

  async function selectTxtFile(content: string) {
    const file = new File([content], "urls.txt", { type: "text/plain" });
    const input = await screen.findByTestId("txt-file-input");
    fireEvent.change(input, { target: { files: [file] } });
  }

  it("parses a .txt file with multiple URLs (blank lines and comments skipped) and submits each", async () => {
    renderDownloads();
    await selectTxtFile("http://127.0.0.1:8125/a.txt\n\n# a comment\nhttps://example.com/b.txt\n");
    fireEvent.click(screen.getByRole("button", { name: "Parse" }));

    expect(await screen.findByText("2 URLs found")).toBeTruthy();
    expect(screen.getByText("http://127.0.0.1:8125/a.txt")).toBeTruthy();
    expect(screen.getByText("https://example.com/b.txt")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Add all" }));
    await waitFor(() => {
      expect(
        fetchCalls.filter((c) => c.method === "POST" && c.url.includes("url=http%3A%2F%2F127.0.0.1%3A8125%2Fa.txt"))
      ).toHaveLength(1);
    });
    await waitFor(() => {
      expect(
        fetchCalls.filter((c) => c.method === "POST" && c.url.includes("url=https%3A%2F%2Fexample.com%2Fb.txt"))
      ).toHaveLength(1);
    });
    expect(await screen.findByText("2 of 2 added")).toBeTruthy();
  });

  it("shows a validation error for a .txt file with an invalid entry", async () => {
    renderDownloads();
    await selectTxtFile("http://127.0.0.1:8125/a.txt\nnotaurl\n");
    fireEvent.click(screen.getByRole("button", { name: "Parse" }));

    expect(await screen.findByText("Invalid URL on line(s): 2")).toBeTruthy();
    expect(screen.getByText("Line 2: notaurl")).toBeTruthy();
    // No URLs were parsed, so no submission is possible.
    expect(screen.queryByText("URLs found")).toBeNull();
    expect((screen.getByRole("button", { name: "Add all" }) as HTMLButtonElement).disabled).toBe(true);
    expect(fetchCalls.filter((c) => c.method === "POST")).toHaveLength(0);
  });

  it("shows a validation error for a .txt file with no URLs", async () => {
    renderDownloads();
    await selectTxtFile("\n\n# only comments\n");
    fireEvent.click(screen.getByRole("button", { name: "Parse" }));

    expect(await screen.findByText("The input file contains no URLs.")).toBeTruthy();
    expect(fetchCalls.filter((c) => c.method === "POST")).toHaveLength(0);
  });

  it("preserves duplicate URLs from a .txt file", async () => {
    renderDownloads();
    await selectTxtFile("http://127.0.0.1:8125/a.txt\nhttp://127.0.0.1:8125/a.txt\n");
    fireEvent.click(screen.getByRole("button", { name: "Parse" }));

    expect(await screen.findByText("2 URLs found")).toBeTruthy();
    // The URL is previewed twice (duplicates are preserved, like the CLI).
    expect(screen.getAllByText("http://127.0.0.1:8125/a.txt").length).toBe(2);

    fireEvent.click(screen.getByRole("button", { name: "Add all" }));
    await waitFor(() => {
      expect(
        fetchCalls.filter((c) => c.method === "POST" && c.url.includes("url=http%3A%2F%2F127.0.0.1%3A8125%2Fa.txt"))
      ).toHaveLength(2);
    });
    expect(await screen.findByText("2 of 2 added")).toBeTruthy();
  });

  it("lists a large URL list", async () => {
    const lines = Array.from({ length: 60 }, (_, i) => `http://127.0.0.1:8125/f${i}.txt`);
    renderDownloads();
    await selectTxtFile(lines.join("\n") + "\n");
    fireEvent.click(screen.getByRole("button", { name: "Parse" }));

    expect(await screen.findByText("60 URLs found")).toBeTruthy();
  });

  it("reports per-URL results for a batch with partial failure", async () => {
    failUrls = ["http://127.0.0.1:8125/fail.txt"];
    renderDownloads();
    await selectTxtFile("http://127.0.0.1:8125/ok.txt\nhttp://127.0.0.1:8125/fail.txt\n");
    fireEvent.click(screen.getByRole("button", { name: "Parse" }));

    expect(await screen.findByText("2 URLs found")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Add all" }));
    expect(await screen.findByText("1 of 2 added")).toBeTruthy();
    expect(await screen.findByText("Added (id 1)")).toBeTruthy();
    expect(await screen.findByText("Failed: Invalid URL: only HTTP and HTTPS URLs are supported")).toBeTruthy();
  });

  it("prevents duplicate submissions while a batch is being processed", async () => {
    postBehavior = "hang";
    renderDownloads();
    await selectTxtFile("http://127.0.0.1:8125/a.txt\nhttp://127.0.0.1:8125/b.txt\n");
    fireEvent.click(screen.getByRole("button", { name: "Parse" }));

    expect(await screen.findByText("2 URLs found")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Add all" }));

    // The first request is pending; the batch submit controls must be locked.
    await waitFor(() => {
      expect(fetchCalls.filter((c) => c.method === "POST")).toHaveLength(1);
    });
    expect((screen.getByRole("button", { name: "Add all" }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole("button", { name: "Parse" }) as HTMLButtonElement).disabled).toBe(true);
  });
});
