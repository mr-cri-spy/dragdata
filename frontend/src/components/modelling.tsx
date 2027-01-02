/** Object types, properties and links that a person writes down. Files that come later follow them. */
import { useRef, useState } from "react";
import { useParams } from "react-router-dom";
import { Plus, Search, Trash2 } from "lucide-react";
import { del, draftOf, get, patch, post, put } from "../api";
import type { LinkType, ObjectType } from "../pages/Ontology";
import { KINDS as ONE } from "./interfaces";
import { FieldsEditor, GROUPS, fieldsOf, isGroups, lacks } from "./groups";
import { ChooseFolder, type Folders } from "./folders";
import { Field, Modal, useAction } from "./ui";

const KINDS: [string, string][] = [...ONE, ["place", "Place on a map"], ["area", "Area or line on a map"], ["file", "Attached file"], ["list of file", "Several attached files"], ["list of text", "List of texts"], ["list of decimal", "List of numbers"], ["list of date", "List of dates"], ["list of place", "List of places on a map"], [GROUPS, "List of groups of fields"]];
const inMenu = (kind: string) => (isGroups(kind) ? GROUPS : kind);
const NAME = /^[A-Za-z][A-Za-z0-9_]*$/;
/** "What we paid" becomes whatWePaid, as DataGram names the columns of a file. */
const asName = (s: string) => s.trim().split(/[^A-Za-z0-9_]+/).filter(Boolean).map((w, i) => i ? w[0].toUpperCase() + w.slice(1) : w[0].toLowerCase() + w.slice(1)).join("");
/** Types that DataGram fills in itself. */
export const FIXED = ["system", "domain_pack", "cashflow_domain_pack"];
interface Row { name: string; type: string; description: string }
const BLANK: Row = { name: "", type: "text", description: "" };

export function NewType({ folders, loose, onClose, onSaved }: { folders: Folders; loose: boolean; onClose: () => void; onSaved: () => void }) {
  const { ws = "" } = useParams();
  const [name, setName] = useState(""), [description, setDescription] = useState("");
  const [rows, setRows] = useState<Row[]>([{ ...BLANK }, { ...BLANK }]);
  const [folder, setFolder] = useState<string | null>(null);
  const [key, setKey] = useState(0), [title, setTitle] = useState<number | null>(1);
  const { run, busy } = useAction();
  const change = (i: number, x: Partial<Row>) => setRows(rows.map((r, j) => (j === i ? { ...r, ...x } : r)));
  const named = rows.map((r) => ({ ...r, name: asName(r.name) }));
  const filled = named.filter((r) => r.name);
  const twice = filled.find((r, i) => filled.findIndex((x) => x.name.toLowerCase() === r.name.toLowerCase()) !== i);
  const wrong = filled.find((r) => !NAME.test(r.name));
  const problem = twice ? `${twice.name} is there twice` : wrong ? `${wrong.name} has to start with a letter` : !named[key]?.name ? "Say which property identifies a record" : filled.map((r) => lacks(r.type)).find(Boolean) ?? null;
  const save = () => run(() => put(`/workspaces/${ws}/ontology/types${folder ? `?folder_id=${folder}` : ""}`, {
    name, description, key: named[key].name, title: title !== null && named[title]?.name ? named[title].name : null, properties: filled,
  }), "Object type added").then((r) => { if (r) onSaved(); });
  const drop = (i: number) => { setRows(rows.filter((_, j) => j !== i)); setKey(key === i ? 0 : key > i ? key - 1 : key); setTitle(title === null || title === i ? null : title > i ? title - 1 : title); };
  return (
    <Modal wide={rows.some((r) => isGroups(r.type))} title="New object type" onClose={onClose} footer={<>
      <button className="btn" onClick={onClose}>Cancel</button>
      <button className="btn primary" disabled={busy || !name.trim() || !!problem || (!loose && !folder)} onClick={save}>Add</button>
    </>}>
      <ChooseFolder folders={folders} value={folder} loose={loose} onChange={setFolder} />
      <Field label="What one of them is called (such as Asset)"><input className="input" maxLength={80} value={name} onChange={(e) => setName(e.target.value)} /></Field>
      <Field label="What it is (optional)"><input className="input" maxLength={2000} value={description} onChange={(e) => setDescription(e.target.value)} /></Field>
      <div className="table-wrap"><table className="data" data-testid="new-type-properties">
        <thead><tr><th>Property</th><th>Kind</th><th title="Two records with the same value are one record">Key</th><th title="What a record is called on every page">Title</th><th /></tr></thead>
        <tbody>{rows.map((r, i) => (
          <tr key={i}>
            <td><input className="input" aria-label={`Property ${i + 1}`} maxLength={80} placeholder={i === 0 ? "tag" : i === 1 ? "label" : ""} value={r.name} onChange={(e) => change(i, { name: e.target.value })} /></td>
            <td><select className="input" aria-label={`Kind of property ${i + 1}`} value={inMenu(r.type)} onChange={(e) => change(i, { type: e.target.value })}>{KINDS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select>{isGroups(r.type) && <FieldsEditor kind={r.type} onChange={(type) => change(i, { type })} />}</td>
            <td><input type="radio" name="key" aria-label={`Property ${i + 1} identifies it`} checked={key === i} onChange={() => setKey(i)} /></td>
            <td><input type="radio" name="title" aria-label={`Property ${i + 1} is its title`} checked={title === i} onChange={() => setTitle(i)} /></td>
            <td>{rows.length > 1 && <button className="btn sm ghost icon" aria-label={`Leave out property ${i + 1}`} onClick={() => drop(i)}><Trash2 size={13} /></button>}</td>
          </tr>
        ))}</tbody>
      </table></div>
      <div><button className="btn sm" disabled={rows.length >= 100} onClick={() => setRows([...rows, { ...BLANK }])}><Plus size={13} /> Property</button></div>
      {name.trim() && problem && <p className="small" style={{ color: "var(--warn)" }}>{problem}</p>}
      <p className="xs muted">Two records with the same value in the property that identifies them are one record. A file that comes later follows what you write here: its columns fill in the properties of the same name, and values are read as the kind you chose. A list is a cell such as “pump; spare”, and a list of groups one such as “Asha, 98200; Ravi, 98111”. An action can add records without a file.</p>
    </Modal>
  );
}

/** For a type whose files had no key that DataGram could tell: a person says which property it is, and the files are read again. */
export function ChooseKey({ type, onChanged }: { type: ObjectType; onChanged: () => void }) {
  const { ws = "" } = useParams();
  const [key, setKey] = useState(""), [unread, setUnread] = useState<string[]>([]);  // files that could not be read again
  const { run, busy } = useAction();
  const could = type.properties.filter((p) => !isGroups(p.type) && !p.type.startsWith("list of ") && p.type !== "file" && p.type !== "area" && p.visible_to === "viewer" && !p.labels.length);
  const save = () => run(async () => {
    const done = await patch<{ files?: { id: string; name: string }[] }>(`/workspaces/${ws}/ontology/types/${type.id}`, { key_property: key });
    const left: string[] = [];
    if (!draftOf(ws)) for (const f of done.files ?? []) await post(`/workspaces/${ws}/files/${f.id}/reprocess`).catch(() => left.push(f.name));
    setUnread(left);
    return done;
  }, `Each ${type.name} is identified by its ${key}`).then(() => { setKey(""); onChanged(); });
  if (type.key_property) return <>
    <span className="mono xs">{type.key_property}</span>
    {unread.length > 0 && <p className="xs" style={{ color: "var(--warn)" }} role="alert">Not read again yet: {unread.join(", ")}. Choose Reprocess for {unread.length === 1 ? "it" : "them"} on the Uploads page.</p>}
  </>;
  return <>
    <select className="input" style={{ height: 26 }} value="" disabled={busy} onChange={(e) => setKey(e.target.value)} aria-label={`Identity key for ${type.name}`}>
      <option value="">none (known by all it says)</option>
      {could.map((p) => <option key={p.name} value={p.name}>{p.name}</option>)}
    </select>
    {key && <Modal title={`Identify each ${type.name} by its ${key}?`} onClose={() => setKey("")} footer={<>
      <button className="btn" onClick={() => setKey("")}>Cancel</button>
      <button className="btn primary" disabled={busy} onClick={save}>Identify by {key}</button>
    </>}>
      <p className="small">Two rows with the same {key} are then one {type.name}, and one that changes in a later file stays the same record.</p>
      <p className="small muted">The files about it are read again. The records that are here now are replaced, and what they said before stays with the old ones. This cannot be changed later.</p>
      {draftOf(ws) && <p className="small muted">This is a draft. Once it is published, choose Reprocess on the Uploads page for the files about it.</p>}
    </Modal>}
  </>;
}

/** Adds a property to a type, or changes what one means and, while it has no values, its kind. */
export function PropertyForm({ type, property, onClose, onSaved }: { type: ObjectType; property?: ObjectType["properties"][number]; onClose: () => void; onSaved: () => void }) {
  const { ws = "" } = useParams();
  const [f, setF] = useState<Row>(property ? { name: property.name, type: property.type, description: property.description ?? "" } : BLANK);
  const { run, busy } = useAction();
  const name = property ? property.name : asName(f.name);
  const at = `/workspaces/${ws}/ontology/types/${type.id}/properties`;
  // A kind that only files give, such as a web address, can stay but not be chosen.
  const other = !KINDS.some(([k]) => k === inMenu(f.type)), lacking = lacks(f.type);
  const had = property ? fieldsOf(property.type) : [];
  const deletable = property?.declared && ![type.key_property, type.title_property].includes(property.name);
  return (
    <Modal title={property ? property.name : `New property of ${type.name}`} onClose={onClose} footer={<>
      {deletable && <button className="btn" style={{ marginRight: "auto" }} disabled={busy} onClick={() => run(() => del(`${at}/${name}`), `${name} deleted`).then((r) => { if (r) onSaved(); })}><Trash2 size={13} /> Delete</button>}
      <button className="btn" onClick={onClose}>Cancel</button>
      <button className="btn primary" disabled={busy || !property && !NAME.test(name) || !!lacking} onClick={() => run(() => put(at, { name, type: f.type, description: f.description }), property ? "Property saved" : `${name} added`).then((r) => { if (r) onSaved(); })}>{property ? "Save" : "Add"}</button>
    </>}>
      {!property && <Field label="Name"><input className="input" maxLength={80} placeholder="Warranty until" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>}
      {!property && f.name && name !== f.name && <p className="xs muted">It will be called {name || "…"}</p>}
      <Field label="Kind of value"><select className="input" value={inMenu(f.type)} onChange={(e) => setF({ ...f, type: e.target.value === GROUPS && property && isGroups(property.type) ? property.type : e.target.value })}>{other && <option value={f.type}>{f.type}</option>}{KINDS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></Field>
      {isGroups(f.type) && <div className="field"><span>Fields of each group</span><FieldsEditor kind={f.type} onChange={(type) => setF({ ...f, type })} /></div>}
      {isGroups(f.type) && lacking && <p className="small" style={{ color: "var(--warn)" }}>{lacking}</p>}
      <Field label="What it means (optional)"><input className="input" maxLength={1000} value={f.description} onChange={(e) => setF({ ...f, description: e.target.value })} /></Field>
      <p className="xs muted">{property ? other ? "Files decided this kind." : `The kind can change only while no record has a value.${had.length ? " Fields can always be added after the ones there are." : ""}` : "A later file with a column of this name fills it in, and so can an action."}</p>
    </Modal>
  );
}

export function NewLink({ types, onClose, onSaved }: { types: ObjectType[]; onClose: () => void; onSaved: () => void }) {
  const { ws = "" } = useParams();
  const live = types.filter((t) => t.status !== "rejected");
  const [f, setF] = useState({ source_type_id: live[0]?.id ?? "", target_type_id: live[1]?.id ?? live[0]?.id ?? "", name: "", description: "", column: "" });
  const { run, busy } = useAction();
  const called = (id: string) => live.find((t) => t.id === id)?.name ?? "";
  const fed = !FIXED.includes(live.find((t) => t.id === f.source_type_id)?.origin ?? "");
  return (
    <Modal title="New link" onClose={onClose} footer={<>
      <button className="btn" onClick={onClose}>Cancel</button>
      <button className="btn primary" disabled={busy || !f.name.trim() || !f.source_type_id || !f.target_type_id} onClick={() => run(() => put(`/workspaces/${ws}/ontology/links`, { ...f, column: fed && f.column.trim() ? f.column.trim() : null }), "Link added").then((r) => { if (r) onSaved(); })}>Add</button>
    </>}>
      <Field label="From"><select className="input" value={f.source_type_id} onChange={(e) => setF({ ...f, source_type_id: e.target.value })}>{live.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}</select></Field>
      <Field label="What the link says (such as held by)"><input className="input" maxLength={100} value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
      <Field label="To"><select className="input" value={f.target_type_id} onChange={(e) => setF({ ...f, target_type_id: e.target.value })}>{live.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}</select></Field>
      {fed && <Field label={`Column that says so in a file about ${called(f.source_type_id)} (optional)`}><input className="input" maxLength={100} placeholder="owner" value={f.column} onChange={(e) => setF({ ...f, column: e.target.value })} /></Field>}
      <Field label="Why it is there (optional)"><input className="input" maxLength={1000} value={f.description} onChange={(e) => setF({ ...f, description: e.target.value })} /></Field>
      <p className="xs muted">{fed ? `The column has to hold what identifies each ${called(f.target_type_id)}. ` : ""}People and actions can also link two records themselves. Files that are here already are read this way once you reprocess them.</p>
    </Modal>
  );
}

interface Suggested { name: string; source_type_id: string; source: string; property: string; target_type_id: string; target: string; key: string; target_property: string | null; found: number; looked_at: number; examples: string[] }

/** Looks for properties whose values are what identifies other records, such as the bill number in a list of dues. */
export function FindLinks({ ws, onAdded }: { ws: string; onAdded: () => void }) {
  const [found, setFound] = useState<Suggested[] | null>(null);
  const turn = useRef(0);  // only the newest answer counts
  const { run, busy } = useAction();
  const look = () => { const mine = ++turn.current; return get<{ items: Suggested[] }>(`/workspaces/${ws}/ontology/links/suggestions`).then((r) => { if (mine === turn.current) setFound(r.items); return r; }); };
  const add = (s: Suggested) => run(async () => {
    const done = await put<{ linked?: number }>(`/workspaces/${ws}/ontology/links`, { name: s.name, source_type_id: s.source_type_id, target_type_id: s.target_type_id, property: s.property, target_property: s.target_property, description: `The ${s.property} of a ${s.source} is the ${s.key} of a ${s.target}` });
    await look().catch(() => setFound(null));
    return done;
  }, `${s.name} added`).then((r) => { if (r) onAdded(); });
  return (
    <div className="panel">
      <div className="panel-head"><h2>Links hidden in the values</h2><button className="btn sm" disabled={busy} onClick={() => run(look)}><Search size={13} /> Find links</button></div>
      {found === null ? <p className="small muted" style={{ padding: "0 16px 14px" }}>Files often name the same bill or party differently. This looks for values that identify records of another type, or that only one of them has, such as a GSTIN.</p>
        : found.length === 0 ? <p className="small muted" style={{ padding: "0 16px 14px" }} role="status">No values that match the records of another type.</p>
        : <div className="table-wrap"><table className="data">
          <thead><tr><th>This value</th><th>Names this record</th><th>How sure</th><th>Examples</th><th><span className="sr-only">Add</span></th></tr></thead>
          <tbody>{found.map((s) => <tr key={`${s.source_type_id} ${s.property} ${s.target_type_id}`}>
            <td>{s.source} <span className="mono xs">{s.property}</span></td>
            <td>{s.target} <span className="mono xs">{s.key}</span></td>
            <td className="small">{s.found} of {s.looked_at} values are there</td>
            <td className="small muted">{s.examples.join(", ")}</td>
            <td><button className="btn sm primary" disabled={busy} aria-label={`Link ${s.source} ${s.property} to ${s.target}`} onClick={() => add(s)}><Plus size={13} /> Link</button></td>
          </tr>)}</tbody>
        </table></div>}
    </div>
  );
}

/** Deletes a link type that never joined two records, or one that only values made. */
export function DeleteLink({ link, onDeleted }: { link: LinkType; onDeleted: () => void }) {
  const { ws = "" } = useParams();
  const { run, busy } = useAction();
  return <button className="btn sm ghost icon" aria-label={`Delete the link ${link.name}`} title="Delete" disabled={busy} onClick={() => run(() => del(`/workspaces/${ws}/ontology/links/${link.id}`), `${link.name} deleted`).then((r) => { if (r) onDeleted(); })}><Trash2 size={13} /></button>;
}

/** Deletes a type that never had a record. */
export function DeleteType({ type, onDeleted }: { type: ObjectType; onDeleted: () => void }) {
  const { ws = "" } = useParams();
  const { run, busy } = useAction();
  return <button className="btn sm ghost" disabled={busy} onClick={() => run(() => del(`/workspaces/${ws}/ontology/types/${type.id}`), `${type.name} deleted`).then((r) => { if (r) onDeleted(); })}><Trash2 size={13} /> Delete</button>;
}
