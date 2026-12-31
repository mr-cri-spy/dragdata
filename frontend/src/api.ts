// Thin client for the DataGram API (/api/dg). Session lives in an HttpOnly cookie,
// so no credential ever touches JavaScript. Every state-changing request carries
// the X-DataGram-Client header that the server's CSRF check requires.

export const API = "/api/dg";

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

type Listener = () => void;
const unauthorizedListeners = new Set<Listener>();
export function onUnauthorized(fn: Listener): () => void {
  unauthorizedListeners.add(fn);
  return () => unauthorizedListeners.delete(fn);
}

function detailMessage(body: unknown, status: number): string {
  if (body && typeof body === "object" && "detail" in body) {
    const d = (body as { detail: unknown }).detail;
    if (typeof d === "string") return d;
    if (Array.isArray(d)) {
      return d
        .map((e) => (e && typeof e === "object" && "msg" in e ? String((e as { msg: unknown }).msg) : String(e)))
        .join("; ");
    }
  }
  if (status === 429) return "Too many requests. Wait a moment and try again.";
  if (status >= 500) return "The server hit an error. Try again; if it repeats, check the server logs.";
  return `Request failed (${status})`;
}

// The draft that this person works in, per workspace. Pages about definitions then show, and change, the draft.
const draftKey = (ws: string) => `datagram.draft.${ws}`;
export const draftOf = (ws: string): string | null => localStorage.getItem(draftKey(ws));
export function setDraft(ws: string, id: string | null) {
  if (id) localStorage.setItem(draftKey(ws), id);
  else localStorage.removeItem(draftKey(ws));
}
export const DRAFTED = "datagram:drafted";
const DRAFTABLE = /^\/workspaces\/([^/]+)\/(ontology|measures|explore|explorations|sql|action-types|automations|dashboards|functions|combined)\b/;
const draftFor = (path: string) => {
  const m = DRAFTABLE.exec(path);
  return m && draftOf(m[1]);
};

export async function request<T = unknown>(
  method: string,
  path: string,
  body?: unknown,
  opts: { signal?: AbortSignal; quiet401?: boolean } = {},
): Promise<T> {
  const headers: Record<string, string> = { Accept: "application/json" };
  if (method !== "GET") headers["X-DataGram-Client"] = "web";
  if (body !== undefined) headers["Content-Type"] = "application/json";
  const draft = draftFor(path);
  if (draft) headers["X-DataGram-Draft"] = draft;
  let res: Response;
  try {
    res = await fetch(API + path, {
      method,
      headers,
      credentials: "same-origin",
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: opts.signal,
    });
  } catch (e) {
    if ((e as Error).name === "AbortError") throw e;
    throw new ApiError(0, "Cannot reach the server. Check your connection.");
  }
  const text = await res.text();
  let data: unknown = null;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = text;
    }
  }
  if (!res.ok) {
    if (res.status === 401 && !opts.quiet401) unauthorizedListeners.forEach((fn) => fn());
    throw new ApiError(res.status, detailMessage(data, res.status));
  }
  if ((data as { drafted?: boolean } | null)?.drafted) window.dispatchEvent(new Event(DRAFTED));
  return data as T;
}

export async function postFile<T>(path: string, file: File, headers: Record<string, string> = {}): Promise<T> {
  let res: Response;
  try {
    res = await fetch(API + path, {
      method: "POST",
      headers: { Accept: "application/json", "X-DataGram-Client": "web", ...headers },
      credentials: "same-origin",
      body: file,
    });
  } catch {
    throw new ApiError(0, "Cannot reach the server. Check your connection.");
  }
  const text = await res.text();
  let data: unknown = null;
  if (text) {
    try { data = JSON.parse(text); } catch { data = text; }
  }
  if (!res.ok) {
    if (res.status === 401) unauthorizedListeners.forEach((fn) => fn());
    throw new ApiError(res.status, detailMessage(data, res.status));
  }
  return data as T;
}
export const get = <T,>(p: string, signal?: AbortSignal) => request<T>("GET", p, undefined, { signal });
export const post = <T,>(p: string, body?: unknown) => request<T>("POST", p, body ?? {});
export const patch = <T,>(p: string, body: unknown) => request<T>("PATCH", p, body);
export const put = <T,>(p: string, body: unknown) => request<T>("PUT", p, body);
export const del = <T,>(p: string) => request<T>("DELETE", p);

export function qs(params: Record<string, string | number | boolean | undefined | null>): string {
  const u = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null && v !== "") u.set(k, String(v));
  }
  const s = u.toString();
  return s ? `?${s}` : "";
}

// ------------------------------------------------------------------ types
export interface User { id: string; email: string; name: string; is_admin: boolean; has_password?: boolean }
export interface Workspace {
  id: string; name: string; description?: string; role: "owner" | "editor" | "viewer";
  created_at: string; settings: { auto_apply_deterministic?: boolean; external_ai?: boolean; functions_ask_model?: boolean; review_definitions?: boolean };
  /** Shown only some objects. The counts are then empty. */
  limited: boolean;
  files: number | null; objects: number | null; links: number | null;
}
export interface JobEvent {
  id: number; workspace_id: string; job_id: string | null; file_id: string | null; state: string;
  message: string; detail: Record<string, unknown> | null; created_at: string;
}
export interface FileRow {
  id: string; batch_id: string | null; filename: string; format: string | null; content_type: string | null;
  size_bytes: number; sha256: string | null; status: string; error: string | null; duplicate_of: string | null;
  supersedes: string | null; dataset_name: string | null; created_at: string; updated_at?: string; folder_id?: string | null;
  summary?: Record<string, unknown> | null;
}
export interface NodeView {
  id: string; type_id: string; type: string; title: string; key: string | null; stub: boolean;
  conflicts: number; sources: number; status: string; properties?: Record<string, unknown>;
}
export interface EdgeView { id: string; source: string; target: string; type_id: string; label: string; name: string; evidence: number }
export interface Health {
  database: { ok: boolean; dialect: string; schema_version: number | null };
  storage: { backend: string; durable?: boolean; note?: string; bucket?: string; endpoint_host?: string };
  worker: { alive: boolean; processed?: number; current_job?: string | null; mode?: string };
  ai: { configured: boolean; provider: string | null; model: string | null; note: string | null; external_transmission?: string };
  extraction_version: string;
  limits: { max_file_bytes: number; workspace_quota_bytes: number; max_rows_per_file: number; max_files_per_request: number };
  formats: Record<string, { label: string; extensions: string[]; status: string }>;
}
