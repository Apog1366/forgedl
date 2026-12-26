// Tests for the shared download list: rendering and per-status actions.

import React from "react";
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, fireEvent, cleanup } from "@testing-library/react";
import { DownloadList } from "./DownloadList";
import type { Download } from "../api/types";

const { pauseDownload, resumeDownload, retryDownload, cancelDownload, deleteDownload } = vi.hoisted(
  () => ({
    pauseDownload: vi.fn(),
    resumeDownload: vi.fn(),
    retryDownload: vi.fn(),
    cancelDownload: vi.fn(),
    deleteDownload: vi.fn(),
  })
);

vi.mock("../state/ForgeContext", () => ({
  useForge: () => ({
    speeds: {},
    pauseDownload,
    resumeDownload,
    retryDownload,
    cancelDownload,
    deleteDownload,
  }),
}));

function makeDownload(status: Download["status"]): Download {
  return {
    id: 1,
    url: "https://example.com/file.zip",
    output_path: "/tmp/file.zip",
    status,
    downloaded_bytes: 100,
    total_bytes: 1000,
    error: null,
    progress: 10,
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

describe("DownloadList", () => {
  beforeEach(() => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
  });
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("renders download rows with status and progress", () => {
    render(<DownloadList downloads={[makeDownload("downloading")]} onSelect={vi.fn()} />);
    expect(screen.getByText("file.zip")).toBeTruthy();
    expect(screen.getByText("https://example.com/file.zip")).toBeTruthy();
    expect(screen.getByText("downloading")).toBeTruthy();
    expect(screen.getByText("Pause")).toBeTruthy();
  });

  it("calls pauseDownload when Pause is clicked", () => {
    render(<DownloadList downloads={[makeDownload("downloading")]} onSelect={vi.fn()} />);
    fireEvent.click(screen.getByText("Pause"));
    expect(pauseDownload).toHaveBeenCalledWith(1);
  });

  it("offers Resume and Cancel for a paused download", () => {
    render(<DownloadList downloads={[makeDownload("paused")]} onSelect={vi.fn()} />);
    expect(screen.getByText("Resume")).toBeTruthy();
    expect(screen.getByText("Cancel")).toBeTruthy();
  });

  it("calls cancelDownload when Cancel is clicked (with confirm)", () => {
    render(<DownloadList downloads={[makeDownload("paused")]} onSelect={vi.fn()} />);
    fireEvent.click(screen.getByText("Cancel"));
    expect(cancelDownload).toHaveBeenCalledWith(1);
  });

  it("offers Retry for a failed download", () => {
    render(<DownloadList downloads={[makeDownload("failed")]} onSelect={vi.fn()} />);
    expect(screen.getByText("Retry")).toBeTruthy();
  });

  it("calls deleteDownload when Delete is clicked (with confirm)", () => {
    render(<DownloadList downloads={[makeDownload("failed")]} onSelect={vi.fn()} />);
    fireEvent.click(screen.getByText("Delete"));
    expect(deleteDownload).toHaveBeenCalledWith(1);
  });

  it("shows an empty state when there are no downloads", () => {
    render(<DownloadList downloads={[]} onSelect={vi.fn()} />);
    expect(screen.getByText("No downloads yet.")).toBeTruthy();
  });
});
