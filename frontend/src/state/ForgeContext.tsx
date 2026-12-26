// Central Forge state: REST data (downloads, settings, system status) plus
// the live WebSocket stream (initial sync + progress/lifecycle events).
// The backend remains the source of truth; this provider only merges
// messages into state.

import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import type {
  Config,
  Download,
  DownloadDetailResponse,
  SystemStatus,
  Snapshot,
  VerifyResult,
  WsMessage,
} from "../api/types";
import { api } from "../api/client";
import { webSocketManager } from "../api/ws";

export interface ActivityItem {
  event: string;
  data: Record<string, unknown>;
  at: number;
}

export interface ForgeContextValue {
  downloads: Download[];
  settings: Config | null;
  systemStatus: SystemStatus | null;
  wsConnected: boolean;
  activity: ActivityItem[];
  loading: boolean;
  loadError: string | null;
  speeds: Record<number, number>;
  refresh: () => Promise<void>;
  getDownload: (id: number) => Promise<Download | null>;
  addDownload: (url: string, outputPath?: string) => Promise<{ download_id: number; status: string }>;
  pauseDownload: (id: number) => Promise<void>;
  resumeDownload: (id: number) => Promise<void>;
  retryDownload: (id: number) => Promise<void>;
  cancelDownload: (id: number) => Promise<void>;
  deleteDownload: (id: number) => Promise<void>;
  verifyDownload: (id: number) => Promise<void>;
  updateSettings: (config: Config) => Promise<void>;
}

const ForgeContext = createContext<ForgeContextValue | null>(null);

const MAX_ACTIVITY = 20;

function pushActivity(
  setActivity: React.Dispatch<React.SetStateAction<ActivityItem[]>>,
  msg: WsMessage
): void {
  setActivity((prev) => {
    const item: ActivityItem = { event: msg.event, data: msg.data as Record<string, unknown>, at: Date.now() };
    return [item, ...prev].slice(0, MAX_ACTIVITY);
  });
}

function applyWsMessage(
  msg: WsMessage,
  setDownloads: React.Dispatch<React.SetStateAction<Download[]>>,
  setSpeeds: React.Dispatch<React.SetStateAction<Record<number, number>>>
): void {
  switch (msg.event) {
    case "INITIAL_SYNC": {
      // Snapshot: authoritative refresh of the download list.
      setDownloads(msg.data.downloads);
      break;
    }
    case "DOWNLOAD_PROGRESS": {
      const d = msg.data;
      setDownloads((prev) =>
        prev.map((x) =>
          x.id === d.download_id
            ? {
                ...x,
                status: d.status as Download["status"],
                downloaded_bytes: d.downloaded_bytes,
                total_bytes: d.total_bytes,
                progress: d.percentage,
              }
            : x
        )
      );
      setSpeeds((prev) => ({ ...prev, [d.download_id]: d.speed_bytes_per_sec }));
      break;
    }
    case "CHUNK_PROGRESS": {
      const d = msg.data;
      setDownloads((prev) =>
        prev.map((x) =>
          x.id === d.download_id
            ? {
                ...x,
                chunks: x.chunks.map((c) =>
                  c.id === d.chunk_id
                    ? { ...c, downloaded_bytes: d.downloaded_bytes, status: d.status, progress: d.percentage }
                    : c
                ),
              }
            : x
        )
      );
      break;
    }
    case "DOWNLOAD_COMPLETE":
    case "DOWNLOAD_ERROR":
    case "DOWNLOAD_PAUSED":
    case "DOWNLOAD_RESUMED": {
      const id = (msg.data as Record<string, unknown>).download_id as number;
      const nextStatus =
        msg.event === "DOWNLOAD_COMPLETE"
          ? "completed"
          : msg.event === "DOWNLOAD_PAUSED"
            ? "paused"
            : msg.event === "DOWNLOAD_RESUMED"
              ? "downloading"
              : "failed";
      setDownloads((prev) => prev.map((x) => (x.id === id ? { ...x, status: nextStatus } : x)));
      break;
    }
  }
}

export function ForgeProvider({ children }: { children: React.ReactNode }) {
  const [downloads, setDownloads] = useState<Download[]>([]);
  const [settings, setSettings] = useState<Config | null>(null);
  const [systemStatus, setSystemStatus] = useState<SystemStatus | null>(null);
  const [wsConnected, setWsConnected] = useState(false);
  const [activity, setActivity] = useState<ActivityItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [speeds, setSpeeds] = useState<Record<number, number>>({});

  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  // Refresh all REST data.
  const refresh = useCallback(async () => {
    try {
      const [listRes, settingsRes, statusRes] = await Promise.all([
        api.listDownloads(),
        api.getSettings(),
        api.getSystemStatus(),
      ]);
      if (!mounted.current) return;
      setDownloads(listRes.downloads);
      setSettings(settingsRes.config);
      setSystemStatus(statusRes);
      setLoadError(null);
    } catch (e) {
      if (mounted.current) {
        setLoadError(e instanceof Error ? e.message : "Failed to load data");
      }
    } finally {
      if (mounted.current) {
        setLoading(false);
      }
    }
  }, []);

  // Initial load + WebSocket connection/message handling.
  useEffect(() => {
    void refresh();
  }, [refresh]);

  useEffect(() => {
    const unsubStatus = webSocketManager.onStatusChange((connected) => {
      setWsConnected(connected);
    });

    const unsubMessage = webSocketManager.onMessage((msg) => {
      applyWsMessage(msg, setDownloads, setSpeeds);
      pushActivity(setActivity, msg);
    });

    // Connect the single WebSocket; the backend immediately sends an
    // INITIAL_SYNC snapshot after the connection is established.
    webSocketManager.connect();

    return () => {
      unsubStatus();
      unsubMessage();
      webSocketManager.dispose();
    };
  }, []);

  const getDownload = useCallback(async (id: number): Promise<Download | null> => {
    try {
      const res: DownloadDetailResponse = await api.getDownload(id);
      return res.download;
    } catch {
      return null;
    }
  }, []);

  const addDownload = useCallback(
    async (url: string, outputPath?: string): Promise<{ download_id: number; status: string }> => {
      const res = await api.addDownload(url, outputPath);
      await refresh();
      return res;
    },
    [refresh]
  );

  const pauseDownload = useCallback(
    async (id: number) => {
      await api.pauseDownload(id);
      await refresh();
    },
    [refresh]
  );

  const resumeDownload = useCallback(
    async (id: number) => {
      await api.resumeDownload(id);
      await refresh();
    },
    [refresh]
  );

  const retryDownload = useCallback(
    async (id: number) => {
      await api.retryDownload(id);
      await refresh();
    },
    [refresh]
  );

  const cancelDownload = useCallback(
    async (id: number) => {
      await api.cancelDownload(id);
      await refresh();
    },
    [refresh]
  );

  const deleteDownload = useCallback(
    async (id: number) => {
      await api.deleteDownload(id);
      await refresh();
    },
    [refresh]
  );

  const verifyDownload = useCallback(
    async (id: number) => {
      await api.verifyDownload(id);
      await refresh();
    },
    [refresh]
  );

  const updateSettings = useCallback(
    async (config: Config) => {
      await api.updateSettings(config);
      await refresh();
    },
    [refresh]
  );

  const value = useMemo<ForgeContextValue>(
    () => ({
      downloads,
      settings,
      systemStatus,
      wsConnected,
      activity,
      loading,
      loadError,
      speeds,
      refresh,
      getDownload,
      addDownload,
      pauseDownload,
      resumeDownload,
      retryDownload,
      cancelDownload,
      deleteDownload,
      verifyDownload,
      updateSettings,
    }),
    [
      downloads,
      settings,
      systemStatus,
      wsConnected,
      activity,
      loading,
      loadError,
      speeds,
      refresh,
      getDownload,
      addDownload,
      pauseDownload,
      resumeDownload,
      retryDownload,
      cancelDownload,
      deleteDownload,
      verifyDownload,
      updateSettings,
    ]
  );

  return <ForgeContext.Provider value={value}>{children}</ForgeContext.Provider>;
}

export function useForge(): ForgeContextValue {
  const ctx = useContext(ForgeContext);
  if (!ctx) {
    throw new Error("useForge must be used within ForgeProvider");
  }
  return ctx;
}
