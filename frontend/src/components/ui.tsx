import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { AlertTriangle, FileText, Inbox, X } from "lucide-react";
import { ApiError, request } from "../api";
import { typeColor } from "../format";

// ------------------------------------------------------------------ data hook
export interface Loaded<T> {
  data: T | null;
  error: string | null;
  loading: boolean;
  reload: () => void;
  setData: (d: T) => void;
  /** The `body` that `data` answers. While a new question loads it is still the one before. */
  answers?: string;
}

/** With `body`, a JSON text, the question is sent as a POST. */
export function useApi<T>(path: string | null, deps: unknown[] = [], body?: string): Loaded<T> {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState<boolean>(!!path);
  const [tick, setTick] = useState(0);
  const [answers, setAnswers] = useState<string>();
  useEffect(() => {
    if (!path) {
      setLoading(false);
      return;
    }
    const ctl = new AbortController();
    setLoading(true);
    setError(null);
    request<T>(body === undefined ? "GET" : "POST", path, body === undefined ? undefined : JSON.parse(body), { signal: ctl.signal })
      .then((d) => {
        if (ctl.signal.aborted) return;  // it arrived just before the next question was asked
        setData(d);
        setAnswers(body);
        setLoading(false);
      })
      .catch((e: Error) => {
        if (e.name === "AbortError" || ctl.signal.aborted) return;
        setError(e instanceof ApiError ? e.message : String(e.message || e));
        setLoading(false);
      });
    return () => ctl.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path, body, tick, ...deps]);
  const reload = useCallback(() => setTick((t) => t + 1), []);
  return { data, error, loading, reload, setData, answers };
}

// ------------------------------------------------------------------ states
export function Loading({ rows = 4, label = "Loading" }: { rows?: number; label?: string }) {
  return (
    <div className="stack tight" role="status" aria-live="polite" style={{ padding: 16 }}>
      <span className="sr-only">{label}</span>
      {Array.from({ length: rows }).map((_, i) => (
        <div key={i} className="skeleton" style={{ width: `${92 - i * 11}%` }} />
      ))}
    </div>
  );
}

export function ErrorBox({ error, onRetry }: { error: string; onRetry?: () => void }) {
  return (
    <div className="error-box row between" role="alert">
      <span className="row">
        <AlertTriangle size={15} aria-hidden /> {error}
      </span>
      {onRetry && (
        <button className="btn sm" onClick={onRetry}>
          Try again
        </button>
      )}
    </div>
  );
}

export function Empty({ title, children, icon }: { title: string; children?: ReactNode; icon?: ReactNode }) {
  return (
    <div className="empty">
      <div style={{ color: "var(--text-3)", marginBottom: 8 }} aria-hidden>
        {icon ?? <Inbox size={22} />}
      </div>
      <h3>{title}</h3>
      {children}
    </div>
  );
}

export function Async<T>({ state, children, rows }: { state: Loaded<T>; children: (d: T) => ReactNode; rows?: number }) {
  if (state.error) return <div style={{ padding: 12 }}><ErrorBox error={state.error} onRetry={state.reload} /></div>;
  if (state.data === null) return <Loading rows={rows} />;
  return <>{children(state.data)}</>;
}

// ------------------------------------------------------------------ badges
const STATE_TONE: Record<string, string> = {
  COMPLETED: "ok", approved: "ok", auto_approved: "ok", active: "ok", supported: "ok",
  FAILED: "bad", REJECTED: "bad", rejected: "bad", CANCELLED: "", DELETED: "",
  NEEDS_REVIEW: "warn", PARTIALLY_COMPLETED: "warn", HELD: "warn", proposed: "warn", open: "warn", optional: "",
  DUPLICATE: "", SUPERSEDED: "",
};
const ACTIVE = new Set(["CREATED", "UPLOADING", "UPLOADED", "STORED", "QUEUED", "EXTRACTING", "PROFILING", "SCHEMA_DISCOVERY", "MAPPING", "ENTITY_RESOLUTION", "GRAPH_UPDATING", "VALIDATING"]);

export function StatusPill({ state }: { state: string }) {
  const tone = STATE_TONE[state] ?? (ACTIVE.has(state) ? "info" : "");
  const live = ACTIVE.has(state) && state !== "CREATED";
  return (
    <span className={`badge ${tone}`}>
      <span className={`dot ${live ? "live" : ""}`} aria-hidden />
      {state.replace(/_/g, " ").toLowerCase().replace(/^\w/, (c) => c.toUpperCase())}
    </span>
  );
}

export function Badge({ tone = "", children }: { tone?: string; children: ReactNode }) {
  return <span className={`badge ${tone}`}>{children}</span>;
}

export function TypeChip({ name }: { name: string | null | undefined }) {
  return (
    <span className="type-chip">
      <i style={{ background: typeColor(name) }} aria-hidden />
      {name ?? "Unknown"}
    </span>
  );
}

export function SourceChip({ filename, location }: { filename: string; location?: unknown }) {
  const loc = describeLocation(location);
  return (
    <span className="src" title={loc ? `${filename}, ${loc}` : filename}>
      <FileText aria-hidden />
      <span className="truncate">{filename}{loc ? `, ${loc}` : ""}</span>
    </span>
  );
}

export function describeLocation(location: unknown): string {
  if (!location || typeof location !== "object") return "";
  const l = location as Record<string, unknown>;
  const parts: string[] = [];
  if (l.sheet) parts.push(`sheet ${l.sheet}`);
  if (l.page != null) parts.push(`page ${l.page}`);
  if (l.row != null) parts.push(`row ${l.row}`);
  if (l.line != null) parts.push(`line ${l.line}`);
  if (l.column != null) parts.push(`column ${l.column}`);
  if (l.path) parts.push(String(l.path));
  if (l.paragraph != null) parts.push(`para ${l.paragraph}`);
  if (l.block != null && !parts.length) parts.push(`block ${l.block}`);
  if (l.review_task) parts.push("review decision");
  if (l.actor && !l.review_task) parts.push(`edited by ${l.actor}`);
  return parts.join(", ");
}

// ------------------------------------------------------------------ tabs
export function Tabs<K extends string>({ tabs, value, onChange, label }: {
  tabs: { id: K; label: ReactNode }[]; value: K; onChange: (k: K) => void; label: string;
}) {
  return (
    <div className="tabs" role="tablist" aria-label={label}>
      {tabs.map((t) => (
        <button key={t.id} role="tab" aria-selected={value === t.id} onClick={() => onChange(t.id)}>
          {t.label}
        </button>
      ))}
    </div>
  );
}

// ------------------------------------------------------------------ modal
const dialogs: object[] = [];  // the open ones, the top one last

export function Modal({ title, onClose, children, footer, wide }: { title: string; onClose: () => void; children: ReactNode; footer?: ReactNode; wide?: boolean }) {
  const ref = useRef<HTMLDivElement>(null);
  // Callers pass a new function on every render. Depending on it would move the focus on every keystroke.
  const close = useRef(onClose);
  close.current = onClose;
  useEffect(() => {
    const prev = document.activeElement as HTMLElement | null;
    const first = ref.current?.querySelector<HTMLElement>("input, select, textarea, button:not([data-close])") ?? ref.current;
    first?.focus();
    const me = {};
    dialogs.push(me);
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && dialogs[dialogs.length - 1] === me && close.current();
    window.addEventListener("keydown", onKey);
    return () => {
      dialogs.splice(dialogs.indexOf(me), 1);
      window.removeEventListener("keydown", onKey);
      prev?.focus();
    };
  }, []);
  return (
    <div className="modal-scrim" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className={wide ? "modal wide" : "modal"} role="dialog" aria-modal="true" aria-label={title} ref={ref} tabIndex={-1} style={{ outline: "none" }}>
        <div className="panel-head">
          <h2>{title}</h2>
          <button className="btn ghost icon sm" data-close onClick={onClose} aria-label="Close">
            <X size={15} />
          </button>
        </div>
        <div className="panel-body stack">{children}</div>
        {footer && <div className="panel-body row" style={{ justifyContent: "flex-end", borderTop: "1px solid var(--line)" }}>{footer}</div>}
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ toasts
interface Toast { id: number; text: string; bad?: boolean }
const ToastCtx = createContext<(text: string, bad?: boolean) => void>(() => {});
export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<Toast[]>([]);
  const push = useCallback((text: string, bad?: boolean) => {
    const id = Date.now() + Math.random();
    setItems((xs) => [...xs, { id, text, bad }]);
    setTimeout(() => setItems((xs) => xs.filter((x) => x.id !== id)), bad ? 7000 : 3800);
  }, []);
  return (
    <ToastCtx.Provider value={push}>
      {children}
      <div className="toast-host" aria-live="polite" role="status">
        {items.map((t) => (
          <div key={t.id} className={`toast ${t.bad ? "bad" : ""}`}>{t.text}</div>
        ))}
      </div>
    </ToastCtx.Provider>
  );
}
export const useToast = () => useContext(ToastCtx);

/** Run an action, toast its outcome, and report whether it succeeded. */
export function useAction() {
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const run = useCallback(
    async <T,>(fn: () => Promise<T>, ok?: string): Promise<T | undefined> => {
      setBusy(true);
      try {
        const r = await fn();
        // In some workspaces an editor's change to a definition waits for an owner.
        if ((r as { proposed?: boolean } | undefined)?.proposed) toast("Sent to an owner to approve. You find it in the review queue.");
        else if ((r as { drafted?: boolean } | undefined)?.drafted) toast("Added to your draft");
        else if (ok) toast(ok);
        return r;
      } catch (e) {
        toast((e as Error).message || "Action failed", true);
        return undefined;
      } finally {
        setBusy(false);
      }
    },
    [toast],
  );
  return { run, busy };
}

// ------------------------------------------------------------------ pipeline rail (signature element)
export const STAGES = ["UPLOADED", "STORED", "QUEUED", "EXTRACTING", "PROFILING", "SCHEMA_DISCOVERY", "MAPPING", "ENTITY_RESOLUTION", "GRAPH_UPDATING", "VALIDATING", "COMPLETED"];
const SHORT: Record<string, string> = {
  UPLOADED: "Upload", STORED: "Stored", QUEUED: "Queued", EXTRACTING: "Extract", PROFILING: "Profile",
  SCHEMA_DISCOVERY: "Schema", MAPPING: "Map", ENTITY_RESOLUTION: "Resolve", GRAPH_UPDATING: "Graph",
  VALIDATING: "Validate", COMPLETED: "Done",
};

/** `reached` is the furthest pipeline stage seen for the file, `state` its current state. */
export function PipelineRail({ state, reached, labels = true }: { state: string; reached: string | null; labels?: boolean }) {
  const terminalBad = state === "FAILED" || state === "CANCELLED" || state === "HELD";
  const review = state === "NEEDS_REVIEW" || state === "PARTIALLY_COMPLETED";
  const doneAll = state === "COMPLETED" || review;
  let idx = reached ? STAGES.indexOf(reached) : -1;
  if (state === "CREATED" || state === "UPLOADING") idx = -1;
  if (doneAll) idx = STAGES.length - 1;
  return (
    <div aria-label={`Pipeline: ${state.replace(/_/g, " ").toLowerCase()}`} role="img">
      <div className="rail-track">
        {STAGES.map((s, i) => {
          let cls = "";
          if (i < idx) cls = "done";
          else if (i === idx) {
            if (terminalBad) cls = "fail";
            else if (review && i === STAGES.length - 1) cls = "review";
            else if (doneAll || s === "COMPLETED") cls = "done";
            else cls = "now";
          }
          return <div key={s} className={`rail-seg ${cls}`} title={SHORT[s]} />;
        })}
      </div>
      {labels && (
        <div className="rail-labels" aria-hidden>
          {STAGES.map((s, i) => (
            <span key={s} className={i <= idx ? "on" : ""}>{SHORT[s]}</span>
          ))}
        </div>
      )}
    </div>
  );
}

export function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="field">
      <span>{label}</span>
      {children}
    </label>
  );
}
