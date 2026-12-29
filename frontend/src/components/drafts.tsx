import { useCallback, useEffect, useState, type ReactNode } from "react";
import { GitBranch, Trash2 } from "lucide-react";
import { ApiError, DRAFTED, del, draftOf, get, post, setDraft } from "../api";
import { num, show } from "../format";
import { QuestionsEffect, type Questions } from "./checked";
import { Async, Field, Modal, useAction, useApi } from "./ui";

export type Part = [string, string, string];
interface Change { id: string; title: string; rows: Part[]; by_email: string }
interface Draft { id: string; name: string; status: "draft" | "open"; mine: boolean; by_email: string; waits: boolean; shared: boolean; works: boolean; decides: boolean; changes: Change[]; problem: string | null; problem_at: string | null }
export interface Effect { problem: string | null; measures: { title: string; before: string | null; after: string | null; groups_differ: boolean }[]; examples: { title: string; before: unknown; after: unknown }[]; notes: string[]; questions: Questions | null; tables: TableEffect[] }
interface TableEffect { name: string; problem: string | null; new: boolean; before: number; after: number; come: number; go: number; columns_added: string[]; columns_gone: string[]; columns: string[]; rows: string[][]; all: boolean; gone_columns: string[]; gone: string[][] }

const state = (d: Draft) => [d.status, d.shared, ...d.changes.map((c) => c.id)].join();
const count = (n: number) => `${n} ${n === 1 ? "change" : "changes"}`;

/** Every page reads the definitions again, so the page is loaded afresh. */
export function enter(ws: string, id: string | null) {
  setDraft(ws, id);
  location.reload();
}

export function Parts({ rows, after }: { rows: Part[]; after: string }) {
  if (!rows.length) return null;
  return <div className="table-wrap"><table className="data"><thead><tr><th>Part</th><th>Now</th><th>{after}</th></tr></thead>
    <tbody>{rows.map(([k, a, b]) => <tr key={k}><td>{k}</td><td className={k === "Code" ? "muted mono xs" : "muted"} style={{ whiteSpace: "pre-wrap" }}>{a || "–"}</td><td className={k === "Code" ? "mono xs" : ""} style={{ fontWeight: 500, whiteSpace: "pre-wrap" }}>{b || "–"}</td></tr>)}</tbody></table></div>;
}

const Some = ({ columns, rows }: { columns: string[]; rows: string[][] }) => (
  <div className="table-wrap"><table className="data"><thead><tr>{columns.map((c) => <th key={c}>{c}</th>)}</tr></thead>
    <tbody>{rows.map((r, i) => <tr key={i}>{r.map((v, j) => <td key={j}>{v}</td>)}</tr>)}</tbody></table></div>);

/** The rows of a combined table, made with the draft and without it from the same tables. */
function TableView({ t }: { t: TableEffect }) {
  const same = !t.new && !t.come && !t.go && !t.columns_added.length && !t.columns_gone.length;
  return (
    <section className="stack tight" data-testid="table-effect">
      <h4>Table {t.name}</h4>
      {t.problem ? <p className="small" style={{ color: "var(--warn)" }}>It cannot be made: {t.problem}</p>
        : same ? <p className="small">The same {num(t.after)} {t.after === 1 ? "row" : "rows"} as now.</p> : <>
          <p className="small">{t.new ? `New, with ${num(t.after)} ${t.after === 1 ? "row" : "rows"}.` : `${num(t.before)} rows now, ${num(t.after)} with the draft. ${num(t.come)} new or different, ${num(t.go)} no longer there.`}
            {t.columns_added.length > 0 && ` New columns: ${t.columns_added.join(", ")}.`}{t.columns_gone.length > 0 && ` Columns that go: ${t.columns_gone.join(", ")}.`}</p>
          {!t.new && (t.columns_added.length > 0 || t.columns_gone.length > 0) && <span className="xs muted">The counts compare the columns that are there both times.</span>}
          {t.rows.length > 0 && <><span className="xs muted">{t.all ? "The first rows" : "Rows that come, the first few"}</span><Some columns={t.columns} rows={t.rows} /></>}
          {t.gone.length > 0 && <><span className="xs muted">Rows that go, the first few</span><Some columns={t.gone_columns} rows={t.gone} /></>}
        </>}
    </section>
  );
}

export function EffectView({ effect, after }: { effect: Effect; after: string }) {
  return (
    <div className="stack tight" data-testid="effect" aria-live="polite">
      {effect.problem ? <p className="small" style={{ color: "var(--warn)" }}>{effect.problem}</p> : <>
        {effect.measures.length === 0 && <p className="small">No metric or rule that you can see gets another value.</p>}
        {effect.measures.length > 0 && <div className="table-wrap"><table className="data"><thead><tr><th>Metric or rule</th><th>Value now</th><th>{after}</th></tr></thead>
          <tbody>{effect.measures.map((m, i) => <tr key={i}><td>{m.title}</td><td className="muted">{m.before ?? "Does not exist yet"}</td><td style={{ fontWeight: 500 }}>{m.after ?? "Deleted"}{m.groups_differ && " (its groups change)"}</td></tr>)}</tbody></table></div>}
        {effect.examples.length > 0 && <div className="table-wrap"><table className="data"><thead><tr><th>For example</th><th>Now</th><th>{after}</th></tr></thead>
          <tbody>{effect.examples.map((e, i) => <tr key={i}><td>{e.title}</td><td className="muted">{show(e.before)}</td><td style={{ fontWeight: 500 }}>{show(e.after)}</td></tr>)}</tbody></table></div>}
        {effect.questions && <QuestionsEffect found={effect.questions} after={after} />}
        {effect.tables?.map((t) => <TableView key={t.name} t={t} />)}
        {effect.tables?.length > 0 && <p className="xs muted">These rows are loaded once the draft is made. What metrics and rules then make of them is not worked out here.</p>}
        {effect.notes.map((n, i) => <p key={i} className="small">{n}</p>)}
      </>}
    </div>
  );
}

/** Start a draft, or go on with one. Shown where definitions are changed. */
export function DraftButton({ ws }: { ws: string }) {
  const [open, setOpen] = useState(false);
  if (draftOf(ws)) return null;
  return <>
    <button className="btn" onClick={() => setOpen(true)}><GitBranch /> Work in a draft</button>
    {open && <Choose ws={ws} onClose={() => setOpen(false)} />}
  </>;
}

function Choose({ ws, onClose }: { ws: string; onClose: () => void }) {
  const state = useApi<{ items: { id: string; name: string; status: string; changes: number; mine: boolean; by_email: string }[] }>(`/workspaces/${ws}/drafts`);
  const [name, setName] = useState("");
  const { run, busy } = useAction();
  const start = () => run(() => post<{ id: string }>(`/workspaces/${ws}/drafts`, { name })).then((r) => { if (r) enter(ws, r.id); });
  return (
    <Modal title="Work in a draft" onClose={onClose}
      footer={<><button className="btn" data-close onClick={onClose}>Cancel</button><button className="btn primary" disabled={busy || !name.trim()} onClick={() => void start()}>Start</button></>}>
      <p className="small muted">Make several changes to definitions, look around as if they were made, and then make all of them at once. Until then nobody else sees them, unless you let the other editors work in it too.</p>
      <Field label="Name of the draft"><input className="input" maxLength={80} value={name} placeholder="For example: new balance per customer" onChange={(e) => setName(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter" && name.trim() && !busy) void start(); }} /></Field>
      <Async state={state}>{(d) => d.items.length ? <div className="stack tight"><h4>Go on with one</h4>
        {d.items.map((x) => <div key={x.id} className="row between"><span>{x.name} <span className="small muted">{!x.mine && `of ${x.by_email}, `}{count(x.changes)}{x.status === "open" && ", waits for an owner"}</span></span><button className="btn sm" onClick={() => enter(ws, x.id)}>Open</button></div>)}
      </div> : null}</Async>
    </Modal>
  );
}

/** Stays above every page while someone works in a draft. */
export function DraftBanner({ ws }: { ws: string }) {
  const id = draftOf(ws);
  const [draft, setIt] = useState<Draft | null>(null);
  const [error, setError] = useState("");
  const [open, setOpen] = useState(false);
  const lost = useCallback((e: ApiError) => {
    const gone = [403, 404, 409].includes(e.status); // finished, discarded, or of somebody else
    if (gone) enter(ws, null);
    return gone;
  }, [ws]);
  const load = useCallback(() => {
    if (!id) return;
    get<Draft>(`/workspaces/${ws}/drafts/${id}`).then((d) => { setIt(d); setError(""); }).catch((e: ApiError) => { if (!lost(e)) setError(e.message); });
  }, [ws, id, lost]);
  useEffect(() => {
    setIt(null);
    load();
    window.addEventListener(DRAFTED, load);
    return () => window.removeEventListener(DRAFTED, load);
  }, [load]);
  const shared = !!draft?.shared, seen = draft ? state(draft) : "";
  const [fresh, setFresh] = useState(false); // somebody else changed it, and this page still shows it as it was
  useEffect(() => {
    if (!shared) return;
    const t = setInterval(() => {
      if (!document.hidden) get<Draft>(`/workspaces/${ws}/drafts/${id}`).then((d) => { if (state(d) !== seen) setFresh(true); }).catch(lost);
    }, 15000);
    return () => clearInterval(t);
  }, [ws, id, shared, seen, lost]);
  if (!id) return null;
  return (
    <div className="draft-bar" role="region" aria-label="Draft" data-testid="draft-bar">
      <GitBranch size={16} aria-hidden />
      <span className="grow">
        {draft ? <><b>{draft.name}</b> <span className="small">{draft.mine ? count(draft.changes.length) : `of ${draft.by_email}, ${count(draft.changes.length)}`}. {draft.problem
          ? "One of them can no longer be made." : draft.status === "open" && draft.mine ? "It waits for an owner." : "Ontology, Metrics, Dashboards, Explore and combined tables show the draft. Everything else is live."}</span></> : <span className="small">{error || "Opening the draft"}</span>}
      </span>
      {fresh && <button className="btn sm" onClick={() => location.reload()}>Somebody changed it. Show that</button>}
      {draft && <button className="btn sm" onClick={() => setOpen(true)}>See changes</button>}
      <button className="btn sm" onClick={() => enter(ws, null)}>Leave</button>
      {open && draft && <Changes ws={ws} draft={draft} reload={load} onClose={() => setOpen(false)} />}
    </div>
  );
}

function Changes({ ws, draft: d, reload, onClose }: { ws: string; draft: Draft; reload: () => void; onClose: () => void }) {
  const at = `/workspaces/${ws}/drafts/${d.id}`;
  const { run, busy } = useAction();
  const [effect, setEffect] = useState<Effect | null>(null);
  const [going, setGoing] = useState(false);
  const work = d.works && (d.mine || d.shared), some = d.changes.length > 0;
  const act = (fn: () => Promise<unknown>, ok: string, then: () => void) => void run(fn, ok).then((r) => { if (r) then(); });
  let foot: ReactNode = <button className="btn" data-close onClick={onClose}>Close</button>;
  if (going) foot = <><span className="small grow">Discard this draft and its {count(d.changes.length)}?</span><button className="btn" onClick={() => setGoing(false)}>Keep it</button><button className="btn danger" disabled={busy} onClick={() => act(() => del(at), "Draft discarded", () => enter(ws, null))}>Discard</button></>;
  else if (work && d.decides) foot = <><button className="btn" onClick={() => setGoing(true)}>Discard draft</button><span className="grow" /><button className="btn primary" disabled={busy || !some || !!d.problem} onClick={() => act(() => post(`${at}/finish`, { seen: d.changes.map((c) => c.id) }), "All changes are made", () => enter(ws, null))}>{d.waits ? "Ask an owner to approve" : "Make all changes"}</button></>;
  else if (d.mine) foot = <button className="btn" disabled={busy} onClick={() => act(() => post(`${at}/take-back`), "You can change it again", () => enter(ws, d.id))}>Take back and go on</button>;
  return (
    <Modal title={d.name} onClose={onClose} footer={foot} wide>
      {!some && <p className="small">No changes yet. What you save on the Ontology, Metrics and Dashboards pages is added here, and so are combined tables on the Datasets page.</p>}
      {d.problem && <p className="small" style={{ color: "var(--warn)" }}>{d.problem}. {work && "Remove it, and make the change again if you still need it."}</p>}
      {d.changes.map((c) => (
        <section key={c.id} className="stack tight" data-testid="drafted">
          <div className="row between"><h4 style={c.id === d.problem_at ? { color: "var(--warn)" } : undefined}>{c.title}{d.shared && <span className="xs muted" style={{ fontWeight: 400 }}> by {c.by_email}</span>}</h4>
            {work && <button className="btn sm" disabled={busy} aria-label={`Remove: ${c.title}`} onClick={() => act(() => del(`${at}/changes/${c.id}`), "Removed", () => { setEffect(null); reload(); })}><Trash2 size={14} /> Remove</button>}</div>
          <Parts rows={c.rows} after="In the draft" />
        </section>
      ))}
      {work && d.decides && <label className="row small"><input type="checkbox" checked={d.shared} disabled={busy} onChange={(e) => act(() => post(`${at}/share`, { shared: e.target.checked }), e.target.checked ? "Other editors can work in it" : "Only you work in it", reload)} /> Let the other editors and owners work in it too</label>}
      {work && !d.decides && <p className="xs muted">Only {d.by_email} or an owner can finish or discard it.</p>}
      {some && !d.problem && <div><button className="btn" disabled={busy} onClick={() => void run(() => get<Effect>(`/workspaces/${ws}/reviews/${d.id}/effect`)).then((x) => { if (x) setEffect(x); })}>See what would change</button></div>}
      {effect && <EffectView effect={effect} after="With the draft" />}
    </Modal>
  );
}
