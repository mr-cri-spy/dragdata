import { useEffect, useState } from "react";
import { Plus, Trash2 } from "lucide-react";
import { post, put } from "../api";
import { num } from "../format";
import { Field, Loading, Modal, useAction } from "./ui";

export type Step =
  | { op: "keep"; formula: string }
  | { op: "calculate"; column: string; formula: string }
  | { op: "tidy" | "drop" | "unique"; columns: string[] }
  | { op: "replace"; column: string; changes: Record<string, string> }
  | { op: "fill"; column: string; value: string }
  | { op: "rename"; column: string; to: string };
export interface Reading { steps: Step[]; changed_by: string; key: string }
interface Seen {
  functions: InCode[];
  columns: { name: string; kind: string }[]; changed_by: string[]; keys: string[]; sample: boolean; before: number; after: number;
  steps: Note[]; result: { columns: string[]; rows: string[][] };
}
/** A row of the editor. `pairs` are the values to replace, each with its new one. */
export interface Draft { id: number; op: Step["op"]; formula: string; column: string; columns: string[]; value: string; pairs: [string, string][] }

export const OPS: [Step["op"], string][] = [
  ["keep", "Keep only rows where"], ["calculate", "Calculate a column"], ["tidy", "Remove extra spaces"], ["replace", "Replace values"],
  ["fill", "Fill empty cells"], ["rename", "Rename a column"], ["drop", "Leave out columns"], ["unique", "Keep one row for each"]];
export const rows = (n: number) => `${num(n)} ${n === 1 ? "row" : "rows"}`;

export interface Note { changed: number; left_out: number; unread: number }
export const said = (note: Note) => [note.changed > 0 && `${rows(note.changed)} changed`, note.left_out > 0 && `${rows(note.left_out)} left out`, note.unread > 0 && `${num(note.unread)} ${note.unread === 1 ? "cell" : "cells"} could not be read`].filter(Boolean).join(", ") || "Changes nothing";
export const EMPTY = { formula: "", column: "", columns: [], value: "", pairs: [["", ""]] } satisfies Omit<Draft, "id" | "op">;

export const toStep = (d: Draft): Step => {
  if (d.op === "keep") return { op: d.op, formula: d.formula };
  if (d.op === "calculate") return { op: d.op, column: d.column.trim(), formula: d.formula };
  if (d.op === "fill") return { op: d.op, column: d.column, value: d.value };
  if (d.op === "rename") return { op: d.op, column: d.column, to: d.value.trim() };
  if (d.op === "replace") return { op: d.op, column: d.column, changes: Object.fromEntries(d.pairs.filter(([a, b]) => a.trim() || b)) };
  return { op: d.op, columns: d.columns };
};
export const toDraft = (s: Step, id: number): Draft => ({
  id, op: s.op, formula: "formula" in s ? s.formula : "", column: "column" in s ? s.column : "", columns: "columns" in s ? s.columns : [],
  value: s.op === "fill" ? s.value : s.op === "rename" ? s.to : "",
  pairs: s.op === "replace" ? Object.entries(s.changes) : [["", ""]],
});
export const ready = (d: Draft) => {
  const s = toStep(d);
  return "formula" in s ? !!s.formula.trim() && (s.op === "keep" || !!s.column)
    : s.op === "tidy" || ("columns" in s ? s.columns.length > 0 : !!s.column && (s.op === "replace" ? Object.keys(s.changes).length > 0 : s.op === "fill" ? !!s.value : !!s.to));
};
/** The columns there are after a step. */
export const after = (columns: string[], d: Draft) =>
  d.op === "rename" && d.value.trim() ? columns.map((c) => (c === d.column ? d.value.trim() : c))
    : d.op === "drop" ? columns.filter((c) => !d.columns.includes(c))
      : d.op === "calculate" && d.column.trim() && !columns.includes(d.column.trim()) ? [...columns, d.column.trim()] : columns;

export interface InCode { use: string; what: string }
/** The functions in code that a formula over rows can call. Picking one puts it in the formula. */
export function PickFunction({ from, formula, set }: { from: InCode[]; formula: string; set: (formula: string) => void }) {
  if (!from.length) return null;
  return (
    <details data-testid="pick-function"><summary className="small">Functions in code</summary>
      <table className="data"><tbody>{from.map((f) => <tr key={f.use}><td><button type="button" className="btn sm ghost mono xs" onClick={() => set(formula.trim() ? `${formula.trimEnd()} ${f.use}` : f.use)}>{f.use}</button></td><td className="small">{f.what}</td></tr>)}</tbody></table>
    </details>);
}

/** What to fill in for one cleaning step. `now` are the columns there are before it. */
export function StepFields({ d, now, functions, set }: { d: Draft; now: string[]; functions: InCode[]; set: (c: Partial<Draft>) => void }) {
  const pick = (label: string) => <Field label={label}><select className="input" value={d.column} onChange={(e) => set({ column: e.target.value })}><option value="">Choose one</option>{now.map((c) => <option key={c}>{c}</option>)}{d.column && !now.includes(d.column) && <option value={d.column}>{d.column} (not there)</option>}</select></Field>;
  return (
    <>
      {d.op === "calculate" && <Field label="Column, new or one that is there"><input className="input" list={`columns-${d.id}`} value={d.column} onChange={(e) => set({ column: e.target.value })} /><datalist id={`columns-${d.id}`}>{now.map((c) => <option key={c} value={c} />)}</datalist></Field>}
      {(d.op === "keep" || d.op === "calculate") && <><Field label="Formula"><input className="input mono" value={d.formula} onChange={(e) => set({ formula: e.target.value })} /></Field>
        <PickFunction from={functions} formula={d.formula} set={(formula) => set({ formula })} /></>}
      {(d.op === "replace" || d.op === "fill" || d.op === "rename") && pick("Column")}
      {d.op === "fill" && <Field label="Put this in empty cells"><input className="input" value={d.value} onChange={(e) => set({ value: e.target.value })} /></Field>}
      {d.op === "rename" && <Field label="New name"><input className="input" value={d.value} onChange={(e) => set({ value: e.target.value })} /></Field>}
      {d.op === "replace" && <>
        {d.pairs.map((p, k) => { const put = (at: 0 | 1, v: string) => set({ pairs: d.pairs.map((x, j) => (j !== k ? x : at ? [x[0], v] : [v, x[1]])) }); return (
          <div className="row" key={k}>
            <input className="input" aria-label={`Value ${k + 1}`} placeholder={p[1] ? "Empty cells" : "Bombay"} value={p[0]} onChange={(e) => put(0, e.target.value)} /><span className="small muted">becomes</span>
            <input className="input" aria-label={`New value ${k + 1}`} placeholder="Mumbai" value={p[1]} onChange={(e) => put(1, e.target.value)} />
            <button className="btn sm ghost icon" aria-label={`Remove value ${k + 1}`} disabled={d.pairs.length === 1} onClick={() => set({ pairs: d.pairs.filter((_, j) => j !== k) })}><Trash2 size={13} /></button>
          </div>); })}
        <div><button className="btn sm ghost" disabled={d.pairs.length >= 500} onClick={() => set({ pairs: [...d.pairs, ["", ""]] })}><Plus size={13} /> Another value</button></div></>}
      {(d.op === "tidy" || d.op === "drop" || d.op === "unique") && <fieldset className="choices"><legend className="small">{d.op === "tidy" ? "In these columns. Choose none for all" : "Columns"}</legend>
        <div className="row wrap">{[...now, ...d.columns.filter((c) => !now.includes(c))].map((c) => <label className="check" key={c}><input type="checkbox" checked={d.columns.includes(c)} onChange={(e) => set({ columns: e.target.checked ? [...d.columns, c] : d.columns.filter((x) => x !== c) })} /> {c}{!now.includes(c) && " (not there)"}</label>)}</div></fieldset>}
    </>
  );
}

/** What happens to the rows of a source on the way in, and whether a pull reads everything or only what changed. */
export function ReadingEditor({ ws, source, onClose, onSaved }: { ws: string; source: { id: string; name: string; config: { kind: string }; reading: Reading | null }; onClose: () => void; onSaved: () => void }) {
  const base = `/workspaces/${ws}/sources/${source.id}/reading`;
  const [first, setFirst] = useState<Seen | null>(null); // the source without any step
  const [seen, setSeen] = useState<Seen | null>(null);
  const [failed, setFailed] = useState(false);
  const [drafts, setDrafts] = useState<Draft[]>((source.reading?.steps ?? []).map(toDraft));
  const [by, setBy] = useState({ changed_by: source.reading?.changed_by ?? "", key: source.reading?.key ?? "" });
  const [next, setNext] = useState(drafts.length);
  const { run, busy } = useAction();
  useEffect(() => { run(() => post<Seen>(`${base}/preview`, { steps: [] })).then((r) => (r ? setFirst(r) : setFailed(true))); }, [base, run]);
  const change = (list: Draft[]) => { setDrafts(list); setSeen(null); };
  const set = (id: number, c: Partial<Draft>) => change(drafts.map((d) => (d.id === id ? { ...d, ...c } : d)));
  const choose = (c: Partial<typeof by>) => { setBy({ ...by, ...c }); setSeen(null); };
  const body = () => ({ steps: drafts.map(toStep), ...by });
  const complete = drafts.every(ready) && !by.changed_by === !by.key;
  let columns = first?.columns.map((c) => c.name) ?? [];
  return (
    <Modal title={`How ${source.name} is read`} wide onClose={onClose} footer={<>
      <button className="btn" onClick={onClose}>Cancel</button>
      <button className="btn" disabled={busy || !first || !complete} onClick={() => run(() => post<Seen>(`${base}/preview`, body())).then((r) => { if (r) setSeen(r); })}>Try it</button>
      <button className="btn primary" disabled={busy || !seen} onClick={() => run(() => put(base, body()), "Saved. A pull of everything starts now.").then((r) => { if (r) onSaved(); })}>Save</button>
    </>}>
      {!first ? (failed ? <p className="note-box">The source could not be read, so its steps cannot be changed now.</p> : <Loading />) : (
        <fieldset disabled={busy} style={{ border: 0, margin: 0, padding: 0, minWidth: 0, display: "contents" }}>
          <h3>Cleaning steps</h3>
          <p className="small muted">They run in this order at every pull, before the rows are loaded. A formula looks like <span className="mono">amount &gt; 0 and status = "open"</span>. Put a name with spaces in square brackets.</p>
          {drafts.map((d, i) => {
            const now = columns;
            columns = after(columns, d);
            const note = seen?.steps[i];
            return (
              <div className="reading-step" key={d.id} data-testid="reading-step">
                <div className="row"><strong className="small">{i + 1}</strong>
                  <select className="input" aria-label={`Step ${i + 1}`} value={d.op} onChange={(e) => set(d.id, { op: e.target.value as Step["op"], ...EMPTY })}>{OPS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select>
                  <button className="btn sm ghost icon" aria-label={`Remove step ${i + 1}`} onClick={() => change(drafts.filter((x) => x.id !== d.id))}><Trash2 size={13} /></button></div>
                <StepFields d={d} now={now} functions={first.functions} set={(c) => set(d.id, c)} />
                {note && d.op !== "drop" && d.op !== "rename" && <p className="small muted">{said(note)}</p>}
              </div>
            );
          })}
          <div><button className="btn sm" disabled={drafts.length >= 20} onClick={() => { change([...drafts, { id: next, op: "keep", ...EMPTY }]); setNext(next + 1); }}><Plus size={13} /> Add a step</button></div>
          {(source.config.kind === "postgres" || source.config.kind === "mysql") && <>
            <h3>Read only what changed</h3>
            <p className="small muted">Leave both empty to read the whole table at every pull. Deleted rows are noticed too, and everything is read again once a week.</p>
            <div className="grid-2">
              <Field label="Column that changes when a row does, such as updated_at"><select className="input" value={by.changed_by} onChange={(e) => choose({ changed_by: e.target.value })}><option value="">Read everything</option>{first.changed_by.map((c) => <option key={c}>{c}</option>)}</select></Field>
              <Field label="Column that is different for every row"><select className="input" value={by.key} onChange={(e) => choose({ key: e.target.value })}><option value="">Read everything</option>{first.keys.map((c) => <option key={c}>{c}</option>)}</select></Field>
            </div></>}
          {seen && <div data-testid="reading-result">
            <p className="small"><strong>{seen.sample ? `Of the first ${rows(seen.before)}` : `Of ${rows(seen.before)}`}, {num(seen.after)} stay.</strong>{seen.sample && drafts.some((d) => d.op === "unique") && " A pull reads every row, so it can keep another one of the same rows than you see here."}</p>
            <div className="table-wrap"><table className="data"><thead><tr>{seen.result.columns.map((c) => <th key={c}>{c}</th>)}</tr></thead>
              <tbody>{seen.result.rows.map((r, i) => <tr key={i}>{r.map((v, j) => <td key={j}>{v}</td>)}</tr>)}</tbody></table></div>
          </div>}
        </fieldset>)}
    </Modal>
  );
}
