import { useEffect, useRef, useState } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import { Download, Play } from "lucide-react";
import { post } from "../api";
import { PageHead } from "../components/Shell";
import { Async, Empty, ErrorBox, useAction, useApi } from "../components/ui";
import { num, saveCsv, show } from "../format";

interface Table { name: string; write: string; kind: "type" | "interface" | "link"; from?: string; to?: string; columns: { name: string; write: string; type: string | null; formula?: boolean }[] }
interface Answer { columns: string[]; rows: unknown[][]; more: boolean; notes: string[] }

const KINDS = [["type", "Objects"], ["interface", "Interfaces"], ["link", "Links"]] as const;
const isObject = (v: unknown): v is string => typeof v === "string" && /^obj_[0-9a-f]+$/.test(v);

/** The query stays after the # of the address, like an exploration: a link can be shared, and it never reaches a server log. */
function fromHash(hash: string) {
  try { return decodeURIComponent(hash.slice(1)); } catch { return ""; }
}

/** Every digit that came back. A very small number would be shown as 0 otherwise. */
const exact = (v: number) => (v !== 0 && Math.abs(v) < 1e-5 ? String(v) : v.toLocaleString(undefined, { maximumFractionDigits: 20 }));

/** A first query to change: over the links if there are any, since joining is what the other pages cannot do. */
function example(tables: Table[]) {
  const link = tables.find((t) => t.kind === "link" && t.from !== t.to);
  const of = (name?: string) => tables.find((t) => t.kind !== "link" && t.name === name)?.write;
  if (link && of(link.from) && of(link.to)) return `SELECT b._title, count(*) AS linked\nFROM ${of(link.from)} a\nJOIN ${link.write} l ON l.from_id = a._id\nJOIN ${of(link.to)} b ON b._id = l.to_id\nGROUP BY b._id\nORDER BY linked DESC\nLIMIT 20`;
  return tables[0] ? `SELECT *\nFROM ${tables[0].write}\nLIMIT 20` : "";
}

export function Sql() {
  const { ws = "" } = useParams();
  const { hash } = useLocation();
  const nav = useNavigate();
  const asked = fromHash(hash);
  const [query, setQuery] = useState(asked);
  const [answer, setAnswer] = useState<(Answer & { to: string }) | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [going, setGoing] = useState(false);
  const latest = useRef(0);
  const box = useRef<HTMLTextAreaElement>(null);
  const { run, busy } = useAction();
  const tables = useApi<{ items: Table[] }>(`/workspaces/${ws}/sql/tables`, [ws]);

  const ask = async (q: string) => {
    const mine = ++latest.current;
    setGoing(true);
    setError(null);
    try {
      const a = await post<Answer>(`/workspaces/${ws}/sql`, { query: q });
      if (mine === latest.current) setAnswer({ ...a, to: q });
    } catch (e) {
      if (mine === latest.current) { setError((e as Error).message); setAnswer(null); }
    } finally {
      if (mine === latest.current) setGoing(false);
    }
  };
  useEffect(() => {
    setQuery(asked);
    if (asked.trim()) void ask(asked);
    else { latest.current++; setAnswer(null); setError(null); setGoing(false); }
  }, [ws, asked]);  // the address decides, so Back and a shared link show their own answer
  const start = () => {
    if (!query.trim()) return;
    if (query === asked) void ask(query);
    else nav(`/w/${ws}/sql#${encodeURIComponent(query)}`);
  };
  const insert = (text: string) => {
    const el = box.current, a = el?.selectionStart ?? query.length, b = el?.selectionEnd ?? a;
    setQuery(query.slice(0, a) + text + query.slice(b));
    requestAnimationFrame(() => { el?.focus(); el?.setSelectionRange(a + text.length, a + text.length); });
  };
  const items = tables.data?.items ?? [];
  return (
    <>
      <PageHead title="SQL" sub="Ask with a query over the objects and their links. It only reads, and you see only what you may see."
        actions={<><Link className="btn" to={`/w/${ws}/explore`}>Explore</Link>
          <button className="btn" disabled={busy || going || !answer?.rows.length || answer.to !== asked} onClick={() => run(async () => { saveCsv(await post<string>(`/workspaces/${ws}/sql/export.csv`, { query: asked }), "answer"); return true; })}><Download /> Export CSV</button></>} />
      <Async state={tables}>{() => !items.length ? <div className="panel"><Empty title="Nothing to ask yet"><p>Upload files first.</p></Empty></div> : (
        <div className="sql-page">
          <div className="stack">
            <section className="panel" aria-label="Query"><div className="panel-body stack tight">
              <textarea ref={box} className="input mono" aria-label="SQL query" rows={9} maxLength={10_000} spellCheck={false} autoCapitalize="off" autoCorrect="off" placeholder={example(items)}
                value={query} onChange={(e) => setQuery(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); start(); } }} />
              <div className="row wrap">
                <button className="btn primary" disabled={going || !query.trim()} onClick={start}><Play /> {going ? "Running" : "Run"}</button>
                {!query && <button className="btn" onClick={() => setQuery(example(items))}>Start with an example</button>}
                <span className="xs muted">Ctrl or ⌘ and Enter runs it. Text goes in single quotes.</span>
              </div>
            </div></section>
            {error && <ErrorBox error={error} />}
            {answer && <section className="panel" aria-label="Answer">
              <div className="panel-head"><h2>{answer.more ? `The first ${num(answer.rows.length)} rows` : `${num(answer.rows.length)} ${answer.rows.length === 1 ? "row" : "rows"}`}</h2></div>
              {answer.notes.length > 0 && <div className="panel-body stack tight">{answer.notes.map((n) => <p key={n} className="small">{n}.</p>)}</div>}
              {answer.rows.length > 0 && <div className="table-wrap"><table className="data" data-testid="answer">
                <thead><tr>{answer.columns.map((c, i) => <th key={i}>{c}</th>)}</tr></thead>
                <tbody>{answer.rows.map((r, i) => <tr key={i}>{r.map((v, j) => <td key={j}>{isObject(v) ? <Link to={`/w/${ws}/objects/${v}`}>Open</Link> : typeof v === "number" ? exact(v) : show(v)}</td>)}</tr>)}</tbody>
              </table></div>}
            </section>}
          </div>
          <aside className="panel" aria-label="Tables"><div className="panel-head"><h2>Tables</h2></div><div className="panel-body stack tight">
            <p className="xs muted">Click a name to put it in the query. Join a link table on <code>_id</code>.</p>
            {KINDS.map(([kind, title]) => { const some = items.filter((t) => t.kind === kind); return some.length > 0 && <div key={kind} className="stack tight">
              <h3 className="small">{title}</h3>
              {some.map((t) => <details key={t.name}>
                <summary>{t.name}</summary>
                <div className="sql-names">
                  <button type="button" className="btn sm" onClick={() => insert(t.write)}>{t.write}</button>
                  {t.columns.map((c) => <button key={c.name} type="button" className="btn sm ghost" title={c.formula ? "A formula" : undefined} onClick={() => insert(c.write)}>{c.write} <span className="xs muted">{t.kind === "link" ? (c.name === "from_id" ? t.from : t.to) : c.type ?? "text"}</span></button>)}
                </div>
              </details>)}
            </div>; })}
          </div></aside>
        </div>)}</Async>
    </>
  );
}
