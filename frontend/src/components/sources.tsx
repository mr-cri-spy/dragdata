import { useState } from "react";
import { Plus, RefreshCw, Trash2 } from "lucide-react";
import { del, patch, post } from "../api";
import { num, stamp } from "../format";
import { Async, Badge, Empty, Field, Modal, useAction, useApi } from "./ui";

type Every = "hour" | "day" | "week" | null;
interface Run { id: string; status: "loaded" | "unchanged" | "held" | "failed"; message: string; rows: number | null; started_at: string }
interface Source { id: string; name: string; config: { kind: "postgres" | "web"; host?: string; schema?: string; table?: string; url?: string }; every: Every; next_run_at: string | null; stopped: boolean; runs: Run[] }
interface Seen { tables?: { schema: string; table: string }[]; columns?: string[]; rows?: string[][] }
const EVERY: [string, string][] = [["hour", "Every hour"], ["day", "Every day"], ["week", "Every week"], ["", "Only by hand"]];
const TONE = { loaded: "ok", unchanged: "", held: "warn", failed: "bad" } as const;

/** Owners connect a database table or a file on the web. Rendered for owners only; the API enforces it too. */
export function SourcesPanel({ ws }: { ws: string }) {
  const state = useApi<{ items: Source[] }>(`/workspaces/${ws}/sources`, [ws]);
  const [adding, setAdding] = useState(false);
  const { run, busy } = useAction();
  const pull = (s: Source, accept: boolean) => run(() => post(`/workspaces/${ws}/sources/${s.id}/pull`, { accept_changes: accept }), "Pull started. Refresh in a few seconds to see the result.").then(state.reload);
  return (
    <div className="panel" data-testid="sources">
      <div className="panel-head">
        <div><h2>Scheduled pulls</h2><p className="small muted">Read a PostgreSQL table, a Google Sheet or a file on the web on a schedule. Each pull replaces the one before it.</p></div>
        <span className="row"><button className="btn" onClick={state.reload}>Refresh</button><button className="btn primary" onClick={() => setAdding(true)}><Plus size={14} /> Add source</button></span>
      </div>
      <Async state={state}>
        {(d) => d.items.length === 0 ? <Empty title="No sources yet" /> : (
          <div className="table-wrap"><table className="data">
            <thead><tr><th>Name</th><th>From</th><th>Schedule</th><th>Last pull</th><th /></tr></thead>
            <tbody>{d.items.map((s) => {
              const last = s.runs[0];
              return (
                <tr key={s.id}>
                  <td style={{ fontWeight: 500 }}>{s.name}</td>
                  <td className="mono xs">{s.config.kind === "postgres" ? `${s.config.host} ${s.config.schema}.${s.config.table}` : new URL(s.config.url ?? "https://x").hostname}</td>
                  <td><select className="input" aria-label={`Schedule of ${s.name}`} value={s.every ?? ""} disabled={busy} onChange={(e) => run(() => patch(`/workspaces/${ws}/sources/${s.id}`, { every: e.target.value || null }), "Schedule saved").then(state.reload)}>{EVERY.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select>
                    {s.stopped && <div className="xs" style={{ color: "var(--bad)" }}>Stopped after 5 failures in a row</div>}</td>
                  <td className="small">{last ? <><Badge tone={TONE[last.status]}>{last.status}</Badge> {last.rows != null && `${num(last.rows)} ${last.rows === 1 ? "row" : "rows"}, `}<span className="muted">{stamp(last.started_at)}</span>{last.message && <div>{last.message}{last.status === "held" && ". The earlier data is still in use."}</div>}</> : "Waiting for the first pull"}</td>
                  <td><span className="row">
                    {last?.status === "held" && last.rows !== 0 && <button className="btn sm" disabled={busy} onClick={() => pull(s, true)}>Load it anyway</button>}
                    <button className="btn sm" disabled={busy} onClick={() => pull(s, false)}><RefreshCw size={13} /> Pull now</button>
                    <button className="btn sm ghost icon" aria-label={`Delete ${s.name}`} disabled={busy} onClick={() => run(() => del(`/workspaces/${ws}/sources/${s.id}`), "Source deleted. What it loaded stays.").then(state.reload)}><Trash2 size={13} /></button>
                  </span></td>
                </tr>
              );
            })}</tbody>
          </table></div>
        )}
      </Async>
      {adding && <Add ws={ws} onClose={() => setAdding(false)} onSaved={() => { setAdding(false); state.reload(); }} />}
    </div>
  );
}

function Add({ ws, onClose, onSaved }: { ws: string; onClose: () => void; onSaved: () => void }) {
  const [f, setF] = useState({ kind: "web", url: "", host: "", port: "5432", database: "", user: "", ca: "", secret: "", at: "", name: "", every: "day" });
  const [seen, setSeen] = useState<Seen | null>(null);
  const [tables, setTables] = useState<{ schema: string; table: string }[]>([]);
  const [skip, setSkip] = useState<string[]>([]);
  const { run, busy } = useAction();
  const web = f.kind === "web";
  /** Any change to the connection makes the last check out of date. */
  const set = (c: Partial<typeof f>) => { setF({ ...f, ...c, ...("at" in c ? {} : { at: "" }) }); setSeen(null); setSkip([]); if (!("at" in c)) setTables([]); };
  const config = (at: string, columns: string[]) => {
    const [schema, table] = at ? JSON.parse(at) as [string, string] : ["public", ""];
    return web ? { kind: "web", url: f.url } : { kind: "postgres", host: f.host, port: Number(f.port), database: f.database, user: f.user, schema, table, columns, ca_certificate: f.ca };
  };
  const look = (at: string) => run(() => post<Seen>(`/workspaces/${ws}/sources/look`, { config: config(at, []), secret: f.secret })).then((r) => {
    if (r?.tables) setTables(r.tables); else if (r) setSeen(r);
  });
  const save = () => run(() => post(`/workspaces/${ws}/sources`, {
    name: f.name, every: f.every || null, secret: f.secret,
    config: config(f.at, skip.length ? (seen?.columns ?? []).filter((c) => !skip.includes(c)) : []),
  }), "Source added. The first pull starts now.").then((r) => { if (r) onSaved(); });
  return (
    <Modal title="Add source" wide onClose={onClose} footer={<>
      <button className="btn" onClick={onClose}>Cancel</button>
      <button className="btn" disabled={busy || (web ? f.url.length < 9 : !f.host || !f.database || !f.user)} onClick={() => look(f.at)}>Check</button>
      <button className="btn primary" disabled={busy || !seen || !f.name || seen.columns?.length === skip.length} onClick={save}>Save</button>
    </>}>
      <Field label="Where the data is"><select className="input" value={f.kind} onChange={(e) => set({ kind: e.target.value, secret: "" })}><option value="web">Google Sheet or file on the web</option><option value="postgres">PostgreSQL database</option></select></Field>
      {web ? <>
        <Field label="Link (CSV, JSON or Excel file, or a Google Sheet)"><input className="input" type="url" placeholder="https://" value={f.url} onChange={(e) => set({ url: e.target.value })} /></Field>
        <Field label="Access token, if the address needs one"><input className="input" type="password" autoComplete="off" value={f.secret} onChange={(e) => set({ secret: e.target.value })} /></Field>
        <p className="note-box">A Google Sheet must be shared with anyone who has the link, so do not use one that holds private data.</p>
      </> : <>
        <div className="grid-2"><Field label="Host"><input className="input" placeholder="db.example.com" value={f.host} onChange={(e) => set({ host: e.target.value })} /></Field>
          <Field label="Port"><input className="input" inputMode="numeric" value={f.port} onChange={(e) => set({ port: e.target.value })} /></Field>
          <Field label="Database"><input className="input" value={f.database} onChange={(e) => set({ database: e.target.value })} /></Field>
          <Field label="User (one that can only read is safest)"><input className="input" autoComplete="off" value={f.user} onChange={(e) => set({ user: e.target.value })} /></Field></div>
        <Field label="Password"><input className="input" type="password" autoComplete="new-password" value={f.secret} onChange={(e) => set({ secret: e.target.value })} /></Field>
        <Field label="CA certificate, only if your provider gives you one"><textarea className="input mono xs" rows={2} value={f.ca} onChange={(e) => set({ ca: e.target.value })} /></Field>
        {tables.length > 0 && <Field label="Table or view"><select className="input" value={f.at} onChange={(e) => { set({ at: e.target.value }); if (e.target.value) look(e.target.value); }}><option value="">Choose one</option>{tables.map((t) => <option key={`${t.schema}.${t.table}`} value={JSON.stringify([t.schema, t.table])}>{t.schema}.{t.table}</option>)}</select></Field>}
      </>}
      {seen?.columns && <>
        <div className="table-wrap"><table className="data" data-testid="source-preview">
          <thead><tr>{seen.columns.map((c) => <th key={c}>{web ? c : <label className="check"><input type="checkbox" checked={!skip.includes(c)} onChange={(e) => setSkip(e.target.checked ? skip.filter((x) => x !== c) : [...skip, c])} /> {c}</label>}</th>)}</tr></thead>
          <tbody>{seen.rows?.map((r, i) => <tr key={i}>{r.map((v, j) => <td key={j} className={skip.includes(seen.columns![j]) ? "faint" : ""}>{v}</td>)}</tr>)}</tbody>
        </table></div>
        <div className="grid-2"><Field label="What the rows are, such as Invoices"><input className="input" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
          <Field label="Schedule"><select className="input" value={f.every} onChange={(e) => setF({ ...f, every: e.target.value })}>{EVERY.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></Field></div>
      </>}
    </Modal>
  );
}
