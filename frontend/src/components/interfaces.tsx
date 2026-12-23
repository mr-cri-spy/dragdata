import { useState } from "react";
import { Link } from "react-router-dom";
import { Pencil, Plus, Sparkles, Trash2 } from "lucide-react";
import { del, put, type NodeView } from "../api";
import type { ObjectType } from "../pages/Ontology";
import { show } from "../format";
import { Async, Badge, Empty, Field, Modal, TypeChip, useAction, useApi } from "./ui";

interface Prop { name: string; type: string; required: boolean; source?: string }
interface Covers { object_type_id: string; properties: Record<string, string>; source?: string }
interface Definition { name: string; description: string; extends?: string[]; properties: Prop[]; implementations: Covers[] }
/** `properties` and `implementations` include what comes from other interfaces. `own` is what is written on this one. */
export interface Interface extends Definition { id: string; version: number; extends: string[]; own: { properties: Prop[]; implementations: Covers[] }; problem: string | null }
const KINDS: [string, string][] = [["text", "Text"], ["decimal", "Number"], ["integer", "Whole number"], ["date", "Date"], ["datetime", "Date and time"], ["boolean", "Yes or no"], ["email", "Email"]];

export function InterfacesPanel({ ws, items, types, canEdit, onChanged }: { ws: string; items: Interface[]; types: ObjectType[]; canEdit: boolean; onChanged: () => void }) {
  const usable = types.filter((t) => t.status !== "rejected");
  const nameOf = (id: string) => types.find((t) => t.id === id)?.name ?? "Removed type";
  const idea = useApi<{ suggestion: Definition | null }>(canEdit ? `/workspaces/${ws}/ontology/interfaces/suggestion` : null, [ws, canEdit, items.length]);
  const [editing, setEditing] = useState<{ from: Definition; isNew: boolean } | null>(null);
  const [showing, setShowing] = useState<Interface | null>(null);
  const { run, busy } = useAction();
  const blank: Definition = { name: "", description: "", properties: [{ name: "name", type: "text", required: true }], implementations: [] };
  const suggestion = idea.data?.suggestion;
  return (
    <div className="stack">
      <div className="row between wrap">
        <p className="small muted" style={{ margin: 0, maxWidth: 640 }}>An interface is one shape that several types share. For example, Party can cover customers and suppliers, so one search, question or metric reads both. An interface can extend another one and add to it.</p>
        {canEdit && usable.length > 0 && <button className="btn primary" onClick={() => setEditing({ from: blank, isNew: true })}><Plus size={14} /> New interface</button>}
      </div>
      {suggestion && (
        <div className="panel" data-testid="interface-idea"><div className="panel-head">
          <div><h3 className="row"><Sparkles size={15} aria-hidden /> {suggestion.name}, from {suggestion.implementations.map((i) => nameOf(i.object_type_id)).join(" and ")}</h3>
            <p className="small muted">These types all hold a name and contact details. Shared: {suggestion.properties.map((p) => p.name).join(", ")}. Worked out from the property names, without an AI model.</p></div>
          <button className="btn" onClick={() => setEditing({ from: suggestion, isNew: true })}>Look and add</button>
        </div></div>
      )}
      {items.length === 0 && !suggestion && <div className="panel"><Empty title="No interfaces yet" /></div>}
      {items.map((it) => (
        <section key={it.id} className="panel" aria-label={`Interface ${it.name}`} data-testid="interface">
          <div className="panel-head">
            <div><h3>{it.name} <span className="xs faint">v{it.version}</span>{it.extends.length > 0 && <span className="small muted"> extends {items.filter((x) => it.extends.includes(x.id)).map((x) => x.name).join(" and ")}</span>}</h3>{it.description && <p className="small muted">{it.description}</p>}</div>
            <span className="row">
              {!it.problem && <button className="btn sm" onClick={() => setShowing(it)}>See the objects</button>}
              {canEdit && <button className="btn sm ghost icon" aria-label={`Edit ${it.name}`} onClick={() => setEditing({ from: { ...it, ...it.own }, isNew: false })}><Pencil size={13} /></button>}
              {canEdit && <button className="btn sm ghost icon" aria-label={`Delete ${it.name}`} disabled={busy} onClick={() => run(() => del(`/workspaces/${ws}/ontology/interfaces/${it.name}`), "Interface deleted").then((r) => { if (r) onChanged(); })}><Trash2 size={13} /></button>}
            </span>
          </div>
          {it.problem && <p className="panel-body small" style={{ color: "var(--warn)" }}>{it.problem}. Edit the interface to use it again.</p>}
          <div className="table-wrap"><table className="data">
            <thead><tr><th>{it.name}</th>{it.implementations.map((i) => <th key={i.object_type_id}><TypeChip name={nameOf(i.object_type_id)} />{i.source && <span className="xs faint"> through {i.source}</span>}</th>)}</tr></thead>
            <tbody>{it.properties.map((p) => (
              <tr key={p.name}><td>{p.name} {p.required && <Badge>required</Badge>}{p.source && <span className="xs faint"> from {p.source}</span>}</td>{it.implementations.map((i) => <td key={i.object_type_id} className="mono xs">{i.properties[p.name] ?? "–"}</td>)}</tr>
            ))}</tbody>
          </table></div>
        </section>
      ))}
      {editing && <Edit ws={ws} types={usable} others={items} start={editing.from} isNew={editing.isNew} onClose={() => setEditing(null)} onSaved={() => { setEditing(null); onChanged(); }} />}
      {showing && <Objects ws={ws} it={showing} onClose={() => setShowing(null)} />}
    </div>
  );
}

function Objects({ ws, it, onClose }: { ws: string; it: Interface; onClose: () => void }) {
  const state = useApi<{ total: number; items: (NodeView & { shared: Record<string, unknown> })[] }>(`/workspaces/${ws}/objects?type_id=${it.id}&size=100`, [ws, it.id]);
  return (
    <Modal title={it.name} onClose={onClose} wide>
      <Async state={state}>{(d) => <>
        <p className="small muted">{d.total} objects{d.total > d.items.length && `, showing the first ${d.items.length}`}.</p>
        <div className="table-wrap"><table className="data" data-testid="interface-objects">
          <thead><tr><th>Type</th>{it.properties.map((p) => <th key={p.name}>{p.name}</th>)}</tr></thead>
          <tbody>{d.items.map((o) => (
            <tr key={o.id}><td><Link to={`/w/${ws}/objects/${o.id}`}>{o.type}</Link></td>{it.properties.map((p) => <td key={p.name}>{show(o.shared[p.name])}</td>)}</tr>
          ))}</tbody>
        </table></div>
      </>}</Async>
    </Modal>
  );
}

function Edit({ ws, types, others, start, isNew, onClose, onSaved }: { ws: string; types: ObjectType[]; others: Interface[]; start: Definition; isNew: boolean; onClose: () => void; onSaved: () => void }) {
  const [name, setName] = useState(start.name);
  const [description, setDescription] = useState(start.description);
  const [props, setProps] = useState<Prop[]>(start.properties);
  // For each chosen type, the property that fills each row. Rows are matched by position, so renaming one keeps its choices.
  const [picked, setPicked] = useState<Record<string, string[]>>(Object.fromEntries(
    start.implementations.filter((i) => types.some((t) => t.id === i.object_type_id)).map((i) => [i.object_type_id, start.properties.map((p) => i.properties[p.name] ?? "")])));
  const options = others.filter((o) => o.name !== start.name && !o.extends.some((x) => others.find((y) => y.id === x)?.name === start.name));
  const [above, setAbove] = useState<string[]>(start.extends ?? []);
  const [filled, setFilled] = useState<Record<string, Record<string, string>>>({});
  const parents = others.filter((o) => above.includes(o.id));
  const inherited: Prop[] = [];
  for (const o of parents) for (const p of o.properties) {
    const same = inherited.find((x) => x.name === p.name);
    if (same) same.required ||= p.required; // required by one of them is required here
    else inherited.push({ ...p, source: p.source ?? o.name });
  }
  const before = others.filter((o) => start.extends?.includes(o.id)).flatMap((o) => o.properties.map((p) => p.name));
  // What fills an inherited property: what was chosen here, else what was saved, else what the other interface uses, else the same name.
  const filler = (t: ObjectType, name: string) => {
    const saved = start.implementations.find((i) => i.object_type_id === t.id);
    if (filled[t.id]?.[name] !== undefined) return filled[t.id][name];
    if (saved && before.includes(name)) return saved.properties[name] ?? "";
    return parents.map((o) => o.implementations.find((i) => i.object_type_id === t.id)?.properties[name]).find(Boolean)
      ?? t.properties.find((x) => x.name.toLowerCase() === name.toLowerCase())?.name ?? "";
  };
  const extend = (o: Interface, on: boolean) => {
    setAbove(on ? [...above, o.id] : above.filter((x) => x !== o.id));
    if (!on) return;
    const theirs = props.map((p) => o.properties.find((x) => x.name.toLowerCase() === p.name.toLowerCase()));
    const keep = theirs.map((x) => !x);
    // A row that is now inherited keeps the choices made on it, also None, unless the property is required.
    setFilled(Object.fromEntries([...new Set([...Object.keys(filled), ...Object.keys(picked)])].map((id) => [id, {
      ...filled[id], ...Object.fromEntries(theirs.flatMap((x, i) => (x && picked[id] && (picked[id][i] || !x.required) ? [[x.name, picked[id][i]]] : []))) }])));
    setProps(props.filter((_, i) => keep[i]));
    setPicked(Object.fromEntries(Object.entries(picked).map(([id, row]) => [id, row.filter((_, i) => keep[i])])));
  };
  const { run, busy } = useAction();
  const chosen = types.filter((t) => picked[t.id]);
  const toggle = (id: string, on: boolean) => {
    const next = { ...picked };
    if (on) next[id] = props.map((p) => types.find((t) => t.id === id)?.properties.find((x) => x.name.toLowerCase() === p.name.toLowerCase())?.name ?? "");
    else delete next[id];
    setPicked(next);
  };
  const change = (i: number, c: Partial<Prop>) => setProps(props.map((p, j) => (j === i ? { ...p, ...c } : p)));
  const drop = (i: number) => {
    setProps(props.filter((_, j) => j !== i));
    setPicked(Object.fromEntries(Object.entries(picked).map(([id, row]) => [id, row.filter((_, j) => j !== i)])));
  };
  const add = () => {
    setProps([...props, { name: "", type: "text", required: false }]);
    setPicked(Object.fromEntries(Object.entries(picked).map(([id, row]) => [id, [...row, ""]])));
  };
  const save = () => run(() => put(`/workspaces/${ws}/ontology/interfaces`, {
    name, description, extends: above, properties: props.map(({ name: n, type, required }) => ({ name: n, type, required })),
    implementations: chosen.map((t) => ({ object_type_id: t.id, properties: Object.fromEntries([...inherited.map((p) => [p.name, filler(t, p.name)]), ...props.map((p, i) => [p.name, picked[t.id][i]])].filter(([, v]) => v)) })),
  }), "Interface saved").then((r) => { if (r) onSaved(); });
  return (
    <Modal title={isNew ? "New interface" : `Edit ${start.name}`} onClose={onClose} wide footer={<>
      <button className="btn" onClick={onClose}>Cancel</button>
      <button className="btn primary" disabled={busy || !/^[A-Za-z][A-Za-z0-9]+$/.test(name) || !(props.length || above.length) || props.some((p) => !p.name)} onClick={save}>Save</button>
    </>}>
      <Field label="Name (letters and numbers, such as Party)"><input className="input" value={name} disabled={!isNew} onChange={(e) => setName(e.target.value)} /></Field>
      <Field label="Description (optional)"><input className="input" value={description} onChange={(e) => setDescription(e.target.value)} /></Field>
      {options.length > 0 && <div className="field stack tight"><span>Extends (it gets their properties, and they cover its types)</span>
        <div className="row wrap">{options.map((o) => <label key={o.id} className="check"><input type="checkbox" checked={above.includes(o.id)} onChange={(e) => extend(o, e.target.checked)} /> {o.name}</label>)}</div>
      </div>}
      <div className="field stack tight"><span>Types it covers</span>
        <div className="row wrap">{types.map((t) => <label key={t.id} className="check"><input type="checkbox" checked={!!picked[t.id]} onChange={(e) => toggle(t.id, e.target.checked)} /> {t.name}</label>)}</div>
      </div>
      <div className="table-wrap"><table className="data">
        <thead><tr><th>Shared property</th><th>Kind</th><th>Required</th>{chosen.map((t) => <th key={t.id}>{t.name}</th>)}<th /></tr></thead>
        <tbody>{inherited.map((p) => (
          <tr key={`from-${p.name}`}>
            <td>{p.name} <span className="xs faint">from {p.source}</span></td><td>{KINDS.find(([v]) => v === p.type)?.[1]}</td><td>{p.required ? "Yes" : "No"}</td>
            {chosen.map((t) => <td key={t.id}><select className="input" aria-label={`${p.name} in ${t.name}`} value={filler(t, p.name)} onChange={(e) => setFilled({ ...filled, [t.id]: { ...filled[t.id], [p.name]: e.target.value } })}>
              <option value="">None</option>{t.properties.map((x) => <option key={x.name}>{x.name}</option>)}</select></td>)}
            <td />
          </tr>
        ))}{props.map((p, i) => (
          <tr key={i}>
            <td><input className="input" style={{ width: 130 }} aria-label={`Shared property ${i + 1}`} value={p.name} onChange={(e) => change(i, { name: e.target.value })} /></td>
            <td><select className="input" aria-label={`Kind of ${p.name}`} value={p.type} onChange={(e) => change(i, { type: e.target.value })}>{KINDS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></td>
            <td><input type="checkbox" aria-label={`${p.name} is required`} checked={p.required} onChange={(e) => change(i, { required: e.target.checked })} /></td>
            {chosen.map((t) => <td key={t.id}><select className="input" aria-label={`${p.name} in ${t.name}`} value={picked[t.id][i]} onChange={(e) => setPicked({ ...picked, [t.id]: picked[t.id].map((v, j) => (j === i ? e.target.value : v)) })}>
              <option value="">None</option>{t.properties.map((x) => <option key={x.name}>{x.name}</option>)}</select></td>)}
            <td><button type="button" className="btn sm ghost icon" aria-label={`Remove ${p.name}`} onClick={() => drop(i)}><Trash2 size={13} /></button></td>
          </tr>
        ))}</tbody>
      </table></div>
      <button type="button" className="btn sm" style={{ alignSelf: "flex-start" }} onClick={add}><Plus size={13} /> Add a property</button>
    </Modal>
  );
}
