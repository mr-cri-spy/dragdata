import { useState } from "react";
import { Plus, RefreshCw, Trash2 } from "lucide-react";
import { del, patch, post, put } from "../api";
import { num, stamp } from "../format";
import { FIELDS, RECORD_TYPES, suggestMappings, type RecordType } from "../pages/CashFlowImportWizard";
import { ChecksBadge, ChecksEditor, type ChecksOf } from "./checks";
import { ReadingEditor, type Reading } from "./reading";
import { Async, Badge, Empty, Field, Modal, useAction, useApi } from "./ui";

type Every = "hour" | "day" | "week" | null;
export interface Run { id: string; status: "loaded" | "unchanged" | "held" | "failed"; message: string; rows: number | null; started_at: string }
export interface Source { id: string; name: string; config: { kind: "postgres" | "web"; host?: string; schema?: string; table?: string; url?: string }; every: Every; next_run_at: string | null; stopped: boolean; cashflow: Feed | null; reading: Reading | null; checks: ChecksOf | null; runs: Run[] }
export interface Feed { record_type: RecordType; mapping: Record<string, string> }
interface Seen { tables?: { schema: string; table: string }[]; columns?: string[]; rows?: string[][] }
const EVERY: [string, string][] = [["hour", "Every hour"], ["day", "Every day"], ["week", "Every week"], ["", "Only by hand"]];
export const TONE = { loaded: "ok", unchanged: "", held: "warn", failed: "bad" } as const;

/** Owners connect a database table or a file on the web. Rendered for owners only; the API enforces it too. */
export function SourcesPanel({ ws }: { ws: string }) {
  const state = useApi<{ items: Source[] }>(`/workspaces/${ws}/sources`, [ws]);
  const [adding, setAdding] = useState(false);
  const [feeding, setFeeding] = useState<Source | null>(null);
  const [checking, setChecking] = useState<Source | null>(null);
  const [reading, setReading] = useState<Source | null>(null);
  const { run, busy } = useAction();
  const pull = (s: Source, accept: boolean) => run(() => post(`/workspaces/${ws}/sources/${s.id}/pull`, { accept_changes: accept }), "Pull started. Refresh in a few seconds to see the result.").then(state.reload);
  return (
    <div className="panel" data-testid="sources">
      <div className="panel-head">
        <div><h2>Scheduled pulls</h2><p className="small muted">Read a PostgreSQL table, a Google Sheet or a file on the web on a schedule. Each pull replaces the one before it.</p></div>
        <span className="row"><button className="btn" onClick={state.reload}>Refresh</button><button className="btn primary" onClick={() => setAdding(true)}><Plus size={14} /> Add source</button></span>
      </div>
      <Async state={state}>
        {(all) => { const d = { items: all.items.filter((s) => (s.config.kind as string) !== "tables") }; return d.items.length === 0 ? <Empty title="No sources yet" /> : (
          <div className="table-wrap"><table className="data">
            <thead><tr><th>Name</th><th>From</th><th>Schedule</th><th>Last pull</th><th /></tr></thead>
            <tbody>{d.items.map((s) => {
              const last = s.runs[0];
              return (
                <tr key={s.id}>
                  <td style={{ fontWeight: 500 }}>{s.name}{s.cashflow && <div><Badge tone="ok">In CashFlow</Badge></div>}{s.reading && <div className="xs muted">{[s.reading.steps.length > 0 && `${s.reading.steps.length} cleaning ${s.reading.steps.length === 1 ? "step" : "steps"}`, s.reading.key && "Reads only what changed"].filter(Boolean).join(". ")}</div>}<ChecksBadge of={s.checks} /></td>
                  <td className="mono xs">{s.config.kind === "postgres" ? `${s.config.host} ${s.config.schema}.${s.config.table}` : new URL(s.config.url ?? "https://x").hostname}</td>
                  <td><select className="input" aria-label={`Schedule of ${s.name}`} value={s.every ?? ""} disabled={busy} onChange={(e) => run(() => patch(`/workspaces/${ws}/sources/${s.id}`, { every: e.target.value || null }), "Schedule saved").then(state.reload)}>{EVERY.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select>
                    {s.stopped && <div className="xs" style={{ color: "var(--bad)" }}>Stopped after 5 failures in a row</div>}</td>
                  <td className="small">{last ? <><Badge tone={TONE[last.status]}>{last.status}</Badge> {last.rows != null && `${num(last.rows)} ${last.rows === 1 ? "row" : "rows"}, `}<span className="muted">{stamp(last.started_at)}</span>{last.message && <div>{last.message}{last.status === "held" && ". The earlier data is still in use."}</div>}</> : "Waiting for the first pull"}</td>
                  <td><span className="row">
                    {last?.status === "held" && last.rows !== 0 && <button className="btn sm" disabled={busy} onClick={() => pull(s, true)}>Load it anyway</button>}
                    <button className="btn sm" disabled={busy} onClick={() => pull(s, false)}><RefreshCw size={13} /> Pull now</button>
                    {s.runs.some((r) => r.rows) && <button className="btn sm" disabled={busy} onClick={() => setFeeding(s)}>CashFlow</button>}
                    <button className="btn sm" disabled={busy} onClick={() => setReading(s)}>Cleaning</button>
                    {s.runs.some((r) => r.rows) && <button className="btn sm" disabled={busy} onClick={() => setChecking(s)}>Checks</button>}
                    <button className="btn sm ghost icon" aria-label={`Delete ${s.name}`} disabled={busy} onClick={() => run(() => del(`/workspaces/${ws}/sources/${s.id}`), "Source deleted. What it loaded stays.").then(state.reload)}><Trash2 size={13} /></button>
                  </span></td>
                </tr>
              );
            })}</tbody>
          </table></div>
        ); }}
      </Async>
      {checking && <ChecksEditor ws={ws} source={checking} onClose={() => setChecking(null)} onSaved={() => { setChecking(null); state.reload(); }} />}
      {reading && <ReadingEditor ws={ws} source={reading} onClose={() => setReading(null)} onSaved={() => { setReading(null); state.reload(); }} />}
      {feeding && <CashFlowFeed ws={ws} source={feeding} onClose={() => setFeeding(null)} onSaved={() => { setFeeding(null); state.reload(); }} />}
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

interface Fit { total: number; ready: number; skipped: { reason: string; rows: number }[]; others: number }

/** Say once what the rows are and which column is which. Every later pull then updates CashFlow by itself. */
export function CashFlowFeed({ ws, source, onClose, onSaved }: { ws: string; source: Pick<Source, "id" | "name" | "cashflow">; onClose: () => void; onSaved: () => void }) {
  const base = `/workspaces/${ws}/sources/${source.id}/cashflow`;
  const state = useApi<{ columns: string[]; total: number }>(base, [ws, source.id]);
  const [chosen, setChosen] = useState<Feed | null>(source.cashflow);
  const [fit, setFit] = useState<Fit | null>(null);
  const [remove, setRemove] = useState(false);
  const { run, busy } = useAction();
  const columns = state.data?.columns ?? [];
  const set = (f: Feed | null) => { setChosen(f); setFit(null); };
  const missing = chosen ? FIELDS[chosen.record_type].filter((f) => f.required && !chosen.mapping[f.key]) : [];
  const done = (r: { message: string } | undefined) => { if (r) onSaved(); };
  return (
    <Modal title={`Use ${source.name} in CashFlow`} wide onClose={onClose} footer={<>
      <button className="btn" onClick={onClose}>Cancel</button>
      <button className="btn" disabled={busy || !chosen || missing.length > 0} onClick={() => run(() => post<Fit>(`${base}/preview`, chosen)).then((r) => { if (r) setFit(r); })}>Check</button>
      <button className="btn primary" disabled={busy || !chosen || !fit?.ready} onClick={() => run(() => put<{ message: string }>(base, chosen), "Saved. CashFlow now follows this source.").then(done)}>Save</button>
    </>}>
      <p className="small muted">Each good pull then replaces what the last one gave CashFlow, and the checks run again. Records imported by hand stay, unless they have the same ID.</p>
      <Async state={state}>{() => <>
        {/* The count belongs to these choices, so they stay put until it arrives. */}
        <fieldset disabled={busy} style={{ border: 0, margin: 0, padding: 0, minWidth: 0, display: "contents" }}>
        <Field label="What the rows are"><select className="input" value={chosen?.record_type ?? ""} onChange={(e) => { const t = e.target.value as RecordType; set(t ? { record_type: t, mapping: suggestMappings(columns, FIELDS[t]) } : null); }}>
          <option value="">Choose one</option>{RECORD_TYPES.map((t) => <option key={t.value} value={t.value}>{t.label}</option>)}</select></Field>
        {chosen && <div className="grid-2">{FIELDS[chosen.record_type].map((f) => (
          <Field key={f.key} label={f.label + (f.required ? ", required" : "")}><select className="input" value={chosen.mapping[f.key] ?? ""} onChange={(e) => set({ ...chosen, mapping: { ...chosen.mapping, [f.key]: e.target.value } })}>
            <option value="">Not in this source</option>{columns.map((c) => <option key={c} value={c}>{c}</option>)}</select></Field>))}</div>}
        </fieldset>
        {fit && <div className="note-box" data-testid="feed-fit">
          <strong>{num(fit.ready)} of {num(fit.total)} rows can be used.</strong>
          {fit.skipped.length > 0 && ` Left out: ${fit.skipped.map((x) => `${num(x.rows)} with ${x.reason}`).join(", ")}.`}
          {fit.others > 0 && ` CashFlow already has ${num(fit.others)} records of this kind from elsewhere. If they are the same documents, they may show up as duplicates.`}
        </div>}
        {source.cashflow && <div className="row wrap" style={{ marginTop: 12 }}>
          <button className="btn" disabled={busy} onClick={() => run(() => del<{ message: string }>(`${base}?remove_records=${remove}`), "CashFlow no longer uses this source").then(done)}>Stop using it in CashFlow</button>
          <label className="check small"><input type="checkbox" checked={remove} onChange={(e) => setRemove(e.target.checked)} /> Also take its records out of CashFlow</label>
        </div>}
      </>}</Async>
    </Modal>
  );
}
