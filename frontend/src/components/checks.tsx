/** What must be true of the rows of a source, a combined table or an uploaded file before they replace the earlier ones. */
import { useState } from "react";
import { CircleCheck, Plus, Trash2, TriangleAlert } from "lucide-react";
import { post, put } from "../api";
import { num } from "../format";
import { PickFunction, type InCode } from "./reading";
import { Async, Badge, Field, Modal, useAction, useApi } from "./ui";

type Then = "stop" | "warn";
type Check = { then?: Then; allow?: number } & (
  | { kind: "filled"; column: string } | { kind: "unique"; columns: string[] } | { kind: "one_of"; column: string; values: string[] }
  | { kind: "rule"; formula: string } | { kind: "recent"; column: string; days: number } | { kind: "count"; least: number | null; most: number | null });
export interface ChecksOf { count: number; broken: number; checked_at: string | null }
interface Result { ok: boolean; then: Then; message: string; broken: number; rows: number[] }
interface Known { functions: InCode[]; columns: { name: string; kind: string }[]; rows: number; checks: Check[]; suggested: Check[]; files?: string; filename?: string; astray?: Astray[] }
/** Checks for a sheet that the file does not have any more, or that do not say which of its sheets they are for. */
interface Astray { id: string; files: string; part: string; checks: Check[] }
/** As it is typed. Numbers and lists stay text until they are sent. */
interface Draft { id: number; kind: Check["kind"]; column: string; columns: string[]; text: string; most: string; allow: string; then: Then }

const KINDS: [Check["kind"], string][] = [["filled", "A column is filled in"], ["unique", "No two rows are the same in"], ["one_of", "A column holds only these values"],
  ["rule", "Every row follows a rule"], ["recent", "The newest date is recent"], ["count", "There are enough rows"]];
const EMPTY = { column: "", columns: [], text: "", most: "", allow: "", then: "stop" } satisfies Omit<Draft, "id" | "kind">;
const draft = (c: Check, id: number): Draft => ({
  ...EMPTY, id, kind: c.kind, then: c.then ?? "stop", allow: c.allow ? String(c.allow) : "", column: "column" in c ? c.column : "", columns: "columns" in c ? c.columns : [],
  text: c.kind === "one_of" ? c.values.join("\n") : c.kind === "rule" ? c.formula : c.kind === "recent" ? String(c.days) : c.kind === "count" ? String(c.least ?? "") : "",
  most: c.kind === "count" ? String(c.most ?? "") : "",
});
const lines = (s: string) => s.split("\n").map((v) => v.trim()).filter(Boolean);
const check = (d: Draft): Check => {
  const then = d.then, some = { then, allow: Number(d.allow) || 0 };
  if (d.kind === "filled") return { kind: d.kind, column: d.column, ...some };
  if (d.kind === "unique") return { kind: d.kind, columns: d.columns, ...some };
  if (d.kind === "one_of") return { kind: d.kind, column: d.column, values: lines(d.text), ...some };
  if (d.kind === "rule") return { kind: d.kind, formula: d.text, ...some };
  if (d.kind === "recent") return { kind: d.kind, column: d.column, days: Number(d.text), then };
  return { kind: "count", least: d.text ? Number(d.text) : null, most: d.most ? Number(d.most) : null, then };
};
const whole = (s: string) => /^\d+$/.test(s);
const ready = (d: Draft) => (!d.allow || (Number(d.allow) >= 0 && Number(d.allow) < 100)) && (
  d.kind === "filled" ? !!d.column : d.kind === "unique" ? d.columns.length > 0 : d.kind === "one_of" ? !!d.column && lines(d.text).length > 0
    : d.kind === "rule" ? !!d.text.trim() : d.kind === "recent" ? !!d.column && whole(d.text) : (!!d.text || !!d.most) && [d.text, d.most].every((v) => !v || whole(v)));
const words = (c: Check) => c.kind === "filled" ? `${c.column} is filled in` : c.kind === "unique" ? `no two rows have the same ${c.columns.join(" and ")}`
  : c.kind === "one_of" ? `${c.column} is ${c.values.join(" or ")}` : c.kind === "rule" ? c.formula : c.kind;
const same = (a: Check, b: Check) => words(a) === words(b);

/** Shown next to the name of a source. */
export function ChecksBadge({ of }: { of: ChecksOf | null }) {
  if (!of) return null;
  return <div>{of.broken > 0 ? <Badge tone="warn">{of.broken} of {of.count} {of.count === 1 ? "check" : "checks"} broken</Badge> : <span className="xs muted">{of.count} {of.count === 1 ? "check" : "checks"}{of.checked_at && ", all fine"}</span>}</div>;
}

/** ``of`` says what has the checks: a source or combined table, or the table of an uploaded file. */
export function ChecksEditor({ ws, source, of = "sources", onClose, onSaved }: { ws: string; source: { id: string; name: string }; of?: "sources" | "datasets"; onClose: () => void; onSaved: () => void }) {
  const base = `/workspaces/${ws}/${of}/${source.id}/checks`;
  const state = useApi<Known>(base, [ws, of, source.id]);
  return (
    <Async state={state}>{(d) => <Editor base={base} name={source.name} known={d} onClose={onClose} onSaved={onSaved} />}</Async>
  );
}

function Editor({ base, name, known, onClose, onSaved }: { base: string; name: string; known: Known; onClose: () => void; onSaved: () => void }) {
  const [drafts, setDrafts] = useState<Draft[]>(known.checks.map(draft));
  const [next, setNext] = useState(known.checks.length);
  const [results, setResults] = useState<Result[] | null>(null);
  const [files, setFiles] = useState(known.files ?? "");
  const [drop, setDrop] = useState<string[]>([]);
  const { run, busy } = useAction();
  const change = (list: Draft[]) => { setDrafts(list); setResults(null); };
  const set = (id: number, c: Partial<Draft>) => change(drafts.map((d) => (d.id === id ? { ...d, ...c } : d)));
  const add = (d: Omit<Draft, "id">) => { change([...drafts, { ...d, id: next }]); setNext(next + 1); };
  const body = () => ({ checks: drafts.map(check), ...(known.files !== undefined && { files: files.trim(), drop }) });
  const move = (a: Astray) => {
    change([...drafts, ...a.checks.map((c, i) => draft(c, next + i))].slice(0, 20));
    setNext(next + a.checks.length); setFiles(a.files); setDrop([...drop, a.id]);
  };
  const fits = drafts.every(ready) && (known.files === undefined || !!files.trim());
  const offered = known.suggested.filter((s) => !drafts.some((d) => same(check(d), s)));
  return (
    <Modal title={`Checks on ${name}`} wide onClose={onClose} footer={<>
      <button className="btn" onClick={onClose}>Cancel</button>
      <button className="btn" disabled={busy || !fits || !drafts.length} onClick={() => run(() => post<{ results: Result[] }>(`${base}/preview`, body())).then((r) => { if (r) setResults(r.results); })}>Try them</button>
      <button className="btn primary" disabled={busy || !fits} onClick={() => run(() => put(base, body()), drafts.length ? "Saved. Every load is checked from now on." : "Saved. There are no checks any more.").then((r) => { if (r) onSaved(); })}>Save</button>
    </>}>
      <fieldset disabled={busy} style={{ border: 0, margin: 0, padding: 0, minWidth: 0, display: "contents" }}>
        <p className="small muted">New rows are checked before they replace the {num(known.rows)} there are now. If a check that stops is broken, the earlier rows stay in use and the owners get a note.</p>
        {known.files !== undefined && <><Field label="For files named"><input className="input mono" value={files} onChange={(e) => setFiles(e.target.value)} /></Field>
          <p className="xs muted">The next version of a file has the same name. If the name changes each month, write * for the part that does, as in invoices*.csv.</p></>}
        {(known.astray ?? []).filter((a) => !drop.includes(a.id)).map((a) => (
          <div className="reading-step" key={a.id} data-testid="astray">
            <p className="small"><TriangleAlert size={13} /> There are checks for the table <strong>{a.part}</strong>, which is not in this file any more. They can hold new versions until you move or remove them: {a.checks.map((c) => c.kind === "recent" || c.kind === "count" ? KINDS.find(([k]) => k === c.kind)![1].toLowerCase() : words(c)).join(", ")}.</p>
            <div className="row wrap"><button className="btn sm" disabled={drafts.length + a.checks.length > 20} onClick={() => move(a)}>Use them for this table</button><button className="btn sm" onClick={() => setDrop([...drop, a.id])}>Remove them</button></div>
          </div>
        ))}
        {drafts.map((d, i) => {
          const got = results?.[i];
          const names = known.columns.filter((c) => d.kind !== "recent" || c.kind === "date").map((c) => c.name);
          return (
            <div className="reading-step" key={d.id} data-testid="check">
              <div className="row"><strong className="small">{i + 1}</strong>
                <select className="input" aria-label={`Check ${i + 1}`} value={d.kind} onChange={(e) => set(d.id, { ...EMPTY, kind: e.target.value as Check["kind"], then: d.then })}>{KINDS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select>
                <button className="btn sm ghost icon" aria-label={`Remove check ${i + 1}`} onClick={() => change(drafts.filter((x) => x.id !== d.id))}><Trash2 size={13} /></button></div>
              {(d.kind === "filled" || d.kind === "one_of" || d.kind === "recent") && <Field label={d.kind === "recent" ? "Column with dates" : "Column"}><select className="input" value={d.column} onChange={(e) => set(d.id, { column: e.target.value })}><option value="">Choose one</option>{names.map((c) => <option key={c}>{c}</option>)}{d.column && !names.includes(d.column) && <option value={d.column}>{d.column} (not there)</option>}</select></Field>}
              {d.kind === "unique" && <fieldset className="choices"><legend className="small">Columns, taken together</legend><div className="row wrap">{[...names, ...d.columns.filter((c) => !names.includes(c))].map((c) => <label className="check" key={c}><input type="checkbox" checked={d.columns.includes(c)} onChange={(e) => set(d.id, { columns: e.target.checked ? [...d.columns, c] : d.columns.filter((x) => x !== c) })} /> {c}{!names.includes(c) && " (not there)"}</label>)}</div></fieldset>}
              {d.kind === "one_of" && <Field label="Values, one on each line"><textarea className="input" rows={3} value={d.text} onChange={(e) => set(d.id, { text: e.target.value })} /></Field>}
              {d.kind === "rule" && <Field label="Rule, such as amount >= 0 and status != &quot;void&quot;"><input className="input mono" value={d.text} onChange={(e) => set(d.id, { text: e.target.value })} /></Field>}
              {d.kind === "rule" && <PickFunction from={known.functions} formula={d.text} set={(text) => set(d.id, { text })} />}
              {d.kind === "recent" && <Field label="At most this many days ago"><input className="input" inputMode="numeric" value={d.text} onChange={(e) => set(d.id, { text: e.target.value })} /></Field>}
              {d.kind === "count" && <div className="grid-2"><Field label="At least"><input className="input" inputMode="numeric" value={d.text} onChange={(e) => set(d.id, { text: e.target.value })} /></Field><Field label="At most"><input className="input" inputMode="numeric" value={d.most} onChange={(e) => set(d.id, { most: e.target.value })} /></Field></div>}
              <div className="grid-2">
                <Field label="When it is broken"><select className="input" value={d.then} onChange={(e) => set(d.id, { then: e.target.value as Then })}><option value="stop">Stop, and keep the earlier rows</option><option value="warn">Load the rows, and say so</option></select></Field>
                {d.kind !== "recent" && d.kind !== "count" && <Field label="Rows that may break it, in percent"><input className="input" inputMode="decimal" placeholder="0" value={d.allow} onChange={(e) => set(d.id, { allow: e.target.value })} /></Field>}
              </div>
              {got && <p className="small" data-testid="check-result" style={{ color: got.ok ? "var(--ok)" : "var(--warn)" }}>{got.ok ? <><CircleCheck size={13} /> The rows there are now pass{got.broken > 0 && `. ${num(got.broken)} ${got.broken === 1 ? "breaks" : "break"} it, which you allow`}</> : <><TriangleAlert size={13} /> {got.message}{got.rows.length > 0 && `. Row ${got.rows.join(", ")}${got.broken > got.rows.length ? " and others" : ""}`}</>}</p>}
            </div>
          );
        })}
        <div><button className="btn sm" disabled={drafts.length >= 20} onClick={() => add({ kind: "filled", ...EMPTY })}><Plus size={13} /> Add a check</button></div>
        {offered.length > 0 && drafts.length < 20 && <div data-testid="suggested-checks">
          <h3>Suggested from the rows there are now</h3>
          <div className="row wrap">{offered.map((s) => <button key={words(s)} className="btn sm" onClick={() => add(draft(s, 0))}><Plus size={13} /> {words(s)}</button>)}</div>
        </div>}
      </fieldset>
    </Modal>
  );
}
