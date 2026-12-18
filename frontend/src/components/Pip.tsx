import { useEffect, useRef, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { Send, X } from "lucide-react";
import { get, post } from "../api";
import { Badge } from "./ui";

interface Tip { text: string; action: { label: string; to: string } | null }
interface Status { mode: "guide" | "claude"; source: string; model: string | null; tips: Tip[] }
interface Msg { role: "user" | "assistant"; content: string }

// Route segment -> Pip's page id, and Pip's action ids -> routes.
const PAGE: Record<string, string> = { uploads: "upload", graph: "graph", search: "ask", reviews: "review", ontology: "ontology", datasets: "datasets", overview: "overview", admin: "settings", objects: "graph", lineage: "graph", quality: "datasets", activity: "files" };
const ROUTE: Record<string, string> = { upload: "uploads", files: "uploads", review: "reviews", graph: "graph", ask: "search", ontology: "ontology" };
const GREETED = "datagram.pip.greeted";
const SEEN = "datagram.pip.seen";

/** Pip, drawn by hand: a round slate bird with a teal wing and an amber beak. */
export function PipBird({ size = 52, hop = false }: { size?: number; hop?: boolean }) {
  return (
    <svg className={`pip-bird ${hop ? "hop" : ""}`} width={size} height={size} viewBox="0 0 64 64" aria-hidden>
      <ellipse className="pip-shadow" cx="32" cy="59" rx="14" ry="2.5" />
      <g className="pip-body">
        <path d="M14 44 C10 30 18 14 34 14 C48 14 55 25 53 37 C51 49 41 55 30 54 C22 53 16 50 14 44 Z" fill="#2b3d59" />
        <path d="M20 44 C22 50 30 52 37 50 C30 49 24 46 20 44 Z" fill="#e9eef5" opacity="0.9" />
        <path className="pip-wing" d="M24 34 C28 28 38 29 41 36 C38 42 30 44 24 40 Z" fill="#3fc1b4" />
        <path d="M53 30 L61 33 L53 36 Z" fill="#f0a93b" />
        <g className="pip-eye">
          <circle cx="44" cy="27" r="4.2" fill="#fff" />
          <circle cx="45" cy="27" r="2.2" fill="#0f141b" />
          <circle cx="45.8" cy="26.1" r="0.7" fill="#fff" />
        </g>
        <path d="M30 14 C30 9 34 7 37 9 C35 10 34 12 34 14" fill="#2b3d59" />
        <path d="M27 54 L26 58 M33 54 L34 58" stroke="#f0a93b" strokeWidth="2" strokeLinecap="round" />
      </g>
    </svg>
  );
}

export function Pip({ ws, refresh = 0 }: { ws?: string; refresh?: number }) {
  const loc = useLocation();
  const nav = useNavigate();
  const seg = loc.pathname.split("/")[3] ?? (loc.pathname.includes("workspaces") ? "workspaces" : "");
  const page = PAGE[seg] ?? seg;
  const [status, setStatus] = useState<Status | null>(null);
  const [open, setOpen] = useState(false);
  const [bubble, setBubble] = useState(true);
  const [hop, setHop] = useState(false);
  const [greeting] = useState(() => !localStorage.getItem(GREETED));
  const [msgs, setMsgs] = useState<Msg[]>([]);
  const [input, setInput] = useState("");
  const [share, setShare] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const lastTip = useRef<string>("");
  const list = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const p = new URLSearchParams();
    if (ws) p.set("workspace_id", ws);
    if (page) p.set("page", page);
    get<Status>(`/assistant/status?${p}`).then((s) => {
      setStatus(s);
      const top = s.tips[0]?.text ?? "";
      if (top && top !== lastTip.current) {
        lastTip.current = top;
        const seen = sessionStorage.getItem(SEEN) === top;
        const phone = matchMedia("(max-width: 600px)").matches;
        // Show each new tip once; on phones only the first-visit greeting opens by itself.
        setBubble(greeting || (!seen && !phone));
        sessionStorage.setItem(SEEN, top);
        setHop(true);
        setTimeout(() => setHop(false), 900);
      }
    }).catch(() => {});
  }, [ws, page, refresh, greeting]);

  // A tip bubble steps aside after a while; the bird stays.
  useEffect(() => {
    if (!bubble || greeting) return;
    const t = setTimeout(() => setBubble(false), 14000);
    return () => clearTimeout(t);
  }, [bubble, greeting]);

  useEffect(() => {
    if (greeting) localStorage.setItem(GREETED, "1");
  }, [greeting]);
  useEffect(() => {
    list.current?.scrollTo({ top: list.current.scrollHeight });
  }, [msgs, open]);

  const go = (to: string) => {
    if (ws && ROUTE[to]) nav(`/w/${ws}/${ROUTE[to]}`);
    else if (!ws) nav("/workspaces");
  };

  const send = async (e: React.FormEvent) => {
    e.preventDefault();
    const text = input.trim();
    if (!text) return;
    const next: Msg[] = [...msgs, { role: "user", content: text }];
    setMsgs(next);
    setInput("");
    setBusy(true);
    setErr(null);
    try {
      const r = await post<{ mode: string; reply: string; tips: Tip[]; shared: string[]; notice?: string }>("/assistant/chat", {
        workspace_id: ws ?? null, page, messages: next.slice(-20), share_summary: status?.mode === "claude" && share,
      });
      setMsgs([...next, { role: "assistant", content: r.reply }]);
      setErr(r.notice ?? null);
      if (r.tips?.length && status) setStatus({ ...status, tips: r.tips });
    } catch (e2) {
      setErr((e2 as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const tip = status?.tips[0];
  return (
    <div className="pip" data-testid="pip">
      {open ? (
        <section className="pip-panel" role="dialog" aria-label="Pip, your guide">
          <div className="pip-head">
            <PipBird size={34} />
            <div className="grow">
              <strong>Pip</strong>
              <div className="xs muted">{status?.mode === "claude" ? `Answers with ${status.model ?? "Claude"}` : "Scripted guidance for this page"}</div>
            </div>
            {status && <Badge tone={status.mode === "claude" ? "info" : ""}>{status.mode === "claude" ? "Claude" : "Guide mode"}</Badge>}
            <button className="btn ghost icon sm" onClick={() => setOpen(false)} aria-label="Close Pip"><X size={15} /></button>
          </div>
          <div className="pip-msgs" ref={list} aria-live="polite">
            {msgs.length === 0 && (
              <div className="pip-msg assistant">
                Hi, I'm Pip. I can explain what you're looking at and suggest the next step.
                {status?.tips.map((t, i) => (
                  <div key={i} className="pip-tip">
                    {t.text}
                    {t.action && <button className="btn sm" onClick={() => go(t.action!.to)}>{t.action.label}</button>}
                  </div>
                ))}
              </div>
            )}
            {msgs.map((m, i) => <div key={i} className={`pip-msg ${m.role}`}>{m.content}</div>)}
            {busy && <div className="pip-msg assistant faint">Thinking</div>}
            {err && <div className="error-box">{err}</div>}
          </div>
          {status?.mode === "claude" && (
            <label className="check xs" style={{ padding: "0 12px 6px" }}>
              <input type="checkbox" checked={share} onChange={(e) => setShare(e.target.checked)} />
              Share workspace summary with Claude (type names and counts, never row values)
            </label>
          )}
          <form className="pip-input" onSubmit={send}>
            <input className="input grow" placeholder="Ask Pip" value={input} onChange={(e) => setInput(e.target.value)} aria-label="Message Pip" maxLength={2000} />
            <button className="btn primary icon" disabled={busy || !input.trim()} aria-label="Send"><Send size={15} /></button>
          </form>
        </section>
      ) : (
        <>
          {bubble && tip && (
            <div className="pip-bubble" role="status">
              <button className="pip-bubble-x" onClick={() => setBubble(false)} aria-label="Hide tip"><X size={12} /></button>
              {greeting && <strong style={{ display: "block", marginBottom: 2 }}>Hi, I'm Pip, your guide to DataGram.</strong>}
              <span>{tip.text}</span>
              {tip.action && <div style={{ marginTop: 6 }}><button className="btn sm" onClick={() => go(tip.action!.to)}>{tip.action.label}</button></div>}
            </div>
          )}
          <button className="pip-button" onClick={() => setOpen(true)} onMouseEnter={() => tip && setBubble(true)} aria-label="Open Pip, your guide">
            <PipBird hop={hop} />
          </button>
        </>
      )}
    </div>
  );
}
