import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { API, get, post, type FileRow, type Health, type JobEvent, type User, type Workspace } from "./api";

// ====================================================================== session + workspaces
interface Session {
  user: User;
  workspaces: Workspace[];
  /** False until the first list of workspaces has come back. */
  ready: boolean;
  refreshWorkspaces: () => Promise<Workspace[]>;
  health: Health | null;
  logout: () => Promise<void>;
}
const SessionCtx = createContext<Session | null>(null);
export function useSession(): Session {
  const s = useContext(SessionCtx);
  if (!s) throw new Error("useSession outside provider");
  return s;
}

export function SessionProvider({ user, onLogout, children }: { user: User; onLogout: () => void; children: ReactNode }) {
  const [workspaces, setWorkspaces] = useState<Workspace[]>([]);
  const [ready, setReady] = useState(false);
  const [health, setHealth] = useState<Health | null>(null);
  const refreshWorkspaces = useCallback(async () => {
    const r = await get<{ items: Workspace[] }>("/workspaces");
    setWorkspaces(r.items);
    return r.items;
  }, []);
  useEffect(() => {
    refreshWorkspaces().catch(() => {}).finally(() => setReady(true));
    get<Health>("/system/health").then(setHealth).catch(() => {});
  }, [refreshWorkspaces]);
  const logout = useCallback(async () => {
    try {
      await post("/auth/logout");
    } finally {
      onLogout();
    }
  }, [onLogout]);
  return <SessionCtx.Provider value={{ user, workspaces, ready, refreshWorkspaces, health, logout }}>{children}</SessionCtx.Provider>;
}

export const LAST_WS_KEY = "datagram.workspace";

// ====================================================================== live job events
export type StreamMode = "connecting" | "live" | "polling" | "offline";
interface EventsState {
  ws: string;
  events: JobEvent[];
  byFile: Map<string, JobEvent[]>;
  version: number;
  mode: StreamMode;
}
const EventsCtx = createContext<EventsState | null>(null);
export function useEvents(): EventsState {
  const s = useContext(EventsCtx);
  if (!s) throw new Error("useEvents outside provider");
  return s;
}

const MAX_EVENTS = 4000;

export function EventsProvider({ ws, children }: { ws: string; children: ReactNode }) {
  const [events, setEvents] = useState<JobEvent[]>([]);
  const [version, setVersion] = useState(0);
  const [mode, setMode] = useState<StreamMode>("connecting");
  const lastId = useRef(0);

  const ingest = useCallback((rows: JobEvent[]) => {
    const fresh = rows.filter((r) => r.id > lastId.current);
    if (!fresh.length) return;
    lastId.current = fresh[fresh.length - 1].id;
    setEvents((xs) => {
      const next = xs.concat(fresh);
      return next.length > MAX_EVENTS ? next.slice(next.length - MAX_EVENTS) : next;
    });
    setVersion((v) => v + 1);
  }, []);

  useEffect(() => {
    let stopped = false;
    let es: EventSource | null = null;
    let pollTimer: number | undefined;
    lastId.current = 0;
    setEvents([]);
    setMode("connecting");

    const poll = async () => {
      if (stopped) return;
      try {
        const r = await get<{ items: JobEvent[] }>(`/workspaces/${ws}/events?after=${lastId.current}&limit=500`);
        ingest(r.items);
        setMode("polling");
      } catch {
        setMode("offline");
      }
      pollTimer = window.setTimeout(poll, 2500);
    };

    const startStream = () => {
      if (stopped) return;
      if (typeof EventSource === "undefined") {
        poll();
        return;
      }
      es = new EventSource(`${API}/workspaces/${ws}/events/stream?after=${lastId.current}`, { withCredentials: true });
      let failures = 0;
      es.addEventListener("ready", () => {
        failures = 0;
        setMode("live");
      });
      es.addEventListener("job", (e) => {
        try {
          ingest([JSON.parse((e as MessageEvent).data) as JobEvent]);
        } catch {
          /* ignore malformed frame */
        }
      });
      es.onerror = () => {
        failures += 1;
        // The browser retries on its own; after repeated failures fall back to polling.
        if (failures >= 3 || es?.readyState === EventSource.CLOSED) {
          es?.close();
          es = null;
          poll();
        }
      };
    };

    (async () => {
      // Backfill history so per-file timelines are complete, then stream from the last id.
      try {
        for (let page = 0; page < 8 && !stopped; page++) {
          const r = await get<{ items: JobEvent[] }>(`/workspaces/${ws}/events?after=${lastId.current}&limit=500`);
          ingest(r.items);
          if (r.items.length < 500) break;
        }
      } catch {
        /* stream/poll below will report status */
      }
      startStream();
    })();

    return () => {
      stopped = true;
      es?.close();
      if (pollTimer) clearTimeout(pollTimer);
    };
  }, [ws, ingest]);

  const byFile = useMemo(() => {
    const m = new Map<string, JobEvent[]>();
    for (const e of events) {
      if (!e.file_id) continue;
      const list = m.get(e.file_id);
      if (list) list.push(e);
      else m.set(e.file_id, [e]);
    }
    return m;
  }, [events]);

  return <EventsCtx.Provider value={{ ws, events, byFile, version, mode }}>{children}</EventsCtx.Provider>;
}

/** Re-run a loader when job events arrive (throttled), e.g. to refresh counts while files process. */
export function useOnEvents(fn: () => void, delay = 900) {
  const version = useContext(EventsCtx)?.version ?? 0;  // a limited member's page has no events, and only loads once
  const first = useRef(true);
  const fnRef = useRef(fn);
  fnRef.current = fn;
  useEffect(() => {
    if (first.current) {
      first.current = false;
      return;
    }
    const t = window.setTimeout(() => fnRef.current(), delay);
    return () => clearTimeout(t);
  }, [version, delay]);
}

// ====================================================================== uploads
export type LocalPhase = "hashing" | "requesting" | "uploading" | "finalizing" | "handed_off" | "rejected" | "duplicate" | "error" | "aborted";
export interface LocalUpload {
  key: string;
  ws: string;
  name: string;
  size: number;
  phase: LocalPhase;
  progress: number; // 0..1 for bytes sent
  fileId?: string;
  message?: string;
  duplicateOf?: string;
  file?: File;
  batchId?: string;
  folder?: string | null;
}

interface UploadState {
  items: LocalUpload[];
  add: (ws: string, files: File[], folder?: string | null) => Promise<void>;
  abort: (key: string) => void;
  retryLocal: (key: string) => void;
  dismiss: (key: string) => void;
}
const UploadCtx = createContext<UploadState | null>(null);
export function useUploads(): UploadState {
  const s = useContext(UploadCtx);
  if (!s) throw new Error("useUploads outside provider");
  return s;
}

async function sha256Hex(file: File): Promise<string> {
  if (!globalThis.crypto?.subtle) throw new Error("Checksums need a secure context (HTTPS or localhost)");
  const buf = await file.arrayBuffer();
  const digest = await crypto.subtle.digest("SHA-256", buf);
  return Array.from(new Uint8Array(digest)).map((b) => b.toString(16).padStart(2, "0")).join("");
}

interface InitItem {
  client_name?: string; file_id?: string; filename: string; status: "CREATED" | "REJECTED" | "DUPLICATE";
  error?: string; message?: string; duplicate_of?: string;
  upload?: { method: string; url: string; headers: Record<string, string>; expires_in: number };
}

export function UploadProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<LocalUpload[]>([]);
  const xhrs = useRef(new Map<string, XMLHttpRequest>());
  const { health } = useSession();
  const perRequest = health?.limits.max_files_per_request ?? 50;

  const update = useCallback((key: string, patchFn: Partial<LocalUpload>) => {
    setItems((xs) => xs.map((x) => (x.key === key ? { ...x, ...patchFn } : x)));
  }, []);

  const putBytes = useCallback(
    (key: string, file: File, up: NonNullable<InitItem["upload"]>) =>
      new Promise<void>((resolve, reject) => {
        const xhr = new XMLHttpRequest();
        xhrs.current.set(key, xhr);
        xhr.open(up.method || "PUT", up.url);
        const sameOrigin = new URL(up.url, location.href).origin === location.origin;
        xhr.withCredentials = false;
        for (const [h, v] of Object.entries(up.headers || {})) xhr.setRequestHeader(h, v);
        if (sameOrigin && !up.headers?.["Content-Type"]) xhr.setRequestHeader("Content-Type", "application/octet-stream");
        xhr.upload.onprogress = (e) => {
          if (e.lengthComputable) update(key, { progress: e.loaded / e.total });
        };
        xhr.onload = () => {
          xhrs.current.delete(key);
          if (xhr.status >= 200 && xhr.status < 300) resolve();
          else reject(new Error(`Storage rejected the upload (${xhr.status})`));
        };
        xhr.onerror = () => {
          xhrs.current.delete(key);
          reject(new Error("Network error while sending the file to storage"));
        };
        xhr.onabort = () => {
          xhrs.current.delete(key);
          reject(new DOMException("aborted", "AbortError"));
        };
        xhr.send(file);
      }),
    [update],
  );

  const sendOne = useCallback(
    async (key: string, ws: string, file: File, item: InitItem) => {
      if (item.status === "REJECTED") {
        update(key, { phase: "rejected", message: item.error || "Rejected" });
        return;
      }
      if (item.status === "DUPLICATE") {
        update(key, { phase: "duplicate", fileId: item.file_id, duplicateOf: item.duplicate_of, message: item.message });
        return;
      }
      if (!item.file_id || !item.upload) {
        update(key, { phase: "error", message: "The server did not return an upload address" });
        return;
      }
      update(key, { phase: "uploading", fileId: item.file_id, progress: 0 });
      try {
        await putBytes(key, file, item.upload);
        update(key, { phase: "finalizing", progress: 1 });
        await post(`/workspaces/${ws}/files/${item.file_id}/finalize`);
        update(key, { phase: "handed_off", file: undefined });
      } catch (e) {
        if ((e as Error).name === "AbortError") {
          update(key, { phase: "aborted", message: "Upload cancelled" });
          post(`/workspaces/${ws}/files/${item.file_id}/cancel`).catch(() => {});
        } else {
          update(key, { phase: "error", message: (e as Error).message });
        }
      }
    },
    [putBytes, update],
  );

  const add = useCallback(
    async (ws: string, files: File[], folder?: string | null) => {
      if (!files.length) return;
      const stamp = new Date().toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
      const batch = await post<{ id: string }>(`/workspaces/${ws}/batches`, { name: `Upload ${stamp}` });
      const entries: LocalUpload[] = files.map((f, i) => ({
        key: `${Date.now()}-${i}-${Math.random().toString(36).slice(2, 7)}`,
        ws, name: f.name, size: f.size, phase: "hashing", progress: 0, file: f, batchId: batch.id, folder: folder ?? null,
      }));
      setItems((xs) => [...entries, ...xs]);
      const hashed: { e: LocalUpload; sha: string }[] = [];
      for (const e of entries) {
        try {
          hashed.push({ e, sha: await sha256Hex(e.file!) });
          update(e.key, { phase: "requesting" });
        } catch (err) {
          update(e.key, { phase: "error", message: (err as Error).message });
        }
      }
      for (let i = 0; i < hashed.length; i += perRequest) {
        const chunk = hashed.slice(i, i + perRequest);
        let res: { items: InitItem[] };
        try {
          res = await post<{ items: InitItem[] }>(`/workspaces/${ws}/uploads`, {
            batch_id: batch.id, folder_id: folder ?? null,
            files: chunk.map(({ e, sha }) => ({
              filename: e.name, size: e.size, sha256: sha,
              content_type: e.file!.type || "application/octet-stream",
            })),
          });
        } catch (err) {
          chunk.forEach(({ e }) => update(e.key, { phase: "error", message: (err as Error).message }));
          continue;
        }
        // Send bytes for up to three files at a time.
        const queue = chunk.map(({ e }, j) => () => sendOne(e.key, ws, e.file!, res.items[j]));
        const workers = Array.from({ length: Math.min(3, queue.length) }, async () => {
          while (queue.length) await queue.shift()!();
        });
        await Promise.all(workers);
      }
    },
    [perRequest, sendOne, update],
  );

  const abort = useCallback((key: string) => xhrs.current.get(key)?.abort(), []);
  const dismiss = useCallback((key: string) => setItems((xs) => xs.filter((x) => x.key !== key)), []);
  const retryLocal = useCallback(
    (key: string) => {
      const it = items.find((x) => x.key === key);
      if (!it?.file) return;
      dismiss(key);
      add(it.ws, [it.file], it.folder).catch(() => {});
    },
    [items, add, dismiss],
  );

  return <UploadCtx.Provider value={{ items, add, abort, retryLocal, dismiss }}>{children}</UploadCtx.Provider>;
}

export function furthestStage(evts: JobEvent[] | undefined, current: string): string | null {
  const order = ["UPLOADED", "STORED", "QUEUED", "EXTRACTING", "PROFILING", "SCHEMA_DISCOVERY", "MAPPING", "ENTITY_RESOLUTION", "GRAPH_UPDATING", "VALIDATING", "COMPLETED"];
  let best = order.indexOf(current);
  // Only the latest run counts: start after the last QUEUED event.
  const list = evts ?? [];
  let start = 0;
  for (let i = list.length - 1; i >= 0; i--) if (list[i].state === "QUEUED") { start = i; break; }
  for (let i = start; i < list.length; i++) best = Math.max(best, order.indexOf(list[i].state));
  return best >= 0 ? order[best] : null;
}

export type { FileRow };
