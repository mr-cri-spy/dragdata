import { useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { Combine, Plus, RefreshCw, Trash2 } from "lucide-react";
import { del, draftOf, patch, post, put } from "../api";
import { num, show, stamp } from "../format";
import { useOnEvents } from "../state";
import { after, EMPTY, OPS, ready, rows, said, StepFields, toDraft, toStep, type Draft, type InCode, type Note, type Step } from "./reading";
import { ChecksBadge, ChecksEditor, type ChecksOf } from "./checks";
import { CashFlowFeed, TONE, type Feed, type Run } from "./sources";
import { Async, Badge, Empty, Field, Modal, useAction, useApi } from "./ui";

interface Ref { file: string; part: string }
type How = "count" | "sum" | "average" | "smallest" | "largest" | "different";
interface Total { column: string; how: How; of: string }
interface Join { op: "join"; table: Ref; on: { left: string; right: string; nearly?: boolean }[]; how?: string; keep: "all" | "matched" | "unmatched"; take: string[]; prefix: string; several: boolean }
interface Append { op: "append"; table: Ref }
interface Group { op: "group"; by: string[]; totals: Total[] }
interface Coded { op: "code"; code: string; tables: Ref[] }
interface Config { kind: "tables"; table: Ref; steps: (Step | Join | Append | Group | Coded)[] }
interface Table extends Ref { name: string; rows: number; columns: { name: string; kind: string }[] }
interface Made { id: string; name: string; config: Config; every: string | null; stopped: boolean; cashflow: Feed | null; checks: ChecksOf | null; runs: Run[] }
interface Seen {
  before: number; after: number; hidden: string[]; columns: { name: string; kind: string }[]; rows: string[][];
  steps: (Note & { rows: number; matched?: number; unmatched?: number; several?: number; near?: number; open?: number; pairs?: [string, string][]; added?: number; groups?: number; made?: number; unused?: number; columns?: string[] })[];
}
type InDraftTable = Pick<Made, "id" | "name" | "config" | "every"> & { drafted: "saved" | "follows" | null };
type Item = { id: number } & ({ is: "clean"; d: Draft } | { is: "join"; s: Join } | { is: "append"; s: Append } | { is: "group"; s: Group } | { is: "code"; s: Coded; gives?: string[] });

const EVERY: [string, string][] = [["change", "When a table changes"], ["hour", "Every hour"], ["day", "Every day"], ["week", "Every week"], ["", "Only by hand"]];
const HOW: [How, string][] = [["sum", "Sum of"], ["count", "Number of"], ["average", "Average of"], ["smallest", "Smallest"], ["largest", "Largest"], ["different", "Different values of"]];
const START = `def settle(invoices: rows, payments: rows) -> rows:
    """Pays each invoice from its payments."""
    of = {}
    for p in payments:
        of[key(p.invoice_id)] = of.get(key(p.invoice_id), []) + [p]
    out = []
    for i in invoices:
        mine = of.get(key(i.invoice_id), [])
        paid = sum([p.amount for p in mine])
        out.append(copy_row(i, mine, paid=paid, open=i.amount - paid))
    return out
`;
/** Which columns code gives is known once it was tried. Until then, those that it seems to write. */
const guessed = (s: Coded, now: string[]) =>
  [...new Set([...(s.code.includes("copy_row(") ? now : []), ...[...s.code.matchAll(/[(,]\s*(\w+)=(?!=)|"([^"\n]+)"\s*:/g)].map((m) => m[1] ?? m[2])])];
const inputsOf = (text: string) => (/def\s+\w+\s*\(([^)]*)\)/.exec(text)?.[1] ?? "").split(",").map((x) => x.split(":")[0].trim()).filter(Boolean);
const NONE: Ref = { file: "", part: "" };
/** The sheet is named only where it says more than the file does. */
const label = (r: Ref) => (r.part && !r.file.startsWith(`${r.part}.`) ? `${r.file}, ${r.part}` : r.file);
const code = (r: Ref) => (r.file ? JSON.stringify([r.file, r.part]) : "");
const madeFrom = (c: Config) => <>{[...new Set([c.table, ...c.steps.flatMap((x) => ("table" in x ? [x.table] : "tables" in x ? x.tables : []))].map(label))].join(", ")}<div className="xs muted">{c.steps.length} {c.steps.length === 1 ? "step" : "steps"}</div></>;
const same = (a: Ref, b: Ref) => a.file === b.file && a.part === b.part;

/** In a draft: how the tables are made there. Their rows, checks and feeds are live, so nothing else can be changed here. */
function InDraft({ made, onEdit }: { made: InDraftTable[]; onEdit: (s: Made) => void }) {
  if (!made.length) return <Empty title="No combined tables yet" />;
  return (
    <div className="table-wrap"><table className="data">
      <thead><tr><th>Name</th><th>Made from</th><th>Made again</th><th>In the draft</th><th /></tr></thead>
      <tbody>{made.map((s) => (
        <tr key={s.id}>
          <td style={{ fontWeight: 500 }}>{s.name}</td><td className="small">{madeFrom(s.config)}</td><td className="small">{EVERY.find(([v]) => v === (s.every ?? ""))?.[1]}</td>
          <td className="small">{s.drafted === "saved" ? <Badge tone="info">Changed</Badge> : s.drafted ? "Follows from a change" : <span className="muted">As it is now</span>}</td>
          <td><button className="btn sm" onClick={() => onEdit({ ...s, stopped: false, cashflow: null, checks: null, runs: [] })}>Edit</button></td>
        </tr>))}</tbody>
    </table></div>
  );
}

/** Owners make a new table from tables that are already loaded. The API enforces the role too. */
export function CombinedPanel({ ws }: { ws: string }) {
  const state = useApi<{ items: Made[] }>(`/workspaces/${ws}/sources`, [ws]);
  const tables = useApi<{ tables: Table[]; functions: InCode[]; made: InDraftTable[] | null }>(`/workspaces/${ws}/combined`, [ws]);
  const draft = draftOf(ws);
  useOnEvents(() => { state.reload(); tables.reload(); }, 1500);
  const [editing, setEditing] = useState<Made | "new" | null>(null);
  const [feeding, setFeeding] = useState<Made | null>(null);
  const [checking, setChecking] = useState<Made | null>(null);
  const { run, busy } = useAction();
  const again = (s: Made, accept: boolean) => run(() => post(`/workspaces/${ws}/sources/${s.id}/pull`, { accept_changes: accept }), "Started. The result shows here in a few seconds.").then(state.reload);
  return (
    <div className="panel" data-testid="combined" style={{ marginBottom: 16 }}>
      <div className="panel-head">
        <div><h2>Combined tables</h2><p className="small muted">Join tables, stack them or work out totals without code, or write a step in code. Each row leads back to the rows it was made from.</p></div>
        <button className="btn primary" disabled={!tables.data?.tables.length} onClick={() => setEditing("new")}><Combine size={14} /> Combine tables</button>
      </div>
      {draft ? <Async state={tables}>{(d) => <InDraft made={d.made ?? []} onEdit={setEditing} />}</Async> : <Async state={state}>
        {(all) => { const items = all.items.filter((s) => s.config.kind === "tables"); return items.length === 0 ? <Empty title="No combined tables yet" /> : (
          <div className="table-wrap"><table className="data">
            <thead><tr><th>Name</th><th>Made from</th><th>Made again</th><th>Last result</th><th /></tr></thead>
            <tbody>{items.map((s) => {
              const last = s.runs[0];
              return (
                <tr key={s.id}>
                  <td style={{ fontWeight: 500 }}>{s.name}{s.cashflow && <div><Badge tone="ok">In CashFlow</Badge></div>}<ChecksBadge of={s.checks} /></td>
                  <td className="small">{madeFrom(s.config)}</td>
                  <td><select className="input" aria-label={`When ${s.name} is made again`} value={s.every ?? ""} disabled={busy} onChange={(e) => run(() => patch(`/workspaces/${ws}/sources/${s.id}`, { every: e.target.value || null }), "Saved").then(state.reload)}>{EVERY.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select>
                    {s.stopped && <div className="xs" style={{ color: "var(--bad)" }}>Stopped after 5 failures in a row</div>}</td>
                  <td className="small">{last ? <><Badge tone={TONE[last.status]}>{last.status}</Badge> {last.rows != null && `${rows(last.rows)}, `}<span className="muted">{stamp(last.started_at)}</span>{last.message && <div>{last.message}{last.status === "held" && ". The earlier data is still in use."}</div>}</> : "Being made"}</td>
                  <td><span className="row">
                    {last?.status === "held" && last.rows !== 0 && <button className="btn sm" disabled={busy} onClick={() => again(s, true)}>Load it anyway</button>}
                    <button className="btn sm" disabled={busy || !tables.data} onClick={() => setEditing(s)}>Edit</button>
                    <button className="btn sm" disabled={busy} onClick={() => again(s, false)}><RefreshCw size={13} /> Make now</button>
                    {s.runs.some((r) => r.rows) && <button className="btn sm" disabled={busy} onClick={() => setFeeding(s)}>CashFlow</button>}
                    {s.runs.some((r) => r.rows) && <button className="btn sm" disabled={busy} onClick={() => setChecking(s)}>Checks</button>}
                    <button className="btn sm ghost icon" aria-label={`Delete ${s.name}`} disabled={busy} onClick={() => run(() => del(`/workspaces/${ws}/sources/${s.id}`), "Deleted. The rows it made stay until you delete its file.").then(state.reload)}><Trash2 size={13} /></button>
                  </span></td>
                </tr>
              );
            })}</tbody>
          </table></div>
        ); }}
      </Async>}
      {editing && tables.data && <Editor ws={ws} made={editing === "new" ? null : editing} tables={tables.data.tables} functions={tables.data.functions} onClose={() => setEditing(null)} onSaved={() => { setEditing(null); state.reload(); tables.reload(); }} />}
      {feeding && <CashFlowFeed ws={ws} source={feeding} onClose={() => setFeeding(null)} onSaved={() => { setFeeding(null); state.reload(); }} />}
      {checking && <ChecksEditor ws={ws} source={checking} onClose={() => setChecking(null)} onSaved={() => { setChecking(null); state.reload(); }} />}
    </div>
  );
}

const toItem = (s: Config["steps"][number], id: number): Item =>
  s.op === "join" ? { id, is: "join", s } : s.op === "append" ? { id, is: "append", s } : s.op === "group" ? { id, is: "group", s } : s.op === "code" ? { id, is: "code", s } : { id, is: "clean", d: toDraft(s, id) };
const toBody = (x: Item): Config["steps"][number] => {
  if (x.is === "clean") return toStep(x.d);
  if (x.is !== "join") return x.s;
  return x.s.keep === "unmatched" ? { ...x.s, take: [], several: false, how: "" } : { ...x.s, how: x.s.how?.trim() ?? "" };
};
const complete = (x: Item) =>
  x.is === "clean" ? ready(x.d)
    : x.is === "append" ? !!x.s.table.file
      : x.is === "code" ? !!x.s.code.trim() && x.s.tables.every((t) => t.file)
      : x.is === "group" ? x.s.totals.length > 0 && x.s.totals.every((t) => t.column.trim() && (t.how === "count" || t.of))
        : !!x.s.table.file && x.s.on.every((o) => o.left && o.right) && (x.s.keep !== "all" || x.s.take.length > 0);
const note = (x: Item, n: Seen["steps"][number]) =>
  n.matched !== undefined ? `${rows(n.matched)} matched, ${num(n.unmatched)} did not${n.several ? `, ${num(n.several)} met several rows` : ""}${n.near ? `, ${num(n.near)} by nearly the same name` : ""}${n.open ? `, ${num(n.open)} left open because several names fit` : ""}. ${rows(n.rows)} now`
    : n.added !== undefined ? `${rows(n.added)} added. ${rows(n.rows)} now`
      : n.made !== undefined ? `${rows(n.made)} made${n.unused ? `. ${rows(n.unused)} from before ${n.unused === 1 ? "is" : "are"} behind none of them` : ""}${n.unread ? `. ${num(n.unread)} cells could not be read` : ""}`
      : n.groups !== undefined ? `${rows(n.groups)} now${n.unread ? `. ${num(n.unread)} cells could not be read` : ""}`
        : x.is === "clean" && (x.d.op === "drop" || x.d.op === "rename") ? null : said(n);

function Editor({ ws, made, tables, functions, onClose, onSaved }: { ws: string; made: Made | null; tables: Table[]; functions: InCode[]; onClose: () => void; onSaved: () => void }) {
  const [name, setName] = useState(made?.name ?? "");
  const [every, setEvery] = useState(made ? made.every ?? "" : "change");
  const [table, setTable] = useState<Ref>(made?.config.table ?? NONE);
  const [items, setItems] = useState<Item[]>((made?.config.steps ?? []).map(toItem));
  const [next, setNext] = useState(items.length);
  const [seen, setSeen] = useState<Seen | null>(null);
  const { run, busy } = useAction();
  // Its own result cannot be one of the tables it is made from.
  const others = tables.filter((t) => !made || t.file !== `${made.name}.csv`);
  const columnsOf = (r: Ref) => others.find((t) => same(t, r))?.columns.map((c) => c.name) ?? [];
  // What code after a change gives has to be tried again, as it can hand on columns from before it.
  const change = (list: Item[]) => {
    const from = list.findIndex((x, i) => x !== items[i]);
    setItems(from < 0 ? list : list.map((x, i) => (i >= from && x.is === "code" ? { ...x, gives: undefined } : x)));
    setSeen(null);
  };
  const swap = (x: Item) => change(items.map((y) => (y.id === x.id ? x : y)));
  const config = (): Config => ({ kind: "tables", table, steps: items.map(toBody) });
  const base = `/workspaces/${ws}/combined`;
  const fits = /^[A-Za-z0-9][A-Za-z0-9 _-]*$/.test(name.trim());
  const save = () => run(
    () => (made ? put(`${base}/${made.id}`, { config: config(), every: every || null }) : post(base, { name: name.trim(), config: config(), every: every || null })),
    draftOf(ws) ? "Added to the draft. No row is loaded yet" : "Saved. The table is being made now.").then((r) => { if (r) onSaved(); });
  const fresh = (id: number, op: string, now: string[]): Item =>
    op === "join" ? { id, is: "join", s: { op, table: NONE, on: [{ left: "", right: "" }], keep: "all", take: [], prefix: "", several: false } }
      : op === "append" ? { id, is: "append", s: { op, table: NONE } }
        : op === "group" ? { id, is: "group", s: { op, by: now.slice(0, 1), totals: [{ column: "Rows", how: "count", of: "" }] } }
        : op === "code" ? { id, is: "code", s: { op, code: START, tables: [NONE] } }
          : { id, is: "clean", d: { id, op: op as Draft["op"], ...EMPTY } };
  let columns = columnsOf(table);
  const pickTable = (value: Ref, set: (r: Ref) => void, text: string) => (
    <Field label={text}><select className="input" value={code(value)} onChange={(e) => { const [file, part] = JSON.parse(e.target.value || '["",""]') as [string, string]; set({ file, part }); }}>
      <option value="">Choose one</option>
      {others.map((t) => <option key={code(t)} value={code(t)}>{label(t)} ({rows(t.rows)})</option>)}
      {value.file && !others.some((t) => same(t, value)) && <option value={code(value)}>{label(value)} (not there)</option>}
    </select></Field>);
  return (
    <Modal title={made ? `How ${made.name} is made` : "Combine tables"} wide onClose={onClose} footer={<>
      <button className="btn" onClick={onClose}>Cancel</button>
      <button className="btn" disabled={busy || !table.file || !items.length || !items.every(complete)} onClick={() => run(() => post<Seen>(`${base}/preview`, config())).then((r) => { if (r) { setItems((list) => list.map((x, i) => (x.is === "code" ? { ...x, gives: r.steps[i]?.columns } : x))); setSeen(r); } })}>Try it</button>
      <button className="btn primary" disabled={busy || !seen || !fits} onClick={save}>Save</button>
    </>}>
      <fieldset disabled={busy} style={{ border: 0, margin: 0, padding: 0, minWidth: 0, display: "contents" }}>
        {pickTable(table, (r) => { setTable(r); change(items.map((x) => ({ ...x }))); }, "Start with")}
        {items.map((x, i) => {
          const now = columns;
          if (x.is === "clean") columns = after(now, x.d);
          if (x.is === "join" && x.s.keep !== "unmatched") columns = [...now, ...x.s.take.map((c) => x.s.prefix + c), ...(x.s.how?.trim() ? [x.s.how.trim()] : [])];
          if (x.is === "append") columns = [...now, ...columnsOf(x.s.table).filter((c) => !now.some((n) => n.toLowerCase() === c.toLowerCase()))];
          if (x.is === "group") columns = [...x.s.by, ...x.s.totals.map((t) => t.column.trim()).filter(Boolean)];
          if (x.is === "code") columns = x.gives ?? guessed(x.s, now);
          const n = seen?.steps[i];
          const text = n && note(x, n);
          return (
            <div className="reading-step" key={x.id} data-testid="combine-step">
              <div className="row"><strong className="small">{i + 1}</strong>
                <select className="input" aria-label={`Step ${i + 1}`} value={x.is === "clean" ? x.d.op : x.is} onChange={(e) => swap(fresh(x.id, e.target.value, now))}>
                  <optgroup label="Combine"><option value="join">Join another table</option><option value="append">Add the rows of another table</option><option value="group">Work out totals</option><option value="code">Work through whole tables in code</option></optgroup>
                  <optgroup label="Clean">{OPS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</optgroup>
                </select>
                <button className="btn sm ghost icon" aria-label={`Remove step ${i + 1}`} onClick={() => change(items.filter((y) => y.id !== x.id))}><Trash2 size={13} /></button></div>
              {x.is === "clean" && <StepFields d={x.d} now={now} functions={functions} set={(c) => swap({ ...x, d: { ...x.d, ...c } })} />}
              {x.is === "append" && pickTable(x.s.table, (t) => swap({ ...x, s: { ...x.s, table: t } }), "Table. Columns with the same name are put together")}
              {x.is === "join" && <JoinFields s={x.s} now={now} there={columnsOf(x.s.table)} set={(c) => swap({ ...x, s: { ...x.s, ...c } })}
                table={pickTable(x.s.table, (t) => {
                  const there = columnsOf(t);
                  const shared = there.find((c) => now.some((y) => y.toLowerCase() === c.toLowerCase())) ?? "";
                  swap({ ...x, s: { ...x.s, table: t, how: "", on: [{ left: now.find((y) => y.toLowerCase() === shared.toLowerCase()) ?? "", right: shared }], take: there.filter((c) => c !== shared && !now.some((y) => y.toLowerCase() === c.toLowerCase())) } });
                }, "Table")} />}
              {x.is === "group" && <GroupFields s={x.s} now={now} set={(c) => swap({ ...x, s: { ...x.s, ...c } })} />}
              {x.is === "code" && <CodeFields s={x.s} now={now} functions={functions} set={(c) => swap({ id: x.id, is: "code", s: { ...x.s, ...c } })} there={x.s.tables.map(columnsOf)}
                pick={(k, text) => pickTable(x.s.tables[k], (t) => swap({ id: x.id, is: "code", s: { ...x.s, tables: x.s.tables.map((y, j) => (j === k ? t : y)) } }), text)} />}
              {text && <p className="small muted">{text}</p>}
              {!!n?.pairs?.length && <details open><summary className="small">Taken for the same{n.pairs.length === 50 && ", the first 50"}</summary>
                <table className="data"><thead><tr><th>Here</th><th>In the other table</th></tr></thead><tbody>{n.pairs.map(([a, b]) => <tr key={`${a}\n${b}`}><td>{a}</td><td>{b}</td></tr>)}</tbody></table></details>}
            </div>
          );
        })}
        <div><button className="btn sm" disabled={!table.file || items.length >= 30} onClick={() => { change([...items, fresh(next, items.length ? "keep" : "join", columns)]); setNext(next + 1); }}><Plus size={13} /> Add a step</button></div>
        {seen && <div data-testid="combine-result">
          <p className="small"><strong>{rows(seen.before)} at the start, {num(seen.after)} at the end.</strong>{seen.hidden.length > 0 && ` Hidden from some people, because it comes from something hidden: ${seen.hidden.join(", ")}.`}</p>
          <div className="table-wrap"><table className="data"><thead><tr>{seen.columns.map((c) => <th key={c.name}>{c.name}</th>)}</tr></thead>
            <tbody>{seen.rows.map((r, i) => <tr key={i}>{r.map((v, j) => <td key={j}>{v}</td>)}</tr>)}</tbody></table></div>
        </div>}
        <div className="grid-2">
          {!made && <Field label="What the rows are, such as Region totals"><input className="input" value={name} maxLength={80} onChange={(e) => setName(e.target.value)} /></Field>}
          <Field label="Make it again"><select className="input" value={every} onChange={(e) => setEvery(e.target.value)}>{EVERY.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></Field>
        </div>
        {name.trim() && !fits && <p className="small muted">Use letters, numbers, spaces, _ and - in the name.</p>}
      </fieldset>
    </Modal>
  );
}

function JoinFields({ s, now, there, table, set }: { s: Join; now: string[]; there: string[]; table: ReactNode; set: (c: Partial<Join>) => void }) {
  const choose = (value: string, list: string[], text: string, put: (v: string) => void) => (
    <select className="input" aria-label={text} value={value} onChange={(e) => put(e.target.value)}><option value="">Choose a column</option>{list.map((c) => <option key={c}>{c}</option>)}{value && !list.includes(value) && <option value={value}>{value} (not there)</option>}</select>);
  const on = (k: number, c: Partial<Join["on"][number]>) => set({ on: s.on.map((o, j) => (j === k ? { ...o, ...c } : o)) });
  return (
    <>
      {table}
      {s.table.file && <>
        <span className="small">Rows belong together when</span>
        {s.on.map((o, k) => (
          <div className="row" key={k}>
            {choose(o.left, now, `Column here ${k + 1}`, (v) => on(k, { left: v }))}
            <select className="input" style={{ width: "auto" }} aria-label={`How alike ${k + 1}`} value={o.nearly ? "nearly" : ""} disabled={!o.nearly && s.on.some((p) => p.nearly)}
              onChange={(e) => set({ on: s.on.map((p, j) => (j === k ? { ...p, nearly: !!e.target.value } : p)), ...(e.target.value ? {} : { how: "" }) })}><option value="">is</option><option value="nearly">is nearly</option></select>
            {choose(o.right, there, `Column there ${k + 1}`, (v) => on(k, { right: v }))}
            <button className="btn sm ghost icon" aria-label={`Remove match ${k + 1}`} disabled={s.on.length === 1} onClick={() => set({ on: s.on.filter((_, j) => j !== k), ...(o.nearly ? { how: "" } : {}) })}><Trash2 size={13} /></button>
          </div>))}
        <div><button className="btn sm ghost" disabled={s.on.length >= 5} onClick={() => set({ on: [...s.on, { left: "", right: "" }] })}><Plus size={13} /> And another column</button></div>
        {s.on.some((o) => o.nearly) && <>
          <p className="small muted">For names of people and businesses: ASHA TRADERS PVT LTD is nearly Asha Traders. The same name goes first. When several names fit, none is taken. <strong>Try it</strong> lists what was taken for the same. Check it, because a wrong one puts an amount on somebody else.</p>
          {s.keep !== "unmatched" && <Field label="Say in a column how each row was matched (optional)"><input className="input" value={s.how ?? ""} maxLength={120} placeholder="Matched by" onChange={(e) => set({ how: e.target.value })} /></Field>}
        </>}
        <Field label="Keep"><select className="input" value={s.keep} onChange={(e) => set({ keep: e.target.value as Join["keep"] })}>
          <option value="all">Every row, also without a match</option><option value="matched">Only rows with a match</option><option value="unmatched">Only rows without a match</option></select></Field>
        {s.keep !== "unmatched" && <>
          <fieldset className="choices"><legend className="small">Columns to bring in</legend>
            <div className="row wrap">{[...there, ...s.take.filter((c) => !there.includes(c))].map((c) => <label className="check" key={c}><input type="checkbox" checked={s.take.includes(c)} onChange={(e) => set({ take: e.target.checked ? [...s.take, c] : s.take.filter((y) => y !== c) })} /> {c}{!there.includes(c) && " (not there)"}</label>)}</div></fieldset>
          <Field label="Put this in front of their names, if they are already taken"><input className="input" value={s.prefix} maxLength={60} placeholder="Customer " onChange={(e) => set({ prefix: e.target.value })} /></Field>
          <label className="check small"><input type="checkbox" checked={s.several} onChange={(e) => set({ several: e.target.checked })} /> A row may match several rows. It is then repeated, so sums can count it more than once</label>
        </>}
      </>}
    </>
  );
}

/** How code writes a column, as by_name in combine.py. */
const written = (c: string) => (/^[A-Za-z_]\w*$/.test(c) ? c : JSON.stringify(c));

function CodeFields({ s, now, there, functions, pick, set }: { s: Coded; now: string[]; there: string[][]; functions: InCode[]; pick: (k: number, text: string) => ReactNode; set: (c: Partial<Coded>) => void }) {
  const inputs = inputsOf(s.code);
  const named = (k: number) => inputs[k] ?? `input ${k + 1}`;
  return (
    <>
      <Field label="Code"><textarea className="input mono" rows={14} maxLength={8000} spellCheck={false} value={s.code} onChange={(e) => set({ code: e.target.value })} /></Field>
      <p className="small muted">The first input, {named(0)}, is the rows as they are at this step: {now.map(written).join(", ") || "choose a table first"}.</p>
      {s.tables.map((_, k) => (
        <div key={k}>
          <div className="row">{pick(k, `Table for ${named(k + 1)}`)}<button className="btn sm ghost icon" aria-label={`Remove table ${k + 1}`} onClick={() => set({ tables: s.tables.filter((_, j) => j !== k) })}><Trash2 size={13} /></button></div>
          {there[k].length > 0 && <p className="small muted">{named(k + 1)} has {there[k].map(written).join(", ")}.</p>}
        </div>))}
      <div><button className="btn sm ghost" disabled={s.tables.length >= 9} onClick={() => set({ tables: [...s.tables, NONE] })}><Plus size={13} /> Another table</button></div>
      <p className="small muted">Read a cell with <code>row.amount</code> or <code>row["Invoice number"]</code>. Make a row with <code>new_row(row, total=5)</code>, or with <code>copy_row(row, total=5)</code> to keep the columns of the first table. <code>key(row.id)</code> compares as a join does, whatever the capitals and spaces. Name every row that it is made from, so that it leads back to them.{functions.length > 0 && ` It can also call ${functions.map((f) => f.use).join(", ")}.`}</p>
    </>
  );
}

function GroupFields({ s, now, set }: { s: Group; now: string[]; set: (c: Partial<Group>) => void }) {
  const total = (k: number, c: Partial<Total>) => set({ totals: s.totals.map((t, j) => (j === k ? { ...t, ...c } : t)) });
  return (
    <>
      <fieldset className="choices"><legend className="small">One row for each. Choose none for one total of everything</legend>
        <div className="row wrap">{[...now, ...s.by.filter((c) => !now.includes(c))].map((c) => <label className="check" key={c}><input type="checkbox" checked={s.by.includes(c)} onChange={(e) => set({ by: e.target.checked ? [...s.by, c] : s.by.filter((y) => y !== c) })} /> {c}{!now.includes(c) && " (not there)"}</label>)}</div></fieldset>
      {s.totals.map((t, k) => (
        <div className="row totals" key={k}>
          <select className="input" aria-label={`Total ${k + 1}`} value={t.how} onChange={(e) => total(k, { how: e.target.value as How })}>{HOW.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select>
          <select className="input" aria-label={`Of ${k + 1}`} value={t.of} onChange={(e) => total(k, { of: e.target.value })}><option value="">{t.how === "count" ? "rows" : "Choose a column"}</option>{now.map((c) => <option key={c}>{c}</option>)}{t.of && !now.includes(t.of) && <option value={t.of}>{t.of} (not there)</option>}</select>
          <span className="small muted">as</span>
          <input className="input" aria-label={`Name of total ${k + 1}`} placeholder="Total" value={t.column} maxLength={120} onChange={(e) => total(k, { column: e.target.value })} />
          <button className="btn sm ghost icon" aria-label={`Remove total ${k + 1}`} disabled={s.totals.length === 1} onClick={() => set({ totals: s.totals.filter((_, j) => j !== k) })}><Trash2 size={13} /></button>
        </div>))}
      <div><button className="btn sm ghost" disabled={s.totals.length >= 50} onClick={() => set({ totals: [...s.totals, { column: "", how: "sum", of: "" }] })}><Plus size={13} /> Another total</button></div>
    </>
  );
}

interface Origins { by: string | null; total: number; gone: number | null; items: { record_id: string; file: string; row_number: number; dataset_id: string; object_id: string | null; data: Record<string, unknown>; combined: boolean }[] }

/** The rows that a row of a combined table was made from, and from there the rows behind those. */
export function OriginsModal({ ws, record, onClose }: { ws: string; record: { id: string; title: string }; onClose: () => void }) {
  const [path, setPath] = useState([record]);
  const at = path[path.length - 1];
  return (
    <Modal title={`Where ${at.title} comes from`} wide onClose={onClose} footer={<>
      {path.length > 1 && <button className="btn" onClick={() => setPath(path.slice(0, -1))}>Back to {path[path.length - 2].title}</button>}
      <button className="btn" onClick={onClose}>Close</button></>}>
      <OriginRows key={`${path.length} ${at.id}`} ws={ws} id={at.id} onOpen={(next) => setPath([...path, next])} />
    </Modal>
  );
}

function OriginRows({ ws, id, onOpen }: { ws: string; id: string; onOpen: (next: { id: string; title: string }) => void }) {
  const state = useApi<Origins>(`/workspaces/${ws}/records/${id}/origins`);
  return (
      <Async state={state}>{(d) => {
        const files = [...new Set(d.items.map((x) => x.dataset_id))].map((id) => d.items.filter((x) => x.dataset_id === id));
        return (
          <div className="stack" data-testid="origins">
            {d.gone === null ? <p>These rows were made by an earlier version, so where they come from is no longer known.</p>
              : <p className="small muted">Made by {d.by} from {rows(d.total)}{d.total > d.items.length + (d.gone ?? 0) && `. The first ${num(d.items.length + (d.gone ?? 0))} are shown`}{!!d.gone && `. ${rows(d.gone)} are in a file deleted since`}.</p>}
            {files.map((list) => { const columns = Object.keys(list[0].data); return (
              <div key={list[0].dataset_id}>
                <h3><Link to={`/w/${ws}/datasets/${list[0].dataset_id}`}>{list[0].file}</Link></h3>
                <div className="table-wrap"><table className="data">
                  <thead><tr><th className="num">Row</th>{columns.map((c) => <th key={c}>{c}</th>)}<th /></tr></thead>
                  <tbody>{list.map((x) => <tr key={x.record_id}><td className="num faint">{x.row_number}</td>{columns.map((c) => <td key={c}>{show(x.data[c])}</td>)}
                    <td className="nowrap"><span className="row">{x.object_id && <Link to={`/w/${ws}/objects/${x.object_id}`}>Open</Link>}{x.combined && <button className="btn sm" onClick={() => onOpen({ id: x.record_id, title: `row ${x.row_number} of ${x.file}` })}>Made from</button>}</span></td></tr>)}</tbody>
                </table></div>
              </div>); })}
          </div>);
      }}</Async>
  );
}
