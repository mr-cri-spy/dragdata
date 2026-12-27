import { useState } from "react";
import { Link } from "react-router-dom";
import { Pencil, Plus, Sparkles, Trash2 } from "lucide-react";
import { del, put, type NodeView } from "../api";
import type { ObjectType } from "../pages/Ontology";
import { Value, useFormats } from "../values";
import { waysFrom } from "../ways";
import { Async, Badge, Empty, Field, Modal, TypeChip, useAction, useApi, useToast } from "./ui";

interface Prop { name: string; type: string; required: boolean; source?: string }
interface OwnLink { link_type_id: string; direction: "out" | "in" }
interface Covers { object_type_id: string; properties: Record<string, string>; links?: Record<string, OwnLink>; source?: string }
/** A rule that is not there has its usual value: leads anywhere, any number, and every type has it. */
interface Rules { to?: string | null; one?: boolean; required?: boolean }
interface SharedLink extends Rules { name: string; source?: string }
type LinkTypes = Parameters<typeof waysFrom>[2];
interface Definition { name: string; description: string; extends?: string[]; properties: Prop[]; links?: SharedLink[]; implementations: Covers[] }
/** `properties` and `implementations` include what comes from other interfaces. `own` is what is written on this one. */
export interface Interface extends Definition { id: string; version: number; extends: string[]; links: SharedLink[]; implementations: (Covers & { links: Record<string, OwnLink> })[]; own: { properties: Prop[]; links: SharedLink[]; implementations: Covers[] }; problem: string | null }
export const KINDS: [string, string][] = [["text", "Text"], ["decimal", "Number"], ["integer", "Whole number"], ["date", "Date"], ["datetime", "Date and time"], ["boolean", "Yes or no"], ["email", "Email"]];

export function InterfacesPanel({ ws, items, types, links, canEdit, onChanged }: { ws: string; items: Interface[]; types: ObjectType[]; links: LinkTypes; canEdit: boolean; onChanged: () => void }) {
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
        <p className="small muted" style={{ margin: 0, maxWidth: 640 }}>An interface is one shape that several types share. For example, Party can cover customers and suppliers, so one search, question or metric reads both. It can also name a link they share, so one metric or action follows the invoices of customers and the bills of suppliers. An interface can extend another one and add to it.</p>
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
            ))}{it.links.map((l) => (
              <tr key={`link ${l.name}`}><td>{l.name} <Badge tone="info">link</Badge> <span className="xs faint">{rulesInWords(l, (id) => items.find((x) => x.id === id)?.name ?? nameOf(id))}</span>{l.source && <span className="xs faint"> from {l.source}</span>}</td>{it.implementations.map((i) => <td key={i.object_type_id} className="small">{waysFrom({ id: i.object_type_id }, types, links).find((w) => w.value === wayOf(i.links[l.name]))?.label ?? "–"}</td>)}</tr>
            ))}</tbody>
          </table></div>
        </section>
      ))}
      {editing && <Edit ws={ws} links={links} types={usable} others={items} start={editing.from} isNew={editing.isNew} onClose={() => setEditing(null)} onSaved={() => { setEditing(null); onChanged(); }} />}
      {showing && <Objects ws={ws} it={showing} onClose={() => setShowing(null)} />}
    </div>
  );
}

function Objects({ ws, it, onClose }: { ws: string; it: Interface; onClose: () => void }) {
  const state = useApi<{ total: number; items: (NodeView & { shared: Record<string, unknown> })[] }>(`/workspaces/${ws}/objects?type_id=${it.id}&size=100`, [ws, it.id]);
  const formatOf = useFormats(ws, state.data);
  return (
    <Modal title={it.name} onClose={onClose} wide>
      <Async state={state}>{(d) => <>
        <p className="small muted">{d.total} objects{d.total > d.items.length && `, showing the first ${d.items.length}`}.</p>
        <div className="table-wrap"><table className="data" data-testid="interface-objects">
          <thead><tr><th>Type</th>{it.properties.map((p) => <th key={p.name}>{p.name}</th>)}</tr></thead>
          <tbody>{d.items.map((o) => (
            <tr key={o.id}><td><Link to={`/w/${ws}/objects/${o.id}`}>{o.type}</Link></td>{it.properties.map((p) => <td key={p.name}><Value v={o.shared[p.name]} f={formatOf(it.id, p.name)} /></td>)}</tr>
          ))}</tbody>
        </table></div>
      </>}</Async>
    </Modal>
  );
}

const rulesInWords = (l: Rules, nameOf: (id: string) => string) =>
  [l.to && `leads to ${nameOf(l.to)}`, l.one && "at most one each", l.required === false && "optional"].filter(Boolean).join(", ");
const wayOf = (l?: OwnLink) => (l ? `${l.link_type_id}:${l.direction}` : "");

function Edit({ ws, types, links, others, start, isNew, onClose, onSaved }: { ws: string; types: ObjectType[]; links: LinkTypes; others: Interface[]; start: Definition; isNew: boolean; onClose: () => void; onSaved: () => void }) {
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
    // The rules of the other interface take the place of the ones written here, so none may be lost without a word.
    const looser = on && shared.find((l) => o.links.some((x) => x.name.toLowerCase() === l.name.toLowerCase()
      && ((l.one && !x.one) || (l.to && l.to !== x.to) || (l.required !== false && x.required === false))));
    if (looser) { toast(`${o.name} also has the link ${looser.name}, with looser rules. Set the stricter rules on ${o.name}, or loosen them here first`); return; }
    setAbove(on ? [...above, o.id] : above.filter((x) => x !== o.id));
    if (!on) return;
    const theirs = props.map((p) => o.properties.find((x) => x.name.toLowerCase() === p.name.toLowerCase()));
    const keep = theirs.map((x) => !x);
    // A row that is now inherited keeps the choices made on it, also None, unless the property is required.
    setFilled(Object.fromEntries([...new Set([...Object.keys(filled), ...Object.keys(picked)])].map((id) => [id, {
      ...filled[id], ...Object.fromEntries(theirs.flatMap((x, i) => (x && picked[id] && (picked[id][i] || !x.required) ? [[x.name, picked[id][i]]] : []))) }])));
    setProps(props.filter((_, i) => keep[i]));
    setPicked(Object.fromEntries(Object.entries(picked).map(([id, row]) => [id, row.filter((_, i) => keep[i])])));
    const inheritedLink = (name: string) => o.links.find((x) => x.name.toLowerCase() === name.toLowerCase())?.name;
    setFilledWays({ ...filledWays, ...Object.fromEntries(shared.flatMap((l) => Object.entries(inheritedLink(l.name) ? l.ways : {}).filter(([, v]) => v).map(([id, v]) => [`${id} ${inheritedLink(l.name)}`, v]))) });
    setShared(shared.filter((l) => !inheritedLink(l.name)));
  };
  // A shared link has one choice for each type: the way that type follows it.
  const [shared, setShared] = useState<(Rules & { name: string; ways: Record<string, string> })[]>((start.links ?? []).map((l) => ({
    name: l.name, to: l.to, one: l.one, required: l.required, ways: Object.fromEntries(start.implementations.map((i) => [i.object_type_id, wayOf(i.links?.[l.name])])) })));
  const [filledWays, setFilledWays] = useState<Record<string, string>>({});  // by "<type id> <link>"
  const inheritedLinks = [...new Map(parents.flatMap((o) => o.links.map((l) => [l.name, { ...l, source: l.source ?? o.name }]))).values()].map((l) => {
    const all = parents.flatMap((o) => o.links.filter((x) => x.name === l.name)); // what any of them asks for is asked for here
    return { ...l, to: all.find((x) => x.to)?.to, one: all.some((x) => x.one), required: all.some((x) => x.required !== false) };
  });
  const wayFor = (t: ObjectType, name: string) => filledWays[`${t.id} ${name}`] ?? wayOf([start, ...parents]
    .map((o) => o.implementations.find((i) => i.object_type_id === t.id)?.links?.[name]).find(Boolean));
  const linkRows = [
    ...inheritedLinks.map((l) => ({ ...l, way: (t: ObjectType) => wayFor(t, l.name), pick: (t: ObjectType, v: string) => setFilledWays({ ...filledWays, [`${t.id} ${l.name}`]: v }), i: -1 })),
    ...shared.map((l, i) => ({ ...l, source: "", way: (t: ObjectType) => l.ways[t.id] ?? "", pick: (t: ObjectType, v: string) => setShared(shared.map((x, j) => (j === i ? { ...x, ways: { ...x.ways, [t.id]: v } } : x))), i })),
  ];
  const rule = (i: number, c: Rules) => setShared(shared.map((x, j) => (j === i ? { ...x, ...c } : x)));
  const nameOf = (id: string) => [...others, ...types].find((x) => x.id === id)?.name ?? "Removed type";
  const { run, busy } = useAction();
  const toast = useToast();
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
    name, description, extends: above, links: shared.map((l) => ({ name: l.name, to: l.to || null, one: !!l.one, required: l.required !== false })), properties: props.map(({ name: n, type, required }) => ({ name: n, type, required })),
    implementations: chosen.map((t) => ({ object_type_id: t.id, properties: Object.fromEntries([...inherited.map((p) => [p.name, filler(t, p.name)]), ...props.map((p, i) => [p.name, picked[t.id][i]])].filter(([, v]) => v)),
      links: Object.fromEntries(linkRows.filter((l) => l.way(t)).map((l) => { const [link_type_id, direction] = l.way(t).split(":"); return [l.name, { link_type_id, direction }]; })) })),
  }), "Interface saved").then((r) => { if (r) onSaved(); });
  return (
    <Modal title={isNew ? "New interface" : `Edit ${start.name}`} onClose={onClose} wide footer={<>
      <button className="btn" onClick={onClose}>Cancel</button>
      <button className="btn primary" disabled={busy || !/^[A-Za-z][A-Za-z0-9]+$/.test(name) || !(props.length || above.length) || props.some((p) => !p.name) || shared.some((l) => !/^[A-Za-z][A-Za-z0-9]*$/.test(l.name))} onClick={save}>Save</button>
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
      {linkRows.length > 0 && <div className="table-wrap"><table className="data" data-testid="shared-links">
        <thead><tr><th>Shared link</th><th>Leads to</th><th>Only one</th><th>Required</th>{chosen.map((t) => <th key={t.id}>{t.name}</th>)}<th /></tr></thead>
        <tbody>{linkRows.map((l) => (
          <tr key={l.i < 0 ? `from-${l.name}` : l.i}>
            <td>{l.i < 0 ? <>{l.name} <span className="xs faint">from {l.source}</span></> : <input className="input" style={{ width: 130 }} placeholder="documents" aria-label={`Shared link ${l.i + 1}`} value={l.name} onChange={(e) => setShared(shared.map((x, j) => (j === l.i ? { ...x, name: e.target.value } : x)))} />}</td>
            {l.i < 0 ? <><td className="small">{l.to ? nameOf(l.to) : "Anything"}</td><td>{l.one ? "Yes" : "No"}</td><td>{l.required !== false ? "Yes" : "No"}</td></> : <>
              <td><select className="input" aria-label={`Where ${l.name} leads`} value={l.to ?? ""} onChange={(e) => rule(l.i, { to: e.target.value || null })}>
                <option value="">Anything</option>
                {others.length > 0 && <optgroup label="Interfaces">{others.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}</optgroup>}
                <optgroup label="Types">{types.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}</optgroup></select></td>
              <td><input type="checkbox" aria-label={`At most one of ${l.name} for each object`} checked={!!l.one} onChange={(e) => rule(l.i, { one: e.target.checked })} /></td>
              <td><input type="checkbox" aria-label={`${l.name} is required`} checked={l.required !== false} onChange={(e) => rule(l.i, { required: e.target.checked })} /></td></>}
            {chosen.map((t) => <td key={t.id}><select className="input" aria-label={`${l.name} of ${t.name}`} value={l.way(t)} onChange={(e) => l.pick(t, e.target.value)}>
              <option value="">{l.required === false ? "None" : "Choose…"}</option>{waysFrom(t, types, links).map((w) => <option key={w.value} value={w.value}>{w.label}</option>)}</select></td>)}
            <td>{l.i >= 0 && <button type="button" className="btn sm ghost icon" aria-label={`Remove the link ${l.name}`} onClick={() => setShared(shared.filter((_, j) => j !== l.i))}><Trash2 size={13} /></button>}</td>
          </tr>
        ))}</tbody>
      </table></div>}
      <button type="button" className="btn sm" style={{ alignSelf: "flex-start" }} onClick={() => setShared([...shared, { name: "", ways: Object.fromEntries(chosen.map((t) => { const w = waysFrom(t, types, links); return [t.id, w.length === 1 ? w[0].value : ""]; })) }])}><Plus size={13} /> Add a link</button>
    </Modal>
  );
}
