import { useRef, useState } from "react";
import { Plus, RefreshCw, Trash2 } from "lucide-react";
import { del, patch, post, put } from "../api";
import { num, stamp } from "../format";
import { FIELDS, RECORD_TYPES, suggestMappings, type RecordType } from "../pages/CashFlowImportWizard";
import { ChecksBadge, ChecksEditor, type ChecksOf } from "./checks";
import { ReadingEditor, type Reading } from "./reading";
import { Async, Badge, Empty, Field, Modal, useAction, useApi } from "./ui";

type Every = "arrival" | "hour" | "day" | "week" | null;
export interface Run { id: string; status: "loaded" | "unchanged" | "held" | "failed"; message: string; rows: number | null; started_at: string }
export interface Source { id: string; name: string; config: { kind: "postgres" | "mysql" | "web" | "api" | "bucket" | "mail" | "sftp" | "folder" | "tally" | "push"; company?: string; what?: string; host?: string; sender?: string; schema?: string; table?: string; url?: string; bucket?: string; path?: string; key?: string[] }; sent: { rows: number; last_at: string | null; hint: string } | null; every: Every; next_run_at: string | null; stopped: boolean; cashflow: Feed | null; reading: Reading | null; checks: ChecksOf | null; runs: Run[] }
export interface Feed { record_type: RecordType; mapping: Record<string, string> }
/** How a web API is asked for the next page, and what has to be said for it. */
const PAGES: [string, string, string, string][] = [
  ["one", "Everything comes at once", "", ""],
  ["page", "By the number of the page, such as ?page=2", "", "Name of the page number in the address, such as page"],
  ["offset", "By how many rows to skip, such as ?offset=100", "", "Name of that number in the address, such as offset"],
  ["cursor", "With a mark that the answer holds", "Where the mark is, such as paging.next.after", "Name in the address that takes the mark, such as after"],
  ["next", "With an address that the answer holds", "Where the address is, such as links.next", ""],
  ["last", "With a value of the last row", "Which value, such as id", "Name in the address that takes it, such as starting_after"],
  ["link", "With a Link header", "", ""],
];
export const KEYS: [string, string, string][] = [["bearer", "As a bearer token (most common)", ""], ["header", "In a header of its own", "Name of the header, such as X-Api-Key"], ["basic", "As user:password (Basic)", ""], ["address", "In the address", "Name in the address, such as api_key"]];
interface Seen { host_keys?: { kind: string; fingerprint: string }[]; names?: string[]; companies?: string[]; file?: string; files?: number; pages?: { rows_at: string; first: number; second: number }; tables?: { schema: string; table: string }[]; columns?: string[]; rows?: string[][] }
const EVERY: [string, string][] = [["hour", "Every hour"], ["day", "Every day"], ["week", "Every week"], ["", "Only by hand"]];
const COMES: [string, string][] = [["arrival", "Soon after a file comes"], ...EVERY];
const SENT: [string, string][] = [["arrival", "Soon after they arrive"], ...EVERY];
const TALLY: [string, string][] = [["sales", "Sales invoices"], ["orders", "Sales orders"], ["receipts", "Money received"], ["ledgers", "Ledgers with their balance"]];
/** 1 April, when the books of a year begin in India. */
const yearStart = (d = new Date()) => `${d.getFullYear() - (d.getMonth() < 3 ? 1 : 0)}-04-01`;
/** orders-2027-01-02.csv as orders-*.csv, for the files that come after it. Empty if its name has no number. */
const wider = (typed: string) => {
  const path = typed.replace(/\\/g, "/"), cut = path.lastIndexOf("/") + 1, m = /^(.*?)\d(?:.*\d)?(.*?)(\.[^.]+(?:\.gz)?)$/i.exec(path.slice(cut));
  return m && !path.includes("*") ? `${path.slice(0, cut)}${m[1]}*${m[2]}${m[3]}` : "";
};
interface Door { id: string; token: string; path: string; key: string[] }
export const TONE = { loaded: "ok", unchanged: "", held: "warn", failed: "bad" } as const;

/** Owners connect a database table or a file on the web. Rendered for owners only; the API enforces it too. */
export function SourcesPanel({ ws }: { ws: string }) {
  const state = useApi<{ items: Source[]; tally: boolean; folder: string }>(`/workspaces/${ws}/sources`, [ws]);
  const [adding, setAdding] = useState(false);
  const [feeding, setFeeding] = useState<Source | null>(null);
  const [checking, setChecking] = useState<Source | null>(null);
  const [reading, setReading] = useState<Source | null>(null);
  const [door, setDoor] = useState<Door | null>(null);
  const { run, busy } = useAction();
  const pull = (s: Source, accept: boolean) => run(() => post(`/workspaces/${ws}/sources/${s.id}/pull`, { accept_changes: accept }), "Pull started. Refresh in a few seconds to see the result.").then(state.reload);
  return (
    <div className="panel" data-testid="sources">
      <div className="panel-head">
        <div><h2>Scheduled pulls</h2><p className="small muted">Read a database table, a Google Sheet, a file on the web or in a storage bucket, a file that comes by email, or the web API of another system on a schedule, or let another system send its rows. Each pull replaces the one before it.</p></div>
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
                  <td className="mono xs">{s.config.kind === "push" ? <span className="small" style={{ fontFamily: "inherit" }}>Sent by another system. {s.sent?.last_at ? `${num(s.sent.rows)} ${s.sent.rows === 1 ? "row" : "rows"} now, last sent ${stamp(s.sent.last_at)}` : "Nothing has come yet"}</span> : s.config.kind === "postgres" ? `${s.config.host} ${s.config.schema}.${s.config.table}` : s.config.kind === "mysql" ? `${s.config.host} ${s.config.table}` : s.config.kind === "bucket" ? `${s.config.bucket}/${s.config.path}` : s.config.kind === "mail" ? `Mail from ${s.config.sender}: ${s.config.path}` : s.config.kind === "sftp" ? `${s.config.host}: ${s.config.path}` : s.config.kind === "folder" ? `Folder: ${s.config.path}` : s.config.kind === "tally" ? `Tally, ${s.config.company}: ${TALLY.find(([v]) => v === s.config.what)?.[1].toLowerCase()}` : new URL(s.config.url ?? "https://x").hostname}</td>
                  <td><select className="input" aria-label={`Schedule of ${s.name}`} value={s.every ?? ""} disabled={busy} onChange={(e) => run(() => patch(`/workspaces/${ws}/sources/${s.id}`, { every: e.target.value || null }), "Schedule saved").then(state.reload)}>{(s.config.kind === "push" ? SENT : s.config.kind === "folder" ? COMES : EVERY).map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select>
                    {s.stopped && <div className="xs" style={{ color: "var(--bad)" }}>Stopped after 5 failures in a row</div>}</td>
                  <td className="small">{last ? <><Badge tone={TONE[last.status]}>{last.status}</Badge> {last.rows != null && `${num(last.rows)} ${last.rows === 1 ? "row" : "rows"}, `}<span className="muted">{stamp(last.started_at)}</span>{last.message && <div>{last.message}{last.status === "held" && ". The earlier data is still in use."}</div>}</> : s.config.kind === "push" ? "Waiting for the first rows" : "Waiting for the first pull"}</td>
                  <td><span className="row">
                    {last?.status === "held" && last.rows !== 0 && <button className="btn sm" disabled={busy} onClick={() => pull(s, true)}>Load it anyway</button>}
                    <button className="btn sm" disabled={busy} onClick={() => pull(s, false)}><RefreshCw size={13} /> {s.config.kind === "push" ? "Load now" : "Pull now"}</button>
                    {s.config.kind === "push" && <button className="btn sm" disabled={busy} onClick={() => run(() => post<Door>(`/workspaces/${ws}/sources/${s.id}/token`), "New token made. The old one has stopped working.").then((r) => { if (r) setDoor({ ...r, key: s.config.key ?? [] }); })}>New token</button>}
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
      {adding && <Add ws={ws} tally={!!state.data?.tally} folder={state.data?.folder ?? ""} onClose={() => setAdding(false)} onSaved={(d) => { setAdding(false); if (d) setDoor(d); state.reload(); }} />}
      {door && <HowToSend door={door} onClose={() => { setDoor(null); state.reload(); }} />}
    </div>
  );
}

/** The only time that the token can be read, with an example that works as it is. */
function HowToSend({ door, onClose }: { door: Door; onClose: () => void }) {
  const url = `${location.origin}${door.path}`;
  const row = { ...(door.key.includes("amount") ? {} : { amount: 100 }), ...Object.fromEntries(door.key.map((k, i) => [k, i === 0 ? "A1" : "1"])) };
  const example = `curl ${url} \\\n  -H "Authorization: Bearer ${door.token}" \\\n  -H "Content-Type: application/json" \\\n  -d '${JSON.stringify({ rows: [row] }).replace(/'/g, "'\\''")}'`;
  return (
    <Modal title="How the other system sends rows" wide onClose={onClose} footer={<button className="btn primary" onClick={onClose}>Done</button>}>
      <p className="note-box">Copy the token now. It is not shown again. Whoever has it can add, change and remove rows of this table, and nothing else.</p>
      <Field label="Address"><input className="input mono xs" readOnly value={url} /></Field>
      <Field label="Token"><input className="input mono xs" readOnly value={door.token} data-testid="push-token" onFocus={(e) => e.target.select()} /></Field>
      <p className="small">An example that sends one row:</p>
      <pre className="code small" style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }} data-testid="push-example">{example}</pre>
      <ul className="small muted" style={{ paddingLeft: 18 }}>
        <li>A row with the same {door.key.join(" and ")} replaces the one before it, so sending twice does no harm.</li>
        <li><code>{`"remove": ${JSON.stringify([door.key.length > 1 ? Object.fromEntries(door.key.map((k, i) => [k, i === 0 ? "A1" : "1"])) : "A1"])}`}</code> takes rows out. <code>"whole": true</code> says that these rows are the entire table.</li>
        <li>If one row is wrong, nothing of that request is kept, and the answer says which row it was.</li>
      </ul>
    </Modal>
  );
}

function Add({ ws, tally, folder, onClose, onSaved }: { ws: string; tally: boolean; folder: string; onClose: () => void; onSaved: (door?: Door) => void }) {
  const [f, setF] = useState({ kind: "web", url: "", host: "", port: "5432", database: "", user: "", ca: "", secret: "", at: "", name: "", every: "day", rows: "", secret_in: "bearer", secret_name: "", pages: "one", next: "", param: "", region: "", bucket: "", path: "", sender: "", subject: "", box: "INBOX", all: false, company: "", what: "sales", since: yearStart(), print: "", by: "password" });
  const [seen, setSeen] = useState<Seen | null>(null);
  const [tables, setTables] = useState<{ schema: string; table: string }[]>([]);
  const [skip, setSkip] = useState<string[]>([]);
  const { run, busy } = useAction();
  const api = f.kind === "api", store = f.kind === "bucket", drop = f.kind === "folder", mail = f.kind === "mail", sftp = f.kind === "sftp", web = f.kind === "web" || api || store || drop || mail || sftp, push = f.kind === "push", books = f.kind === "tally";
  const [companies, setCompanies] = useState<string[]>([]);
  const [names, setNames] = useState<string[] | null>(null);
  const [prints, setPrints] = useState<{ kind: string; fingerprint: string }[]>([]);
  const later = wider(f.path);
  const [, , where, param] = PAGES.find(([v]) => v === f.pages)!;
  const keyName = KEYS.find(([v]) => v === f.secret_in)![2];
  const unsaid = api && ((keyName && !f.secret_name.trim()) || (where && !f.next.trim()) || (param && !f.param.trim()));
  const [keys, setKeys] = useState("");
  const key = keys.split(",").map((k) => k.trim()).filter(Boolean);
  const every = f.all && (mail || f.path.includes("*"));
  const open = () => run(() => post<Door>(`/workspaces/${ws}/sources/push`, { name: f.name, key, every: f.every || null }), "Table added. It waits for the first rows.")
    .then((r) => { if (r) onSaved({ ...r, key }); });
  /** Any change to the connection makes the last check out of date, and also the one that is still on its way. */
  const turn = useRef(0);
  const set = (c: Partial<typeof f>) => { turn.current += 1; setF({ ...f, ...c, ...("at" in c ? {} : { at: "" }) }); setSeen(null); setSkip([]); if (!("at" in c)) setTables([]); };
  const keyed = (v: string) => { turn.current += 1; setKeys(v); setSeen(null); };
  /** Another server has another key. */
  const moved = (c: Partial<typeof f>) => { set({ ...c, print: "" }); setPrints([]); };
  const config = (at: string, columns: string[]) => {
    const [schema, table] = at ? JSON.parse(at) as [string, string] : ["public", ""];
    if (api) return { kind: "api", url: f.url, rows: f.rows.trim(), secret_in: f.secret_in, secret_name: keyName ? f.secret_name.trim() : "", pages: f.pages, next: where ? f.next.trim() : "", param: param ? f.param.trim() : "" };
    if (store) return { kind: "bucket", url: f.url, region: f.region.trim(), bucket: f.bucket.trim(), path: f.path.trim(), user: f.user.trim(), every_file: every, key: every ? key : [] };
    if (mail) return { kind: "mail", host: f.host.trim(), user: f.user.trim(), folder: f.box.trim(), sender: f.sender.trim(), subject: f.subject.trim(), path: f.path.trim(), every_file: every, key: every ? key : [] };
    if (sftp) return { kind: "sftp", host: f.host.trim(), port: Number(f.port), user: f.user.trim(), host_key: f.print, path: f.path.trim(), every_file: every, key: every ? key : [] };
    if (drop) return { kind: "folder", path: f.path.trim(), every_file: every, key: every ? key : [] };
    if (books) return { kind: "tally", port: Number(f.port), company: f.company, what: f.what, since: f.since };
    if (f.kind === "mysql") return { kind: "mysql", host: f.host, port: Number(f.port), database: f.database, user: f.user, table, columns, ca_certificate: f.ca };
    return web ? { kind: "web", url: f.url } : { kind: "postgres", host: f.host, port: Number(f.port), database: f.database, user: f.user, schema, table, columns, ca_certificate: f.ca };
  };
  const look = (at: string) => { const asked = turn.current; return run(() => post<Seen>(`/workspaces/${ws}/sources/look`, { config: config(at, []), secret: sftp && !f.print ? "" : f.secret }).catch((e) => { if (asked === turn.current) throw e; return null; })).then((r) => {
    if (asked !== turn.current) return;
    if (r?.host_keys) setPrints(r.host_keys); else if (r?.companies) setCompanies(r.companies); else if (r?.tables) setTables(r.tables); else if (r) setSeen(r);
  }); };
  const list = () => { run(() => post<Seen>(`/workspaces/${ws}/sources/look`, { config: { kind: "folder" } })).then((r) => { if (r?.names) setNames(r.names); }); };
  const save = () => run(() => post(`/workspaces/${ws}/sources`, {
    name: f.name, every: f.every || null, secret: f.secret,
    config: config(f.at, skip.length ? (seen?.columns ?? []).filter((c) => !skip.includes(c)) : []),
  }), "Source added. The first pull starts now.").then((r) => { if (r) onSaved(); });
  return (
    <Modal title="Add source" wide onClose={onClose} footer={<>
      <button className="btn" onClick={onClose}>Cancel</button>
      {!push && <button className="btn" disabled={busy || (books ? !f.port || !f.since : drop ? !f.path.trim() || (every && key.length > 3) : sftp ? !f.host.trim() || !f.port || !f.user.trim() || !f.path.trim() || (!!f.print && !f.secret.trim()) || (prints.length > 0 && !f.print) || (every && key.length > 3) : mail ? !f.host.trim() || !f.user.trim() || !f.secret || !f.box.trim() || !f.sender.includes("@") || !f.path.trim() || (every && key.length > 3) : web ? f.url.length < 9 || !!unsaid || (store && (!f.bucket.trim() || !f.path.trim() || !f.user.trim() || !f.secret || (every && key.length > 3))) : !f.host || !f.database || !f.user)} onClick={() => look(f.at)}>Check</button>}
      {push ? <button className="btn primary" disabled={busy || !f.name || key.length === 0 || key.length > 3} onClick={open}>Save</button> :
      <button className="btn primary" disabled={busy || !seen || !f.name || seen.columns?.length === skip.length} onClick={save}>Save</button>}
    </>}>
      <Field label="Where the data is"><select className="input" value={f.kind} onChange={(e) => { if (e.target.value === "folder") list(); moved({ kind: e.target.value, secret: "", path: "", all: false, every: ["push", "folder"].includes(e.target.value) ? "arrival" : "day", port: e.target.value === "tally" ? "9000" : e.target.value === "mysql" ? "3306" : e.target.value === "sftp" ? "22" : "5432" }); }}>{folder && <option value="folder">Files in a folder on this computer</option>}{tally && <option value="tally">Tally on this computer</option>}<option value="web">Google Sheet or file on the web</option><option value="bucket">File in a storage bucket (Amazon S3, Cloudflare R2 and others)</option><option value="mail">File that arrives by email</option><option value="sftp">File on an SFTP server</option><option value="api">Web API of another system (JSON)</option><option value="postgres">PostgreSQL database</option><option value="mysql">MySQL or MariaDB database</option><option value="push">Another system sends the rows</option></select></Field>
      {push ? <>
        <p className="small muted">For a system that can call a web address, such as a shop, a form or your own program. You get an address and a token for it.</p>
        <div className="grid-2"><Field label="What the rows are, such as Orders"><input className="input" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
          <Field label="Loaded"><select className="input" value={f.every} onChange={(e) => setF({ ...f, every: e.target.value })}>{SENT.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></Field></div>
        <Field label="The column that is different for every row, such as order_id. If it takes two or three together, put commas between them"><input className="input" value={keys} onChange={(e) => setKeys(e.target.value)} /></Field>
      </> : books ? <>
        <p className="small muted">TallyPrime has to be open on this computer with your company in it, now and at each pull. DataGram only reads, and nothing in Tally changes.</p>
        <p className="note-box">In Tally: F1 (Help), Settings, Advanced Configuration. Let TallyPrime act as a Server (or Both), and use the port that it shows.</p>
        <div className="grid-2">
          <Field label="Port"><input className="input" inputMode="numeric" value={f.port} onChange={(e) => { set({ port: e.target.value, company: "" }); setCompanies([]); }} /></Field>
          {companies.length > 0 && <Field label="Company"><select className="input" value={f.company} onChange={(e) => set({ company: e.target.value })}><option value="">Choose one</option>{companies.map((c) => <option key={c} value={c}>{c}</option>)}</select></Field>}
          <Field label="What to read"><select className="input" value={f.what} onChange={(e) => set({ what: e.target.value })}>{TALLY.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></Field>
          {(f.what !== "ledgers" || !f.since) && <Field label="From this day on"><input className="input" type="date" value={f.since} onChange={(e) => set({ since: e.target.value })} /></Field>}
        </div>
        {!f.company && <p className="small muted">{companies.length ? "Choose the company, then check again to see some rows." : "Check finds the companies that are open."}</p>}
      </> : api ? <>
        <p className="small muted">For a shop, a CRM or a payment service that answers with rows as JSON. Its documentation says how.</p>
        <Field label="Address that lists the rows"><input className="input" type="url" placeholder="https://api.example.com/v1/orders" value={f.url} onChange={(e) => set({ url: e.target.value })} /></Field>
        <div className="grid-2">
          <Field label="Key, if it needs one"><input className="input" type="password" autoComplete="off" value={f.secret} onChange={(e) => set({ secret: e.target.value })} /></Field>
          <Field label="How the key is sent"><select className="input" value={f.secret_in} onChange={(e) => set({ secret_in: e.target.value })}>{KEYS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></Field>
          {keyName && <Field label={keyName}><input className="input" value={f.secret_name} onChange={(e) => set({ secret_name: e.target.value })} /></Field>}
          <Field label="How the next page is asked for"><select className="input" value={f.pages} onChange={(e) => set({ pages: e.target.value })}>{PAGES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></Field>
          {where && <Field label={where}><input className="input" value={f.next} onChange={(e) => set({ next: e.target.value })} /></Field>}
          {param && <Field label={param}><input className="input" value={f.param} onChange={(e) => set({ param: e.target.value })} /></Field>}
          <Field label="Where the rows are, such as data.items. Empty finds them"><input className="input" value={f.rows} onChange={(e) => set({ rows: e.target.value })} /></Field>
        </div>
        <p className="note-box">Do not type the key into the address: it is kept encrypted only in its own field. Use a key that can only read, if the system has one.</p>
      </> : store ? <>
        <p className="small muted">For a system that leaves an export in a bucket, often under a new name every night. Each pull reads the newest file that fits the path, or all of them.</p>
        <div className="grid-2">
          <Field label="Address of the store, without the bucket"><input className="input" type="url" placeholder="https://s3.ap-south-1.amazonaws.com" value={f.url} onChange={(e) => set({ url: e.target.value })} /></Field>
          <Field label="Bucket"><input className="input" value={f.bucket} onChange={(e) => set({ bucket: e.target.value })} /></Field>
          <Field label="Path of the file. A * stands for the part that changes"><input className="input" placeholder="exports/orders-*.csv" value={f.path} onChange={(e) => set({ path: e.target.value })} /></Field>
          <Field label="Region, only if the address does not say it"><input className="input" value={f.region} onChange={(e) => set({ region: e.target.value })} /></Field>
          <Field label="Access key ID"><input className="input" autoComplete="off" value={f.user} onChange={(e) => set({ user: e.target.value })} /></Field>
          <Field label="Secret key"><input className="input" type="password" autoComplete="new-password" value={f.secret} onChange={(e) => set({ secret: e.target.value })} /></Field>
          {f.path.includes("*") && <Field label="Which files are read"><select className="input" value={f.all ? "all" : "newest"} onChange={(e) => set({ all: e.target.value === "all" })}><option value="newest">The newest, which holds all rows</option><option value="all">Every file, as each holds only some rows</option></select></Field>}
          {every && <Field label="Columns that tell rows apart, with commas (optional)"><input className="input" placeholder="order_id" value={keys} onChange={(e) => keyed(e.target.value)} /></Field>}
        </div>
        {every && <p className="small muted">With these columns, a row in a later file replaces the earlier one. Without them every row is kept.</p>}
        <p className="note-box">Use a key that can only read this bucket. It needs to list the files only if the path has a *.</p>
      </> : mail ? <>
        <p className="small muted">For a report that a shop, a bank or a branch sends as an attachment. Each pull reads the file of the newest mail from that sender, or of every one. Nothing changes in the mailbox, and no mail is marked as read.</p>
        <div className="grid-2">
          <Field label="Mail server (IMAP)"><input className="input" placeholder="imap.gmail.com" value={f.host} onChange={(e) => set({ host: e.target.value })} /></Field>
          <Field label="Folder"><input className="input" value={f.box} onChange={(e) => set({ box: e.target.value })} /></Field>
          <Field label="User, mostly the email address"><input className="input" autoComplete="off" value={f.user} onChange={(e) => set({ user: e.target.value })} /></Field>
          <Field label="App password"><input className="input" type="password" autoComplete="new-password" value={f.secret} onChange={(e) => set({ secret: e.target.value })} /></Field>
          <Field label="Sent by. @shop.com stands for anybody there"><input className="input" placeholder="reports@shop.com" value={f.sender} onChange={(e) => set({ sender: e.target.value })} /></Field>
          <Field label="Words in the subject (optional)"><input className="input" value={f.subject} onChange={(e) => set({ subject: e.target.value })} /></Field>
          <Field label="Name of the file. A * stands for the part that changes"><input className="input" placeholder="orders-*.csv" value={f.path} onChange={(e) => set({ path: e.target.value })} /></Field>
          <Field label="Which files are read"><select className="input" value={f.all ? "all" : "newest"} onChange={(e) => set({ all: e.target.value === "all" })}><option value="newest">The newest, which holds all rows</option><option value="all">Every file, as each holds only some rows</option></select></Field>
          {every && <Field label="Columns that tell rows apart, with commas (optional)"><input className="input" placeholder="order_id" value={keys} onChange={(e) => keyed(e.target.value)} /></Field>}
        </div>
        {every && <p className="small muted">With these columns, a row in a later file replaces the earlier one. Without them every row is kept. The rows of a mail that is deleted go too.</p>}
        <p className="note-box">A sender can be forged. Use a mailbox that only receives such reports, and do not use your own: the app password opens all of it. Gmail gives app passwords to accounts with 2-Step Verification.</p>
      </> : sftp ? <>
        <p className="small muted">For a bank, a courier or an older system that leaves files on an SFTP server. Each pull reads the newest file that fits the path, or all of them. Nothing on the server changes.</p>
        <div className="grid-2">
          <Field label="Server"><input className="input" placeholder="sftp.example.com" value={f.host} onChange={(e) => moved({ host: e.target.value })} /></Field>
          <Field label="Port"><input className="input" inputMode="numeric" value={f.port} onChange={(e) => moved({ port: e.target.value })} /></Field>
          <Field label="User"><input className="input" autoComplete="off" value={f.user} onChange={(e) => set({ user: e.target.value })} /></Field>
          <Field label="Path of the file. A * stands for the part that changes"><input className="input" placeholder="out/orders-*.csv" value={f.path} onChange={(e) => set({ path: e.target.value })} /></Field>
          {f.path.includes("*") && <Field label="Which files are read"><select className="input" value={f.all ? "all" : "newest"} onChange={(e) => set({ all: e.target.value === "all" })}><option value="newest">The newest, which holds all rows</option><option value="all">Every file, as each holds only some rows</option></select></Field>}
          {every && <Field label="Columns that tell rows apart, with commas (optional)"><input className="input" placeholder="order_id" value={keys} onChange={(e) => keyed(e.target.value)} /></Field>}
        </div>
        {every && <p className="small muted">With these columns, a row in a later file replaces the earlier one. Without them every row is kept. The rows of a file that is deleted there go too.</p>}
        {f.print ? <>
          <p className="small" data-testid="sftp-confirmed">Confirmed server: <code style={{ overflowWrap: "anywhere" }}>{f.print}</code> <button className="btn sm" onClick={() => set({ print: "" })}>Change</button></p>
          <Field label="Sign in with"><select className="input" value={f.by} onChange={(e) => set({ by: e.target.value, secret: "" })}><option value="password">A password</option><option value="key">A private key</option></select></Field>
          {f.by === "key" ? <Field label="Private key, all of it from BEGIN to END"><textarea className="input mono xs" rows={4} autoComplete="off" spellCheck={false} value={f.secret} onChange={(e) => set({ secret: e.target.value })} /></Field>
            : <Field label="Password"><input className="input" type="password" autoComplete="new-password" value={f.secret} onChange={(e) => set({ secret: e.target.value })} /></Field>}
          <p className="note-box">Use a login that can only read this folder. A private key has to be one without a password of its own.</p>
        </> : prints.length > 0 ? <div className="note-box" data-testid="sftp-keys">
          <strong>Is this the right server?</strong> Whoever runs it can tell you its fingerprint. Choose the one that is exactly the same. If none is, stop here.
          {prints.map((p) => <p key={p.fingerprint} className="small"><code style={{ overflowWrap: "anywhere" }}>{p.fingerprint}</code> <span className="muted">{p.kind}</span> <button className="btn sm" onClick={() => set({ print: p.fingerprint })}>This is it</button></p>)}
        </div> : <p className="small muted">Check first shows the fingerprint of the server. You give the password after you have compared it.</p>}
      </> : drop ? <>
        <p className="small muted">Another program, or you, leaves files in <code style={{ overflowWrap: "anywhere" }}>{folder}</code> on the computer that DataGram runs on. DataGram only reads them: it changes and deletes nothing there.</p>
        {names && (names.length > 0
          ? <Field label="A file of the folder, the newest first"><select className="input" value={names.includes(f.path) ? f.path : ""} onChange={(e) => set({ path: e.target.value, all: false })}><option value="">Choose one</option>{names.map((n) => <option key={n} value={n}>{n}</option>)}</select></Field>
          : <p className="note-box">There is no CSV, JSON, Excel or Parquet file in it yet. Put one there, then <button className="btn sm" disabled={busy} onClick={list}>look again</button></p>)}
        <div className="grid-2">
          <Field label="Name of the file. A * stands for the part that changes"><input className="input" placeholder="orders-*.csv" value={f.path} onChange={(e) => set({ path: e.target.value })} /></Field>
          {f.path.includes("*") && <Field label="Which files are read"><select className="input" value={f.all ? "all" : "newest"} onChange={(e) => set({ all: e.target.value === "all" })}><option value="newest">The newest, which holds all rows</option><option value="all">Every file, as each holds only some rows</option></select></Field>}
          {every && <Field label="Columns that tell rows apart, with commas (optional)"><input className="input" placeholder="order_id" value={keys} onChange={(e) => keyed(e.target.value)} /></Field>}
        </div>
        {later && <p className="small muted">Does the next file have another date or number in its name? <button className="btn sm" onClick={() => set({ path: later })}>Use {later}</button></p>}
        {every && <p className="small muted">With these columns, a row in a later file replaces the earlier one. Without them every row is kept. The rows of a file that is taken out of the folder go too.</p>}
      </> : web ? <>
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
        {tables.length > 0 && <Field label="Table or view"><select className="input" value={f.at} onChange={(e) => { set({ at: e.target.value }); if (e.target.value) look(e.target.value); }}><option value="">Choose one</option>{tables.map((t) => <option key={`${t.schema}.${t.table}`} value={JSON.stringify([t.schema, t.table])}>{f.kind === "mysql" ? "" : `${t.schema}.`}{t.table}</option>)}</select></Field>}
      </>}
      {seen?.pages && <p className="small" data-testid="api-pages">Found {num(seen.pages.first)} {seen.pages.first === 1 ? "row" : "rows"} {seen.pages.rows_at ? <>at <code>{seen.pages.rows_at}</code></> : "in the answer"}{f.pages === "one" ? ". If the system has more than these, say how the next page is asked for." : seen.pages.second ? `, and ${num(seen.pages.second)} on the second page. A pull reads all pages.` : ". There is no second page."}</p>}
      {seen?.file && <p className="small" data-testid="bucket-file">{every ? <>{num(seen.files ?? 1)} {seen.files === 1 ? "file fits" : "files fit"}. The newest is <code>{seen.file}</code>.</> : <>This is <code>{seen.file}</code>{(mail || f.path.includes("*")) && ", the newest file that fits"}.</>}</p>}
      {seen?.columns && <>
        <div className="table-wrap"><table className="data" data-testid="source-preview">
          <thead><tr>{seen.columns.map((c) => <th key={c}>{web || books ? c : <label className="check"><input type="checkbox" checked={!skip.includes(c)} onChange={(e) => setSkip(e.target.checked ? skip.filter((x) => x !== c) : [...skip, c])} /> {c}</label>}</th>)}</tr></thead>
          <tbody>{seen.rows?.length === 0 && <tr><td colSpan={seen.columns.length}>Nothing found. An empty table cannot be loaded.</td></tr>}{seen.rows?.map((r, i) => <tr key={i}>{r.map((v, j) => <td key={j} className={skip.includes(seen.columns![j]) ? "faint" : ""}>{v}</td>)}</tr>)}</tbody>
        </table></div>
        <div className="grid-2"><Field label="What the rows are, such as Invoices"><input className="input" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
          <Field label="Schedule"><select className="input" value={f.every} onChange={(e) => setF({ ...f, every: e.target.value })}>{(drop ? COMES : EVERY).map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></Field></div>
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
