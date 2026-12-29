import { useEffect, useRef, useState } from "react";
import { useParams } from "react-router-dom";
import { Calculator, Pencil, Trash2 } from "lucide-react";
import { del, post, put } from "../api";
import { num, show } from "../format";
import { inWords, isSeries } from "./series";
import { Badge, Field, Modal, useAction } from "./ui";

export interface Formula { name: string; formula: string; description: string; type: string | null; reads: string[]; linked: LinkedReads[]; problem: string | null }
export interface LinkedReads { type_id: string; type: string; properties: string[] }
export interface LinkedName { use: string; type_id: string; type: string; link: string }
export interface FormulaFunction { use: string; what: string; type?: string | null }  // type: only formulas of this one can use it
interface Preview { type: string; reads: string[]; looked_at: number; empty: number; why: string | null; objects: { id: string; title: string; value: unknown }[] }
type About = { id: string; name: string; properties: { name: string; type: string }[]; formulas: Formula[]; linked: LinkedName[] };

const PLAIN = /^[A-Za-z_]\w*$/;
const WORDS = ["and", "or", "not", "yes", "no", "true", "false", "empty"];
const written = (p: string) => (PLAIN.test(p) && !WORDS.includes(p.toLowerCase()) ? p : `[${p}]`);

function EditFormula({ type, functions, old, onClose, onSaved }: { type: About; functions: FormulaFunction[]; old: Formula | null; onClose: () => void; onSaved: () => void }) {
  const { ws = "" } = useParams();
  const [name, setName] = useState(old?.name ?? "");
  const [text, setText] = useState(old?.formula ?? "");
  const [description, setDescription] = useState(old?.description ?? "");
  const [result, setResult] = useState<{ of: string; d?: Preview; error?: string } | null>(null);
  const box = useRef<HTMLTextAreaElement>(null);
  const { run, busy } = useAction();
  const at = `/workspaces/${ws}/ontology/types/${type.id}/formulas`;
  const asked = `${name}\n${text}`;
  useEffect(() => {
    if (!text.trim()) { setResult(null); return; }
    let current = true;
    const timer = setTimeout(() => {
      post<Preview>(`${at}/preview`, { name: /^[A-Za-z]\w*$/.test(name) ? name : "unnamed_formula", formula: text })
        .then((d) => current && setResult({ of: asked, d }), (e: Error) => current && setResult({ of: asked, error: e.message }));
    }, 400);
    return () => { current = false; clearTimeout(timer); };
  }, [at, name, text, asked]);
  const insert = (part: string) => {
    const el = box.current, from = el?.selectionStart ?? text.length, to = el?.selectionEnd ?? from;
    setText(text.slice(0, from) + part + text.slice(to));
    requestAnimationFrame(() => { el?.focus(); el?.setSelectionRange(from + part.length, from + part.length); });
  };
  const others = type.formulas.filter((f) => f.name !== old?.name && !f.problem);
  const d = result?.d;
  const ready = /^[A-Za-z]\w*$/.test(name) && !!d && result?.of === asked;
  return (
    <Modal wide title={old ? `Formula ${old.name}` : `New formula on ${type.name}`} onClose={onClose} footer={<>
      <button className="btn" onClick={onClose}>Cancel</button>
      <button className="btn primary" disabled={busy || !ready} onClick={() => run(() => put(at, { name, formula: text, description }), "Formula saved").then((r) => { if (r) { onSaved(); onClose(); } })}>Save</button>
    </>}>
      {!old && <Field label="Name"><input className="input" value={name} maxLength={80} placeholder="balance" autoComplete="off" onChange={(e) => setName(e.target.value.trim())} /></Field>}
      <Field label="Formula"><textarea ref={box} className="input mono" rows={3} style={{ height: "auto", padding: 8 }} maxLength={1000} spellCheck={false} placeholder="amount - first(paid, 0)" value={text} onChange={(e) => setText(e.target.value)} /></Field>
      <div className="row wrap" role="group" aria-label="Properties to use">
        {[...type.properties, ...others].map((p) => <button key={p.name} type="button" className="btn sm" title={p.type ?? undefined} onClick={() => insert(written(p.name))}>{p.name}</button>)}
      </div>
      {type.linked.length > 0 && <div className="row wrap" role="group" aria-label="Linked records to use">
        <span className="xs muted">Linked records:</span>
        {type.linked.map((l) => <button key={l.use} type="button" className="btn sm" title={`${l.type}, by the link ${l.link}. Use it in count, total, average, smallest, largest, value_of, different, values_of, latest, earliest or series, or in list for a function in code`} onClick={() => insert(l.use)}>{l.use}</button>)}
      </div>}
      <div className="small" role="status" data-testid="formula-result">
        {result?.error && <p style={{ color: "var(--bad)" }}>{result.error}.</p>}
        {d && (
          <div className="stack tight">
            <p>It gives a {d.type === "decimal" ? "number" : d.type === "boolean" ? "yes or no" : d.type === "time series" ? "line of values over time, for the page of a record" : d.type}. {d.empty > 0 ? `${num(d.empty)} of the ${num(d.looked_at)} objects tried have no value, because something it needs is missing${d.why ? ` or the function could not go on: ${d.why}` : ""}.` : `All ${num(d.looked_at)} objects tried have a value.`}</p>
            {d.objects.length > 0 && <table className="data"><tbody>{d.objects.map((o) => <tr key={o.id}><td>{o.title}</td><td className="num">{isSeries(o.value) ? inWords(o.value) : show(o.value)}</td></tr>)}</tbody></table>}
          </div>
        )}
      </div>
      <Field label="What it means (optional)"><input className="input" value={description} maxLength={300} onChange={(e) => setDescription(e.target.value)} /></Field>
      <details className="more"><summary>What a formula can do</summary>
        <p className="small">Use + - * / and brackets, compare with = != &lt; &lt;= &gt; &gt;=, and join conditions with and, or, not. Put text in quotes. Taking one date from another gives days. To add up linked records, name them first, then the value of each one: <span className="mono">total(Invoice, amount - paid, due &lt; today())</span>. The value can be a formula of theirs, which may read what is linked to them. A function in code that reads records gets the whole record as <span className="mono">this</span>.</p>
        <table className="data"><tbody>{functions.filter((f) => !f.type || f.type.toLowerCase() === type.name.toLowerCase()).map((f) => <tr key={f.use}><td><button type="button" className="btn sm ghost mono xs" onClick={() => insert(f.use)}>{f.use}</button></td><td className="small">{f.what}</td></tr>)}</tbody></table>
      </details>
    </Modal>
  );
}

/** The formulas of one object type, and the way to add one. */
export function Formulas({ type, functions, canEdit, onChanged }: { type: About; functions: FormulaFunction[]; canEdit: boolean; onChanged: () => void }) {
  const { ws = "" } = useParams();
  const { run, busy } = useAction();
  const [editing, setEditing] = useState<Formula | "new" | null>(null);
  if (!canEdit && type.formulas.length === 0) return null;
  return (
    <div className="stack tight" data-testid="formulas">
      {type.formulas.map((f) => (
        <div key={f.name} className="row between" style={{ alignItems: "flex-start" }}>
          <div className="small" style={{ minWidth: 0, overflowWrap: "anywhere" }}>
            <strong>{f.name}</strong> <Badge>formula</Badge>
            <div className="mono xs">{f.formula}</div>
            {f.description && <div className="xs muted">{f.description}</div>}
            {f.problem && <div className="xs" style={{ color: "var(--warn)" }}>{f.problem}.</div>}
          </div>
          {canEdit && <span className="row">
            <button className="btn sm ghost icon" aria-label={`Edit formula ${f.name}`} onClick={() => setEditing(f)}><Pencil size={12} /></button>
            <button className="btn sm ghost icon" aria-label={`Delete formula ${f.name}`} disabled={busy} onClick={() => run(() => del(`/workspaces/${ws}/ontology/types/${type.id}/formulas/${f.name}`), "Formula deleted").then((r) => { if (r) onChanged(); })}><Trash2 size={12} /></button>
          </span>}
        </div>
      ))}
      {canEdit && <button className="btn sm" style={{ alignSelf: "flex-start" }} onClick={() => setEditing("new")}><Calculator size={13} /> Add a formula</button>}
      {editing && <EditFormula type={type} functions={functions} old={editing === "new" ? null : editing} onClose={() => setEditing(null)} onSaved={onChanged} />}
    </div>
  );
}
