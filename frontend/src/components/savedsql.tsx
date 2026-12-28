import { useState } from "react";
import { Trash2 } from "lucide-react";
import { del, put } from "../api";
import { folded, stamp } from "../format";
import { Field, Modal, useAction } from "./ui";

export type Kind = "text" | "number" | "date" | "yesno";
/** An input as it is filled in on the page: always text, and empty when it is still open. */
export interface Filled { type: Kind; value: string }
export type Inputs = Record<string, Filled>;
export type Scalar = string | number | boolean;
export interface SavedQuery { id: string; name: string; description: string; query: string; inputs: { name: string; type: Kind; default: Scalar | null }[]; by: string | null; at: string; version: string; problem: string | null }

const KINDS: [Kind, string][] = [["text", "Text"], ["number", "Number"], ["date", "Day"], ["yesno", "Yes or no"]];

/** The names after a colon that are not in quotes, a comment or another name. The server finds them for itself; this is only to show a field for each. */
export function inputsOf(query: string): string[] {
  const found = [...query.matchAll(/'(?:[^']|'')*'|"(?:[^"]|"")*"|`(?:[^`]|``)*`|\[[^\]]*\]|--[^\n]*|\/\*[\s\S]*?(?:\*\/|$)|[\p{L}_][\p{L}\p{N}_$]*|[:@$]([A-Za-z_]\w*)/gu)].flatMap((m) => m[1] ?? []);
  return [...new Set(found)];
}

export const typed = ({ type, value }: Filled): Scalar => type === "number" ? Number(value) : type === "yesno" ? value === "yes" : value;
export const isOpen = (f: Filled | undefined) => !f || f.value === "" || (f.type === "number" && !Number.isFinite(Number(f.value)));

/** What is sent: a value for each input of the query, or null while one is still open. */
export function sent(query: string, inputs: Inputs): Record<string, Scalar> | null {
  const names = inputsOf(query);
  return names.some((n) => isOpen(inputs[n])) ? null : Object.fromEntries(names.map((n) => [n, typed(inputs[n])]));
}

export const startOf = (s: SavedQuery): Inputs => Object.fromEntries(s.inputs.map((i) => [i.name, { type: i.type, value: i.default === null ? "" : i.type === "yesno" ? (i.default ? "yes" : "no") : String(i.default) }]));

/** The query after the # of an address, with the kind of each input. What was filled in stays out of it: a link is passed on, and an input can be private. */
export const toHash = (query: string, inputs: Inputs) => [encodeURIComponent(query), ...inputsOf(query).filter((n) => inputs[n]).map((n) => `${n}=${inputs[n].type}`)].join("&");
/** `filled`: what this browser remembers for the page, so that Back and a reload keep it. */
export function fromHash(hash: string, filled: Record<string, string> = {}): { query: string; inputs: Inputs } {
  try {
    const [query, ...rest] = hash.replace(/^#/, "").split("&");
    const inputs = rest.flatMap((r) => { const m = /^([A-Za-z_]\w*)=(text|number|date|yesno)$/.exec(r); return m ? [[m[1], { type: m[2] as Kind, value: String(filled[m[1]] ?? "") }] as const] : []; });
    return { query: decodeURIComponent(query), inputs: Object.fromEntries(inputs) };
  } catch { return { query: "", inputs: {} }; }
}

/** `saved`: the inputs of a saved query, whose kinds are known. One that is left empty keeps the value that the query starts with. */
export function InputFields({ names, inputs, saved, mark = ":", onChange }: { names: string[]; inputs: Inputs; saved?: (SavedQuery["inputs"][number] & { blank?: boolean })[]; mark?: string; onChange: (i: Inputs) => void }) {
  return (
    <div className="sql-inputs" role="group" aria-label="Inputs">{names.map((n) => {
      const f = inputs[n] ?? { type: "text", value: "" };
      const set = (part: Partial<Filled>) => onChange({ ...inputs, [n]: { ...f, ...part } });
      const id = `sql-input-${n}`, first = saved?.find((i) => i.name === n)?.default ?? null;
      return (
        <div key={n}>
          <label className="small mono" htmlFor={id}>{mark}{n}{first !== null && <span className="muted"> (otherwise {first === true ? "yes" : first === false ? "no" : String(first)})</span>}{first === null && saved?.find((i) => i.name === n)?.blank && <span className="muted"> (optional)</span>}</label>
          {f.type === "yesno"
            ? <select id={id} className="input" value={f.value} onChange={(e) => set({ value: e.target.value })}><option value="">Choose</option><option value="yes">Yes</option><option value="no">No</option></select>
            : <input id={id} className="input" type={f.type === "date" ? "date" : "text"} inputMode={f.type === "number" ? "decimal" : undefined} maxLength={1000} autoComplete="off" aria-invalid={f.value !== "" && isOpen(f)} value={f.value} onChange={(e) => set({ value: e.target.value })} />}
          {!saved && <select className="input" aria-label={`Kind of ${n}`} value={f.type} onChange={(e) => set({ type: e.target.value as Kind, value: "" })}>{KINDS.map(([k, title]) => <option key={k} value={k}>{title}</option>)}</select>}
        </div>);
    })}</div>
  );
}

export function SavedQueries({ ws, items, canEdit, onOpen, onChange, onClose }: { ws: string; items: SavedQuery[]; canEdit: boolean; onOpen: (s: SavedQuery) => void; onChange: () => void; onClose: () => void }) {
  const [going, setGoing] = useState<string | null>(null);  // the one whose delete waits for a second click
  const { run, busy } = useAction();
  return (
    <Modal wide title="Saved queries" onClose={onClose}>
      <p className="small muted">Each one reads today's objects.{canEdit && " Everyone in the workspace who may see what it uses can run it, and so can an AI agent."}</p>
      <div className="stack tight" data-testid="kept">{items.map((s) => (
        <div key={s.id} className="row wrap" style={{ justifyContent: "space-between" }}>
          <div style={{ minWidth: 0, flex: "1 1 260px" }}>
            <strong>{s.name}</strong>
            {s.description && <div className="small">{s.description}</div>}
            {s.problem && <div className="small">It no longer works. {s.problem}.</div>}
            {s.inputs.length > 0 && <div className="xs muted">Asks for {s.inputs.map((i) => i.name).join(", ")}</div>}
            <div className="xs muted">{s.by && `${s.by}, `}{stamp(s.at)}</div>
          </div>
          <div className="row">
            <button className="btn sm" aria-label={`Open ${s.name}`} onClick={() => onOpen(s)}>Open</button>
            {canEdit && (going === s.id
              ? <><button className="btn sm danger solid" disabled={busy} onClick={() => run(() => del(`/workspaces/${ws}/sql/saved/${s.id}`), "Deleted").then((r) => { if (r) { setGoing(null); onChange(); } })}>Delete for everyone</button><button className="btn sm" onClick={() => setGoing(null)}>Keep</button></>
              : <button className="btn sm ghost icon" aria-label={`Delete ${s.name}`} onClick={() => setGoing(s.id)}><Trash2 size={13} /></button>)}
          </div>
        </div>
      ))}</div>
    </Modal>
  );
}

export function SaveQuery({ ws, query, inputs, from, items, onSaved, onClose }: { ws: string; query: string; inputs: Inputs; from: SavedQuery | null; items: SavedQuery[]; onSaved: () => void; onClose: () => void }) {
  const names = inputsOf(query);
  const [f, setF] = useState({ name: from?.name ?? "", description: from?.description ?? "", keep: names.some((n) => !isOpen(inputs[n])) });
  const { run, busy } = useAction();
  const name = f.name.trim().replace(/\s+/g, " "), same = items.find((s) => folded(s.name) === folded(name));
  const save = () => run(() => put(`/workspaces/${ws}/sql/saved`, {
    name, description: f.description, query, replaces: same?.version ?? null,
    inputs: names.map((n) => { const i = inputs[n] ?? { type: "text", value: "" }; return { name: n, type: i.type, default: f.keep && !isOpen(i) ? typed(i) : null }; }),
  }), "Saved").then((r) => { onSaved(); if (r) onClose(); });  // also when it is refused: the list is not the same any more
  return (
    <Modal title="Save this query" onClose={onClose} footer={<><button className="btn" onClick={onClose}>Cancel</button><button className="btn primary" disabled={busy || !name} onClick={save}>{same ? "Replace" : "Save"}</button></>}>
      <Field label="Name"><input className="input" autoFocus maxLength={80} placeholder="Open invoices of a city" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
      <Field label="What it answers (optional)"><input className="input" maxLength={300} value={f.description} onChange={(e) => setF({ ...f, description: e.target.value })} /></Field>
      {names.length > 0 ? <label className="row small"><input type="checkbox" checked={f.keep} onChange={(e) => setF({ ...f, keep: e.target.checked })} /> <span>Start with the values that are filled in now</span></label>
        : <p className="small muted">To ask for a value each time, write a colon and a name in the query, such as <code>:city</code>.</p>}
      {same && <p className="small">The one with this name is replaced for everyone.</p>}
      <p className="small muted">The query is saved and not its answer. Someone who may not see a property it uses does not get it.</p>
    </Modal>
  );
}
