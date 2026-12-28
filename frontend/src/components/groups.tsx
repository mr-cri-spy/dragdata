/** Properties that hold a list of groups of fields, such as the contacts of a customer, each with a name, a phone number and a role. */
import { Plus, Trash2 } from "lucide-react";
import { show } from "../format";

export interface OneField { name: string; kind: string }
type Cell = string | number | boolean | null;
export type Filled = Record<string, Cell>;

const FIELD_KINDS: [string, string][] = [["text", "Text"], ["decimal", "Number"], ["integer", "Whole number"], ["date", "Date"], ["datetime", "Date and time"], ["boolean", "Yes or no"], ["email", "Email"]];
const NAME = /^[A-Za-z][A-Za-z0-9_]{0,79}$/;
const MAX_FIELDS = 20;
/** What stands for this kind in a menu until its fields are known. */
export const GROUPS = "list of ()";

export const isGroups = (kind?: string | null) => !!kind?.startsWith("list of (");
/** "list of (name: text, since: date)" as its fields. */
export const fieldsOf = (kind?: string | null): OneField[] => (isGroups(kind) ? kind!.slice(9, -1).split(", ").filter((f) => f.includes(": ")).map((f) => ({ name: f.split(": ")[0], kind: f.split(": ")[1] })) : []);
const kindOf = (fields: OneField[]) => `list of (${fields.map((f) => `${f.name}: ${f.kind}`).join(", ")})`;
/** What is still missing in the fields of a kind, or null. */
export function lacks(kind: string): string | null {
  if (!isGroups(kind)) return null;
  const names = kind.slice(9, -1).split(", ").map((f) => f.split(": ")[0]);
  const wrong = names.find((n) => !NAME.test(n));
  return wrong === "" ? "Give each field a name" : wrong ? `${wrong} has to start with a letter, and have only letters, digits and _` : new Set(names.map((n) => n.toLowerCase())).size < names.length ? "A field is there twice" : null;
}

/** The fields of such a kind. Those that records may have filled in already are `fixed`. */
export function FieldsEditor({ kind, onChange, fixed = 0 }: { kind: string; onChange: (kind: string) => void; fixed?: number }) {
  const rows = kind.slice(9, -1).split(", ").map((f) => ({ name: f.split(": ")[0], kind: f.split(": ")[1] ?? "text" }));
  const set = (i: number, f: Partial<OneField>) => onChange(kindOf(rows.map((r, j) => (j === i ? { ...r, ...f } : r))));
  return (
    <div className="stack tight" role="group" aria-label="Fields of each group">
      {rows.map((r, i) => (
        <div key={i} className="row">
          <input className="input" aria-label={`Field ${i + 1}`} maxLength={80} placeholder={["person", "phone", "role"][i] ?? ""} disabled={i < fixed} value={r.name} onChange={(e) => set(i, { name: e.target.value.replace(/[^A-Za-z0-9_]+/g, "_") })} />
          <select className="input" style={{ width: 150 }} aria-label={`Kind of field ${i + 1}`} disabled={i < fixed} value={r.kind} onChange={(e) => set(i, { kind: e.target.value })}>{FIELD_KINDS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select>
          {rows.length > 1 && i >= fixed && <button type="button" className="btn sm ghost icon" aria-label={`Leave out field ${i + 1}`} onClick={() => onChange(kindOf(rows.filter((_, j) => j !== i)))}><Trash2 size={13} /></button>}
        </div>
      ))}
      {rows.length < MAX_FIELDS && <button type="button" className="btn sm" style={{ alignSelf: "flex-start" }} onClick={() => onChange(kindOf([...rows, { name: "", kind: "text" }]))}><Plus size={13} /> Field</button>}
    </div>
  );
}

/** The groups of a record. One that a file wrote in another way is shown as it was written. */
export function GroupsTable({ value, kind }: { value: unknown; kind: string }) {
  const rows = Array.isArray(value) ? value : [];
  if (!rows.length) return <>–</>;
  const fields = fieldsOf(kind).filter((f) => rows.some((r) => typeof r === "object" && r?.[f.name] != null));
  return (
    <div className="table-wrap"><table className="data" data-testid="groups-of-fields">
      {fields.length > 0 && <thead><tr>{fields.map((f) => <th key={f.name}>{f.name}</th>)}</tr></thead>}
      <tbody>{rows.map((r, i) => <tr key={i}>{typeof r === "object" && r ? fields.map((f) => <td key={f.name}>{r[f.name] == null ? "" : show(r[f.name])}</td>) : <td colSpan={Math.max(fields.length, 1)} className="muted">{show(r)}</td>}</tr>)}</tbody>
    </table></div>
  );
}

/** What is there of a value as the rows of a form. What does not fit the fields cannot be edited in it. */
export const asRows = (value: unknown): Filled[] => (Array.isArray(value) ? value.filter((x): x is Filled => typeof x === "object" && x !== null) : []);

/** `onChange` gets the groups as they are written. Blank fields and groups are left out by the server. ``left`` says that something is not in this form. */
export function GroupsInput({ kind, rows, left, onChange }: { kind: string; rows: Filled[]; left?: boolean; onChange: (rows: Filled[]) => void }) {
  const fields = fieldsOf(kind);
  const set = (i: number, name: string, v: Cell) => onChange(rows.map((r, j) => (j === i ? { ...r, [name]: v } : r)));
  return (
    <div className="stack tight">
      <div className="table-wrap"><table className="data">
        <thead><tr>{fields.map((f) => <th key={f.name}>{f.name}</th>)}<th /></tr></thead>
        <tbody>{rows.map((r, i) => (
          <tr key={i}>
            {fields.map((f) => <td key={f.name}>{f.kind === "boolean"
              ? <select className="input" aria-label={`${f.name} of ${i + 1}`} value={r[f.name] == null ? "" : String(r[f.name])} onChange={(e) => set(i, f.name, e.target.value === "" ? null : e.target.value === "true")}><option value="" /><option value="true">Yes</option><option value="false">No</option></select>
              : <input className="input" style={{ minWidth: 90 }} aria-label={`${f.name} of ${i + 1}`} placeholder={f.kind === "date" ? "2026-04-01" : ""} value={r[f.name] == null ? "" : String(r[f.name])} onChange={(e) => set(i, f.name, e.target.value)} />}</td>)}
            <td><button type="button" className="btn sm ghost icon" aria-label={`Leave out ${i + 1}`} onClick={() => onChange(rows.filter((_, j) => j !== i))}><Trash2 size={13} /></button></td>
          </tr>
        ))}</tbody>
      </table></div>
      {left && <p className="small" style={{ color: "var(--warn)" }}>A file wrote something here that does not fit these fields. Saving leaves it out, so add it below if it matters.</p>}
      <button type="button" className="btn sm" style={{ alignSelf: "flex-start" }} disabled={rows.length >= 500} onClick={() => onChange([...rows, {}])}><Plus size={13} /> Add one</button>
    </div>
  );
}

/** Chooses a field of the property that a condition is about. Nothing means any of them. */
export function PartOf({ kind, value, onChange }: { kind?: string | null; value: string; onChange: (part: string) => void }) {
  return !isGroups(kind) ? null : <select className="input" style={{ width: 130 }} aria-label="Field" value={value} onChange={(e) => onChange(e.target.value)}><option value="">any field</option>{fieldsOf(kind).map((f) => <option key={f.name}>{f.name}</option>)}</select>;
}
