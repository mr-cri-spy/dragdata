import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { AlertTriangle } from "lucide-react";
import { num, stamp } from "../format";
import { useOnEvents } from "../state";
import { Async, Badge, Empty, useApi } from "./ui";

type Kind = "source" | "file" | "combined" | "cashflow" | "type" | "metric" | "rule" | "dashboard" | "action";
interface Node { id: string; kind: Kind; title: string; at?: string | null; rows?: number | null; problem?: string | null; link: string }
interface Flow { nodes: Node[]; edges: { from: string; to: string; how: string }[] }

const NAME: Record<Kind, string> = { source: "Scheduled pull", file: "File", combined: "Combined table", cashflow: "Solution", type: "Object type", metric: "Metric", rule: "Rule", dashboard: "Dashboard", action: "Action" };
const W = 170, H = 46, GAP_X = 48, GAP_Y = 14;
const href = (ws: string, link: string) => {
  const [what, id] = link.split(/:(.*)/);
  return `/w/${ws}/` + ({ objects: `graph?types=${id}`, file: `datasets?file=${id}`, measure: "measures", dashboard: `dashboards/${id}`, actions: "measures" }[what] ?? what);
};

/** Each node stands one column after the last of those it comes from. */
function layout(d: Flow) {
  const into = new Map<string, string[]>(d.nodes.map((n) => [n.id, []]));
  d.edges.forEach((e) => into.get(e.to)?.push(e.from));
  const depth = new Map<string, number>();
  const least: Partial<Record<Kind, number>> = { type: 1, metric: 2, rule: 2 };
  const of = (id: string, path: Set<string>): number => {
    const known = depth.get(id);
    if (known !== undefined) return known;
    if (path.has(id)) return 0;
    path.add(id);
    const n = Math.max(least[d.nodes.find((x) => x.id === id)!.kind] ?? 0, ...into.get(id)!.map((x) => of(x, path) + 1));
    path.delete(id);
    depth.set(id, n);
    return n;
  };
  d.nodes.forEach((n) => of(n.id, new Set()));
  const used = [...new Set(depth.values())].sort((a, b) => a - b);
  const columns = used.map((k) => d.nodes.filter((n) => depth.get(n.id) === k));
  const at = new Map<string, { x: number; y: number }>();
  const tall = Math.max(...columns.map((c) => c.length)) * (H + GAP_Y);
  columns.forEach((list, k) => {
    // Beside the middle of what it comes from, so that few lines cross.
    const middle = (n: Node) => { const ys = into.get(n.id)!.map((x) => at.get(x)?.y).filter((y): y is number => y !== undefined); return ys.length ? ys.reduce((a, b) => a + b, 0) / ys.length : Infinity; };
    const order = k === 0 ? list : [...list].sort((a, b) => middle(a) - middle(b) || a.title.localeCompare(b.title));
    const top = (tall - list.length * (H + GAP_Y)) / 2;
    order.forEach((n, i) => at.set(n.id, { x: k * (W + GAP_X), y: top + i * (H + GAP_Y) }));
  });
  return { at, width: columns.length * (W + GAP_X) - GAP_X, height: tall };
}

function reach(d: Flow, id: string, way: "from" | "to") {
  const seen = new Set<string>(), todo = [id];
  while (todo.length) {
    const x = todo.pop()!;
    d.edges.forEach((e) => { const [a, b] = way === "to" ? [e.from, e.to] : [e.to, e.from]; if (a === x && !seen.has(b) && b !== id) { seen.add(b); todo.push(b); } });
  }
  return seen;
}

/** What feeds what in this workspace, and what a problem somewhere reaches. */
export function FlowView({ ws }: { ws: string }) {
  const state = useApi<Flow>(`/workspaces/${ws}/flow`, [ws]);
  useOnEvents(state.reload, 2000);
  const { reload } = state;
  useEffect(() => { const t = setInterval(() => { if (!document.hidden) reload(); }, 60_000); return () => clearInterval(t); }, [reload]); // a pull that fails or changes nothing sends no event
  return <div className="panel" data-testid="flow"><Async state={state}>{(d) => (d.edges.length === 0 && !d.nodes.some((n) => n.problem) ? <Empty title="Nothing flows here yet"><p>Upload a file, and this page shows what it feeds.</p></Empty> : <Drawing ws={ws} d={d} />)}</Async></div>;
}

function Drawing({ ws, d }: { ws: string; d: Flow }) {
  const [chosen, setChosen] = useState<string | null>(null);
  const { at, width, height } = useMemo(() => layout(d), [d]);
  const by = useMemo(() => new Map(d.nodes.map((n) => [n.id, n])), [d]);
  const n = chosen ? by.get(chosen) : undefined;
  const up = useMemo(() => (n ? reach(d, n.id, "from") : new Set<string>()), [d, n]);
  const down = useMemo(() => (n ? reach(d, n.id, "to") : new Set<string>()), [d, n]);
  const lit = (id: string) => !n || id === n.id || up.has(id) || down.has(id);
  const troubled = d.nodes.filter((x) => x.problem);
  const list = (ids: Set<string>, way: "from" | "to") => [...ids].map((id) => {
    const e = d.edges.find((x) => (way === "from" ? x.from === id && x.to === n!.id : x.from === n!.id && x.to === id));
    const x = by.get(id)!;
    return <li key={id}><button className="flow-link" onClick={() => setChosen(id)}>{x.title}</button> <span className="xs muted">{NAME[x.kind].toLowerCase()}{e && way === "to" ? `, ${e.how}` : ""}</span></li>;
  });
  return (
    <>
      <div className="panel-head"><p className="small muted">Read it from left to right. Choose something to see what it comes from and what would notice if it changed.</p>
        {troubled.length > 0 && <span className="row wrap small"><AlertTriangle size={14} style={{ color: "var(--warn)" }} />{troubled.slice(0, 3).map((x) => <button key={x.id} className="flow-link" onClick={() => setChosen(x.id)}>{x.title}</button>)}{troubled.length > 3 && ` and ${troubled.length - 3} more`}</span>}</div>
      <div style={{ overflow: "auto", maxHeight: 620, padding: 16 }}>
        <div style={{ position: "relative", width, height }}>
          <svg width={width} height={height} style={{ position: "absolute", inset: 0 }} aria-hidden>
            {d.edges.map((e) => {
              const a = at.get(e.from)!, b = at.get(e.to)!, x1 = a.x + W, y1 = a.y + H / 2, x2 = b.x, y2 = b.y + H / 2, c = Math.max(30, (x2 - x1) / 2);
              const on = !!n && lit(e.from) && lit(e.to) && ((e.to === n.id || up.has(e.to)) && up.has(e.from) || (e.from === n.id || down.has(e.from)) && down.has(e.to));
              return <path key={e.from + e.to} d={`M${x1},${y1} C${x1 + c},${y1} ${x2 - c},${y2} ${x2},${y2}`} fill="none" stroke={on ? "var(--accent)" : "var(--line-strong)"} strokeWidth={on ? 2 : 1.2} opacity={n && !on ? 0.35 : 1} />;
            })}
          </svg>
          {d.nodes.map((x) => { const p = at.get(x.id)!; return (
            <button key={x.id} className={`flow-node k-${x.kind}`} aria-pressed={x.id === chosen} title={x.title} onClick={() => setChosen(x.id === chosen ? null : x.id)} style={{ left: p.x, top: p.y, width: W, height: H, opacity: lit(x.id) ? 1 : 0.35 }}>
              <span className="truncate">{x.title}</span><span className="xs muted truncate">{x.problem ? <span style={{ color: "var(--bad)" }}>{x.problem.split(":")[0]}</span> : NAME[x.kind]}{x.rows != null && `, ${num(x.rows)} ${x.rows === 1 ? "row" : "rows"}`}</span>
            </button>); })}
        </div>
      </div>
      {n && <div className="panel-body stack" style={{ borderTop: "1px solid var(--line)" }} data-testid="flow-detail">
        <div className="row between wrap"><span className="row wrap"><strong>{n.title}</strong><Badge>{NAME[n.kind]}</Badge>{n.at && <span className="small muted">last updated {stamp(n.at)}</span>}</span><Link className="btn sm" to={href(ws, n.link)}>Open</Link></div>
        {n.problem && <p className="note-box small">{n.problem}</p>}
        <div className="grid-2 small">
          <div><strong>Comes from {num(up.size)}</strong><ul>{list(up, "from")}</ul></div>
          <div><strong>Reaches {num(down.size)}</strong><ul>{list(down, "to")}</ul></div>
        </div>
      </div>}
    </>
  );
}
