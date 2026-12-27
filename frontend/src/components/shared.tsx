/** Shared properties: one property that several object types have, with one name and one meaning, changed in one place. */
import { useState } from "react";
import { Pencil, Plus, Trash2 } from "lucide-react";
import { del, put } from "../api";
import type { ObjectType } from "../pages/Ontology";
import { KINDS } from "./interfaces";
import { leftOver } from "./rename";
import { Empty, Field, Modal, TypeChip, useAction, useToast } from "./ui";

export interface SharedProperty { id: string; name: string; type: string; description: string; used_by: string[]; problem: string | null }
interface Start { was?: string; name: string; type: string; description: string; picked: Record<string, string> }

const live = (types: ObjectType[]) => types.filter((t) => t.status !== "rejected");

/** Properties that several types have under one name and that nobody shared yet. Identity keys are left out, as those say which record it is. */
function alike(types: ObjectType[], items: SharedProperty[]): Start[] {
  const found = new Map<string, Start>();
  for (const t of live(types)) for (const p of t.properties) {
    if (p.name === t.key_property || items.some((s) => s.name === p.name)) continue;
    const at = `${p.name} ${p.type}`, start = found.get(at) ?? { name: p.name, type: KINDS.some(([k]) => k === p.type) ? p.type : "text", description: "", picked: {} };
    start.picked[t.id] = p.name;
    found.set(at, start);
  }
  return [...found.values()].filter((s) => Object.keys(s.picked).length > 1).sort((a, b) => Object.keys(b.picked).length - Object.keys(a.picked).length || a.name.localeCompare(b.name));
}

function Edit({ ws, types, start, onClose, onSaved }: { ws: string; types: ObjectType[]; start: Start; onClose: () => void; onSaved: () => void }) {
  const [f, setF] = useState(start);
  const { run, busy } = useAction();
  const toast = useToast();
  // One that no longer fits stays in the list until a person takes it off, instead of leaving without a word.
  const gone = (t: ObjectType) => t.status === "rejected" ? "no longer in the ontology" : start.was && start.picked[t.id] === start.was && !t.properties.some((p) => p.name === start.was) ? `has no ${start.was} any more` : null;
  const chosen = types.filter((t) => f.picked[t.id]);
  const renamed = chosen.filter((t) => f.picked[t.id] !== f.name.trim());
  const save = () => run(() => put<{ updated?: string[] }>(`/workspaces/${ws}/ontology/shared-properties`, {
    name: f.name.trim(), ...(start.was ? { was: start.was } : {}), type: f.type, description: f.description, used_by: chosen.map((t) => ({ object_type_id: t.id, property: f.picked[t.id] })),
  }), "Shared property saved").then((r) => { if (r) { onSaved(); const left = leftOver(r); if (left) toast(left, true); } });
  return (
    <Modal title={start.was ? `Edit ${start.was}` : "New shared property"} onClose={onClose} footer={<>
      <button className="btn" onClick={onClose}>Cancel</button>
      <button className="btn primary" disabled={busy || !/^[A-Za-z][A-Za-z0-9_]*$/.test(f.name.trim()) || chosen.length === 0} onClick={save}>Save</button>
    </>}>
      <Field label="Name (letters, digits and underscores, such as startDate)"><input className="input" maxLength={80} value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
      <Field label="What it means (optional)"><input className="input" maxLength={1000} placeholder="The day the person began working" value={f.description} onChange={(e) => setF({ ...f, description: e.target.value })} /></Field>
      <Field label="Kind of value"><select className="input" value={f.type} onChange={(e) => setF({ ...f, type: e.target.value })}>{KINDS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></Field>
      <div className="table-wrap"><table className="data" data-testid="shared-types">
        <thead><tr><th>Object type</th><th>Its property</th></tr></thead>
        <tbody>{types.map((t) => (
          <tr key={t.id}><td>{t.name}{gone(t) && <div className="xs" style={{ color: "var(--warn)" }}>{gone(t)}</div>}</td><td><select className="input" aria-label={`Property of ${t.name}`} value={f.picked[t.id] ?? ""} onChange={(e) => setF({ ...f, picked: { ...f.picked, [t.id]: e.target.value } })}>
            <option value="">Does not use it</option>{gone(t) && start.was && !t.properties.some((p) => p.name === start.was) && <option>{start.was}</option>}{t.properties.map((p) => <option key={p.name}>{p.name}</option>)}</select></td></tr>
        ))}</tbody>
      </table></div>
      {f.name.trim() && renamed.length > 0 && <p className="small">{renamed.map((t) => `${f.picked[t.id]} of ${t.name}`).join(" and ")} will be renamed to {f.name.trim()}. Metrics, rules, formulas, actions and later files follow.</p>}
      <p className="xs muted">No value changes. Who may see it is then the same on all of these types: the strictest limit and every security label that one of them has.</p>
    </Modal>
  );
}

export function SharedPropertiesPanel({ ws, items, types, canEdit, onChanged }: { ws: string; items: SharedProperty[]; types: ObjectType[]; canEdit: boolean; onChanged: () => void }) {
  const [editing, setEditing] = useState<Start | null>(null);
  const { run, busy } = useAction();
  const usable = live(types), ideas = canEdit ? alike(types, items) : [];
  return (
    <div className="stack">
      <div className="row between wrap">
        <p className="small muted" style={{ margin: 0, maxWidth: 640 }}>A shared property is one property that several types have, such as the phone number of customers and suppliers. Its name, its meaning and who may see it are changed here, once for all of them. The values stay with each record.</p>
        {canEdit && usable.length > 0 && <button className="btn primary" onClick={() => setEditing({ name: "", type: "text", description: "", picked: {} })}><Plus size={14} /> New shared property</button>}
      </div>
      {ideas.length > 0 && (
        <div className="panel"><div className="panel-body stack tight">
          <span className="small muted">These have the same name on several types. Share the ones that mean the same.</span>
          <div className="row wrap" data-testid="shared-ideas">{ideas.slice(0, 6).map((s) => <button key={`${s.name} ${s.type}`} className="btn sm" onClick={() => setEditing(s)}>{s.name} <span className="muted">({usable.filter((t) => s.picked[t.id]).slice(0, 3).map((t) => t.name).join(", ")}{Object.keys(s.picked).length > 3 && ` and ${Object.keys(s.picked).length - 3} more`})</span></button>)}</div>
        </div></div>
      )}
      <div className="panel">{items.length === 0 ? <Empty title="No shared properties yet" /> : (
        <div className="table-wrap"><table className="data" data-testid="shared-properties">
          <thead><tr><th>Property</th><th>Kind</th><th>Used by</th><th /></tr></thead>
          <tbody>{items.map((s) => (
            <tr key={s.id}>
              <td><strong>{s.name}</strong>{s.description && <div className="small muted">{s.description}</div>}{s.problem && <div className="small" style={{ color: "var(--warn)" }}>{s.problem}</div>}</td>
              <td className="small">{KINDS.find(([v]) => v === s.type)?.[1]}</td>
              <td><span className="row wrap">{types.filter((t) => s.used_by.includes(t.id)).map((t) => <TypeChip key={t.id} name={t.name} />)}</span></td>
              <td>{canEdit && <span className="row nowrap">
                <button className="btn sm ghost icon" aria-label={`Edit ${s.name}`} onClick={() => setEditing({ ...s, was: s.name, picked: Object.fromEntries(s.used_by.map((id) => [id, s.name])) })}><Pencil size={13} /></button>
                <button className="btn sm ghost icon" aria-label={`Stop sharing ${s.name}`} title="Stop sharing. Each type keeps the property." disabled={busy} onClick={() => run(() => del(`/workspaces/${ws}/ontology/shared-properties/${s.name}`), "Each type now has it as its own property").then((r) => { if (r) onChanged(); })}><Trash2 size={13} /></button>
              </span>}</td>
            </tr>
          ))}</tbody>
        </table></div>
      )}</div>
      {editing && <Edit ws={ws} types={types.filter((t) => t.status !== "rejected" || editing.picked[t.id])} start={editing} onClose={() => setEditing(null)} onSaved={() => { setEditing(null); onChanged(); }} />}
    </div>
  );
}
