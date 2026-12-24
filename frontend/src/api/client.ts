// Centralized API client for the existing /api/v1/ backend.
// All requests are same-origin (the frontend is served by the Forge-DL
// web server). Typed request/response wrappers; backend error envelopes
// ({"error": {"code", "message"}}) are converted to ApiError.

import type {
  Config,
  DownloadDetailResponse,
  DownloadListResponse,
  SystemStatus,
  Snapshot,
  SettingsResponse,
  VerifyResult,
} from "./types";

const BASE_URL: string = typeof window !== "undefined" ? window.location.origin : "";

export class ApiError extends Error {
  readonly code: string;
  readonly status?: number;

  constructor(message: string, code: string, status?: number) {
    super(message);
    this.name = "ApiError";
    this.code = code;
    this.status = status;
  }
}

interface RequestOptions {
  params?: Record<string, string | number | undefined>;
  body?: unknown;
  timeout?: number;
}

async function request<T>(method: string, path: string, options: RequestOptions = {}): Promise<T> {
  const url = new URL(path, BASE_URL);
  if (options.params) {
    for (const [key, value] of Object.entries(options.params)) {
      if (value !== undefined && value !== null && value !== "") {
        url.searchParams.set(key, String(value));
      }
    }
  }

  const controller = new AbortController();
  const timeout = options.timeout ?? 15000;
  const timer = setTimeout(() => controller.abort(), timeout);

  let response: Response;
  try {
    response = await fetch(url, {
      method,
      headers: options.body !== undefined ? { "Content-Type": "application/json" } : undefined,
      body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
      signal: controller.signal,
    });
  } catch {
    throw new ApiError("Request failed (network error or timeout)", "NETWORK");
  } finally {
    clearTimeout(timer);
  }

  let json: unknown = null;
  try {
    json = await response.json();
  } catch {
    // Non-JSON body (should not happen for these endpoints).
  }

  if (!response.ok || (json !== null && typeof json === "object" && "error" in (json as object))) {
    const err = (json as { error?: { code?: string; message?: string } } | null)?.error;
    if (err) {
      throw new ApiError(err.message ?? "Request failed", err.code ?? "UNKNOWN", response.status);
    }
    throw new ApiError(`Request failed with status ${response.status}`, String(response.status), response.status);
  }

  return json as T;
}

export const api = {
  listDownloads(params?: { statuses?: string[] }): Promise<DownloadListResponse> {
    return request<DownloadListResponse>("GET", "/api/v1/downloads", {
      params: params && params.statuses && params.statuses.length > 0
        ? { statuses: params.statuses.join(",") }
        : undefined,
    });
  },

  getDownload(downloadId: number): Promise<DownloadDetailResponse> {
    return request<DownloadDetailResponse>("GET", `/api/v1/downloads/${downloadId}`);
  },

  getSystemStatus(): Promise<SystemStatus> {
    return request<SystemStatus>("GET", "/api/v1/system/status");
  },

  getSystemStatistics(): Promise<Snapshot> {
    return request<Snapshot>("GET", "/api/v1/system/statistics");
  },

  getSettings(): Promise<SettingsResponse> {
    return request<SettingsResponse>("GET", "/api/v1/settings");
  },

  updateSettings(config: Config): Promise<SettingsResponse> {
    return request<SettingsResponse>("PUT", "/api/v1/settings", { body: config });
  },

  addDownload(url: string, output_path?: string): Promise<{ download_id: number; status: string }> {
    const params: Record<string, string> = { url };
    if (output_path) {
      params.output_path = output_path;
    }
    return request<{ download_id: number; status: string }>("POST", "/api/v1/downloads", { params });
  },

  pauseDownload(downloadId: number): Promise<{ status: string }> {
    return request<{ status: string }>("POST", `/api/v1/downloads/${downloadId}/pause`);
  },

  resumeDownload(downloadId: number): Promise<{ status: string }> {
    return request<{ status: string }>("POST", `/api/v1/downloads/${downloadId}/resume`);
  },

  retryDownload(downloadId: number): Promise<{ status: string }> {
    return request<{ status: string }>("POST", `/api/v1/downloads/${downloadId}/retry`);
  },

  cancelDownload(downloadId: number): Promise<{ status: string }> {
    return request<{ status: string }>("POST", `/api/v1/downloads/${downloadId}/cancel`);
  },

  deleteDownload(downloadId: number): Promise<{ deleted: number }> {
    // delete_history returns the number of removed records.
    return request<{ deleted: number }>("DELETE", `/api/v1/downloads/${downloadId}`);
  },

  verifyDownload(downloadId: number, timeout: number = 60000): Promise<VerifyResult> {
    return request<VerifyResult>("GET", `/api/v1/downloads/${downloadId}/verification`, { timeout });
  },
};
