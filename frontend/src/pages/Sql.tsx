import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import { Download, FolderOpen, Play, Save } from "lucide-react";
import { post } from "../api";
import { SaveQuery, SavedQueries, InputFields, fromHash, inputsOf, sent, startOf, toHash, type Inputs, type SavedQuery } from "../components/savedsql";
import { PageHead } from "../components/Shell";
import { Async, Empty, ErrorBox, useAction, useApi } from "../components/ui";
import { num, saveCsv, show } from "../format";
import { useSession } from "../state";

interface Table { name: string; write: string; kind: "type" | "interface" | "link"; from?: string; to?: string; columns: { name: string; write: string; type: string | null; formula?: boolean }[] }
export interface Answer { columns: string[]; rows: unknown[][]; more: boolean; notes: string[] }

const KINDS = [["type", "Objects"], ["interface", "Interfaces"], ["link", "Links"]] as const;
const isObject = (v: unknown): v is string => typeof v === "string" && /^obj_[0-9a-f]+$/.test(v);

/** Every digit that came back. A very small number would be shown as 0 otherwise. */
const exact = (v: number) => (v !== 0 && Math.abs(v) < 1e-5 ? String(v) : v.toLocaleString(undefined, { maximumFractionDigits: 20 }));

export function AnswerTable({ ws, answer }: { ws: string; answer: Answer }) {
  return (
    <div className="table-wrap"><table className="data" data-testid="answer">
      <thead><tr>{answer.columns.map((c, i) => <th key={i}>{c}</th>)}</tr></thead>
      <tbody>{answer.rows.map((r, i) => <tr key={i}>{r.map((v, j) => <td key={j}>{isObject(v) ? <Link to={`/w/${ws}/objects/${v}`}>Open</Link> : typeof v === "number" ? exact(v) : show(v)}</td>)}</tr>)}</tbody>
    </table></div>
  );
}

/** One question, to know which one an answer belongs to. */
const said = (query: string, inputs: Inputs) => JSON.stringify([query, sent(query, inputs)]);

/** A first query to change: over the links if there are any, since joining is what the other pages cannot do. */
function example(tables: Table[]) {
  const link = tables.find((t) => t.kind === "link" && t.from !== t.to);
  const of = (name?: string) => tables.find((t) => t.kind !== "link" && t.name === name)?.write;
  if (link && of(link.from) && of(link.to)) return `SELECT b._title, count(*) AS linked\nFROM ${of(link.from)} a\nJOIN ${link.write} l ON l.from_id = a._id\nJOIN ${of(link.to)} b ON b._id = l.to_id\nGROUP BY b._id\nORDER BY linked DESC\nLIMIT 20`;
  return tables[0] ? `SELECT *\nFROM ${tables[0].write}\nLIMIT 20` : "";
}

/** The query stays after the # of the address, like an exploration: a link can be shared, and it never reaches a server log. What was
    filled in is not in the address. This browser keeps it with the page, for Back and a reload. */
export function Sql() {
  const { ws = "" } = useParams();
  const { hash, state } = useLocation();
  const nav = useNavigate();
  const { workspaces } = useSession();
  const canEdit = (workspaces.find((w) => w.id === ws)?.role ?? "viewer") !== "viewer";
  const asked = useMemo(() => fromHash(hash, (state as { filled?: Record<string, string> } | null)?.filled), [hash, state]);
  const [query, setQuery] = useState(asked.query);
  const [inputs, setInputs] = useState<Inputs>(asked.inputs);
  const [opened, setOpened] = useState<SavedQuery | null>(null);  // the saved one that this began with, to save it again
  const [dialog, setDialog] = useState<"list" | "save" | null>(null);
  const [answer, setAnswer] = useState<(Answer & { to: string }) | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [going, setGoing] = useState(false);
  const latest = useRef(0);
  const box = useRef<HTMLTextAreaElement>(null);
  const { run, busy } = useAction();
  const tables = useApi<{ items: Table[] }>(`/workspaces/${ws}/sql/tables`, [ws]);

  const kept = useApi<{ items: SavedQuery[] }>(`/workspaces/${ws}/sql/saved`, [ws]);

  const ask = async (q: string, values: Inputs) => {
    const mine = ++latest.current;
    setGoing(true);
    setError(null);
    try {
      const a = await post<Answer>(`/workspaces/${ws}/sql`, { query: q, inputs: sent(q, values) ?? {} });
      if (mine === latest.current) setAnswer({ ...a, to: said(q, values) });
    } catch (e) {
      if (mine === latest.current) { setError((e as Error).message); setAnswer(null); }
    } finally {
      if (mine === latest.current) setGoing(false);
    }
  };
  useEffect(() => {
    setQuery(asked.query);
    setInputs(asked.inputs);
    if (asked.query.trim() && sent(asked.query, asked.inputs)) void ask(asked.query, asked.inputs);
    else { latest.current++; setAnswer(null); setError(null); setGoing(false); }
  }, [ws, asked]);  // the address decides, so Back and a shared link show their own answer
  const names = inputsOf(query), ready = !!query.trim() && !!sent(query, inputs);
  const start = () => {
    if (!ready) return;
    if (said(query, inputs) === said(asked.query, asked.inputs)) void ask(query, inputs);
    else go(query, inputs);
  };
  const go = (q: string, values: Inputs) => nav(`/w/${ws}/sql#${toHash(q, values)}`, { state: { filled: Object.fromEntries(Object.entries(values).map(([n, f]) => [n, f.value])) } });
  const open = (s: SavedQuery) => { setDialog(null); setOpened(s); go(s.query, startOf(s)); };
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
          {(kept.data?.items.length ?? 0) > 0 && <button className="btn" onClick={() => setDialog("list")}><FolderOpen /> Saved ({kept.data!.items.length})</button>}
          {canEdit && <button className="btn" disabled={!query.trim()} onClick={() => setDialog("save")}><Save /> Save</button>}
          <button className="btn" disabled={busy || going || !answer?.rows.length || answer.to !== said(asked.query, asked.inputs)} onClick={() => run(async () => { saveCsv(await post<string>(`/workspaces/${ws}/sql/export.csv`, { query: asked.query, inputs: sent(asked.query, asked.inputs) ?? {} }), "answer"); return true; })}><Download /> Export CSV</button></>} />
      <Async state={tables}>{() => !items.length ? <div className="panel"><Empty title="Nothing to ask yet"><p>Upload files first.</p></Empty></div> : (
        <div className="sql-page">
          <div className="stack">
            <section className="panel" aria-label="Query"><div className="panel-body stack tight">
              <textarea ref={box} className="input mono" aria-label="SQL query" rows={9} maxLength={10_000} spellCheck={false} autoCapitalize="off" autoCorrect="off" placeholder={example(items)}
                value={query} onChange={(e) => setQuery(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); start(); } }} />
              {names.length > 0 && <InputFields names={names} inputs={inputs} onChange={setInputs} />}
              <div className="row wrap">
                <button className="btn primary" disabled={going || !ready} onClick={start}><Play /> {going ? "Running" : "Run"}</button>
                {!query && <button className="btn" onClick={() => setQuery(example(items))}>Start with an example</button>}
                <span className="xs muted">{query.trim() && !ready ? "Fill in each input to run it." : <>Ctrl or ⌘ and Enter runs it. Text goes in single quotes, and <code>:name</code> asks for a value.</>}</span>
              </div>
            </div></section>
            {error && <ErrorBox error={error} />}
            {answer && <section className="panel" aria-label="Answer">
              <div className="panel-head"><h2>{answer.more ? `The first ${num(answer.rows.length)} rows` : `${num(answer.rows.length)} ${answer.rows.length === 1 ? "row" : "rows"}`}</h2></div>
              {answer.notes.length > 0 && <div className="panel-body stack tight">{answer.notes.map((n) => <p key={n} className="small">{n}.</p>)}</div>}
              {answer.rows.length > 0 && <AnswerTable ws={ws} answer={answer} />}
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
      {dialog === "list" && kept.data && <SavedQueries ws={ws} items={kept.data.items} canEdit={canEdit} onOpen={open} onChange={kept.reload} onClose={() => setDialog(null)} />}
      {dialog === "save" && <SaveQuery ws={ws} query={query} inputs={inputs} from={opened} items={kept.data?.items ?? []} onSaved={kept.reload} onClose={() => setDialog(null)} />}
    </>
  );
}
