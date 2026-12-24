// Typed models mirroring the backend JSON shapes (audited from
// src/forgedl/web/routes.py, src/forgedl/service/download_handler.py).

export type DownloadStatus =
  | "pending"
  | "downloading"
  | "completed"
  | "verifying"
  | "verified"
  | "paused"
  | "cancelled"
  | "failed";

export interface ChunkInfo {
  id: number;
  start_byte: number;
  end_byte: number;
  downloaded_bytes: number;
  status: string;
  retries: number;
  error: string | null;
  progress: number;
}

export interface Download {
  id: number;
  url: string;
  output_path: string;
  status: DownloadStatus;
  downloaded_bytes: number;
  total_bytes: number | null;
  error: string | null;
  progress: number;
  created_at: number;
  updated_at: number;
  chunks: ChunkInfo[];
  actual_size: number | null;
  verified_size: number | null;
  sha256: string | null;
  expected_sha256: string | null;
  verified_at: number | null;
  verification_error: string | null;
}

export interface DownloadListResponse {
  downloads: Download[];
}

export interface DownloadDetailResponse {
  download: Download;
}

export interface Config {
  chunk_size: number;
  min_file_size: number;
  min_chunk_size: number;
  max_concurrent_files: number;
  max_concurrent_chunks_per_file: number;
  max_http_requests: number;
  timeout: number;
  retry_attempts: number;
  retry_backoff_base: number;
  retry_backoff_max: number;
  max_redirects: number;
  bandwidth_limit: number | null;
  default_download_directory: string | null;
}

export interface SettingsResponse {
  config: Config;
}

export interface SystemStatus {
  running: boolean;
  pid: number;
  lock_fd: boolean;
  active_downloads: number;
}

// Snapshot shape from DownloadService.get_snapshot(_async).
export interface Snapshot {
  downloads: Download[];
  active: Record<string, unknown>;
  timestamp: number;
  dirty_downloads: Record<string, Record<string, unknown>>;
}

export type WsMessage =
  | { event: "INITIAL_SYNC"; data: Snapshot }
  | {
      event: "DOWNLOAD_PROGRESS";
      data: {
        download_id: number;
        filename: string;
        downloaded_bytes: number;
        total_bytes: number | null;
        status: string;
        percentage: number;
        speed_bytes_per_sec: number;
      };
    }
  | {
      event: "CHUNK_PROGRESS";
      data: {
        download_id: number;
        chunk_id: number;
        start_byte: number;
        end_byte: number;
        downloaded_bytes: number;
        status: string;
        retries: number;
        error: string | null;
        percentage: number;
      };
    }
  | { event: "DOWNLOAD_COMPLETE"; data: Record<string, unknown> }
  | { event: "DOWNLOAD_ERROR"; data: Record<string, unknown> }
  | { event: "DOWNLOAD_PAUSED"; data: Record<string, unknown> }
  | { event: "DOWNLOAD_RESUMED"; data: Record<string, unknown> };

export interface VerifyResult {
  verified: boolean;
  download_id?: number;
  status?: string;
  sha256?: string | null;
  actual_size?: number | null;
  verified_at?: number | null;
  verification_error?: string | null;
  existing_download_error?: string | null;
  verification_note?: string | null;
}

export interface ApiErrorEnvelope {
  error: {
    code: string;
    message: string;
  };
}
