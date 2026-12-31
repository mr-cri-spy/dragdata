import { useState } from "react";
import { Tag, X } from "lucide-react";
import { FileRow, del, put } from "../api";
import { when } from "../format";
import { useFolders } from "./folders";
import { Async, Badge, Field, Modal, useAction, useApi } from "./ui";

interface Covered { object_type_id: string; type: string; property: string; chosen: boolean }
interface Said { email: string; reason: string; at: string; until: string }
interface Label { id: string | null; name: string; kinds: string[]; files: string[]; folders: string[]; types: string[]; whole: string[]; covers: Covered[]; not_covered: { type: string; property: string }[]; people: string[]; keepers: string[]; may_change: boolean; reason_hours: number; reasons: Said[] }
interface Labels { items: Label[]; kinds: { kind: string; title: string }[] }
interface Person { id: string; email: string; role: string }
interface TypeRow { id: string; name: string; key_property: string | null; title_property: string | null; properties: { name: string }[] }

/** Security labels: who may see salaries, bank accounts and the like, whatever their role. */
export function LabelsPanel({ ws, people, onSaved }: { ws: string; people: Person[]; onSaved: () => void }) {
  const state = useApi<Labels>(`/workspaces/${ws}/labels`, [ws]);
  const [editing, setEditing] = useState<Label | null>(null);
  const folders = useFolders(ws);
  const inIt = (l: Label) => folders.data ? folders.items.filter((f) => l.folders.includes(f.id)).map((f) => f.path).join(", ") : l.folders.length;
  const all = (l: Label) => l.types.includes("*");
  const email = (id: string) => people.find((x) => x.id === id)?.email ?? "";
  return (
    <section className="panel" aria-label="Security labels">
      <div className="panel-head"><h2 className="row"><Tag size={15} /> Security labels</h2>
        <button className="btn sm" onClick={() => setEditing({ id: null, name: "", kinds: [], files: [], folders: [], types: [], whole: [], covers: [], not_covered: [], people: [], keepers: [], may_change: true, reason_hours: 0, reasons: [] })}>New label</button>
      </div>
      <Async state={state}>
        {(d) => (
          <>
            {d.items.length === 0 ? (
              <p className="panel-body small muted">Put a label such as “Payroll” on salaries or bank accounts, on a whole file, or on a whole kind of record. Then only owners and the people who hold the label see those values, also in files you add later. Agents never hold one.</p>
            ) : (
              <div className="table-wrap"><table className="data">
                <thead><tr><th>Label</th><th>Covers</th><th>Who holds it</th><th /></tr></thead>
                <tbody>{d.items.map((l) => (
                  <tr key={l.id}>
                    <td><Badge tone="warn">{l.name}</Badge></td>
                    <td className="small">{l.whole.length > 0 && <div>{all(l) ? "The whole workspace" : `Every ${l.whole.slice(0, 4).join(", ")}${l.whole.length > 4 ? ` and ${l.whole.length - 4} more` : ""}, with its name`}</div>}{l.files.length > 0 && <div>{l.files.length === 1 ? "The file" : "The files"} {l.files.slice(0, 3).join(", ")}{l.files.length > 3 && ` and ${l.files.length - 3} more`}</div>}{l.folders.length > 0 && <div>{folders.data ? (l.folders.length === 1 ? "The folder " : "The folders ") : "Folders: "}{inIt(l)}</div>}{l.covers.length === 0 ? l.files.length === 0 && !l.folders.length && !l.types.length && <span className="muted">Nothing yet</span> : <>{l.covers.slice(0, 4).map((c) => `${c.type} ${c.property}`).join(", ")}{l.covers.length > 4 && ` and ${l.covers.length - 4} more`}</>}</td>
                    <td className="small">{!l.may_change ? <span className="muted">Only those who look after it know</span> : l.people.length === 0 ? <span className="muted">{l.keepers.length ? "Nobody" : "Only owners"}</span> : l.people.map(email).join(", ")}{l.keepers.length > 0 && <div className="muted">Looked after by {l.keepers.map(email).join(", ")}</div>}{l.reason_hours > 0 && <div className="muted">Asks for a reason{l.reasons.length > 0 && `, last given ${when(l.reasons[0].at)}`}</div>}</td>
                    <td className="num">{l.may_change && <button className="btn sm ghost" onClick={() => setEditing(l)} aria-label={`Change ${l.name}`}>Change</button>}</td>
                  </tr>
                ))}</tbody>
              </table></div>
            )}
            {editing && <Editor ws={ws} label={editing} kinds={d.kinds} people={people} onDone={() => { state.reload(); onSaved(); }} onClose={() => setEditing(null)} />}
          </>
        )}
      </Async>
    </section>
  );
}

function Editor({ ws, label, kinds: known, people, onDone, onClose }: { ws: string; label: Label; kinds: Labels["kinds"]; people: Person[]; onDone: () => void; onClose: () => void }) {
  const [name, setName] = useState(label.name);
  const [kinds, setKinds] = useState(label.kinds);
  const [files, setFiles] = useState(label.files);
  const [file, setFile] = useState("");
  const [inFolders, setInFolders] = useState(label.folders);
  const folders = useFolders(ws);
  const [whole, setWhole] = useState(label.types);
  const everything = whole.includes("*");
  const [props, setProps] = useState(label.covers.filter((c) => c.chosen).map((c) => ({ object_type_id: c.object_type_id, property: c.property })));
  const [held, setHeld] = useState(label.people);
  const [keepers, setKeepers] = useState(label.keepers);
  const [hours, setHours] = useState(label.reason_hours);
  const strict = keepers.length > 0;
  const holders = people.filter((p) => strict || p.role !== "owner" || held.includes(p.id));
  const types = useApi<{ object_types: TypeRow[] }>(`/workspaces/${ws}/ontology`, [ws]);
  const uploads = useApi<{ items: FileRow[] }>(`/workspaces/${ws}/files`, [ws]);
  const others = [...new Set(uploads.data?.items.map((f) => f.filename))].filter((n) => !files.includes(n)).sort();
  const addFile = () => { if (file.trim() && !files.includes(file.trim())) setFiles([...files, file.trim()]); setFile(""); };
  const { run, busy } = useAction();
  const done = (r: unknown) => { if (r) { onDone(); onClose(); window.dispatchEvent(new Event("datagram:labels")); } };
  const toggle = (list: string[], v: string, on: boolean) => on ? [...list, v] : list.filter((x) => x !== v);
  const byItself = label.covers.filter((c) => !c.chosen);
  const why = !name.trim() ? "Give the label a name" : !kinds.length && !props.length && !files.length && !inFolders.length && !whole.length ? "Choose what it covers" : file.trim() ? "Add the file you typed, or clear it" : "";
  const typeName = (id: string) => types.data?.object_types.find((t) => t.id === id)?.name ?? "";
  return (
    <Modal wide title={label.id ? `Label ${label.name}` : "New label"} onClose={onClose} footer={
      <>
        {why && <span className="small muted grow">{why}</span>}
        <button className="btn" onClick={onClose}>Cancel</button>
        <button className="btn primary" disabled={busy || !!why} onClick={() => run(() => put(`/workspaces/${ws}/labels`, { id: label.id, name, kinds, files, folders: inFolders, types: whole, properties: props, people: held, keepers, reason_hours: hours }), "Label saved").then(done)}>Save</button>
      </>
    }>
      <div className="stack">
        <Field label="Name"><input className="input" value={name} maxLength={60} placeholder="Payroll" onChange={(e) => setName(e.target.value)} /></Field>
        <div className="stack tight">
          <h3>Covers every column with</h3>
          <div className="row wrap">{known.map((k) => <label key={k.kind} className="check"><input type="checkbox" checked={kinds.includes(k.kind)} onChange={(e) => setKinds(toggle(kinds, k.kind, e.target.checked))} /> {k.title}</label>)}</div>
          <p className="small muted">Found by the column's name and by the form of its values, also in files you add later. Check the list after saving.</p>
          {byItself.length > 0 && <p className="small">Found now: {byItself.map((c) => `${c.type} ${c.property}`).join(", ")}.</p>}
          {label.not_covered.length > 0 && <div className="note-box">Not covered, because it names the record everywhere: {label.not_covered.map((c) => `${c.type} ${c.property}`).join(", ")}.</div>}
        </div>
        <div className="stack tight">
          <h3>And these properties</h3>
          <div className="row wrap">{props.map((p) => (
            <Badge key={p.object_type_id + p.property}>{typeName(p.object_type_id)} {p.property} <button className="btn sm ghost icon" aria-label={`Remove ${p.property}`} onClick={() => setProps(props.filter((x) => x !== p))}><X size={11} /></button></Badge>
          ))}</div>
          <select className="input" style={{ maxWidth: 340 }} value="" aria-label="Add a property" onChange={(e) => { setProps([...props, JSON.parse(e.target.value)]); }}>
            <option value="">Add a property</option>
            {types.data?.object_types.map((t) => (
              <optgroup key={t.id} label={t.name}>
                {t.properties.filter((p) => ![t.key_property, t.title_property, "name"].includes(p.name) && !props.some((x) => x.object_type_id === t.id && x.property === p.name)).map((p) => <option key={p.name} value={JSON.stringify({ object_type_id: t.id, property: p.name })}>{p.name}</option>)}
              </optgroup>
            ))}
          </select>
        </div>
        <div className="stack tight">
          <h3>And these whole files</h3>
          <div className="row wrap">{files.map((n) => (
            <Badge key={n}>{n} <button className="btn sm ghost icon" aria-label={`Remove ${n}`} onClick={() => setFiles(files.filter((x) => x !== n))}><X size={11} /></button></Badge>
          ))}</div>
          <form className="row" onSubmit={(e) => { e.preventDefault(); addFile(); }}>
            <input className="input" style={{ maxWidth: 340 }} list="label-files" value={file} maxLength={300} placeholder="board-minutes.pdf" aria-label="Name of a file" onChange={(e) => setFile(e.target.value)} />
            <datalist id="label-files">{others.map((n) => <option key={n} value={n} />)}</datalist>
            <button className="btn" disabled={!file.trim()}>Add file</button>
          </form>
          <p className="small muted">Closes the table, the text and the download, and every property that the file fills, also where another file fills the same one. Later versions with this name are covered before they are read. The names of its records stay visible.</p>
        </div>
        <div className="stack tight">
          <h3>And whole folders</h3>
          <Async state={folders} rows={1}>{() => <>
            <div className="row wrap" style={{ maxHeight: 180, overflowY: "auto" }}>{folders.items.map((f) => <label key={f.id} className="check"><input type="checkbox" checked={inFolders.includes(f.id)} onChange={(e) => setInFolders(toggle(inFolders, f.id, e.target.checked))} /> {f.path}</label>)}</div>
            <p className="small muted">{folders.items.length ? "Covers every file, object type, metric and dashboard in them and in the folders inside, also those that come later." : "There are no folders yet. You make them on the Uploads page."}</p>
          </>}</Async>
          {!folders.data && folders.error && inFolders.length > 0 && <p className="small muted">The label covers {inFolders.length === 1 ? "1 folder" : `${inFolders.length} folders`} now, and still does after you save.</p>}
        </div>
        <div className="stack tight">
          <h3>And whole kinds of records</h3>
          <label className="check"><input type="checkbox" checked={everything} onChange={(e) => setWhole(e.target.checked ? ["*"] : [])} /> The whole workspace, also what you add later</label>
          {!everything && <div className="row wrap" style={{ maxHeight: 180, overflowY: "auto" }}>{types.data?.object_types.map((t) => <label key={t.id} className="check"><input type="checkbox" checked={whole.includes(t.id)} onChange={(e) => setWhole(toggle(whole, t.id, e.target.checked))} /> {t.name}</label>)}</div>}
          {label.whole.length > 0 && !everything && label.whole.some((n) => !whole.some((id) => typeName(id) === n)) && <p className="small">Covered now: {label.whole.join(", ")}. A combined table that takes its names from one of these is covered too.</p>}
          <p className="small muted">{whole.length ? "Whoever does not hold the label does not see that these records exist. They read " + (everything ? "nothing here" : "the other kinds, in lists, Explore and the graph") + ", and can change nothing in this workspace. Agents too." : "Hides the records with their names and links, not only their values."}</p>
        </div>
        <div className="stack tight">
          <h3>Who holds it</h3>
          {holders.length === 0 && <p className="small muted">Add viewers or editors to the workspace first. Owners see everything.</p>}
          <div className="row wrap" style={{ maxHeight: 180, overflowY: "auto" }}>
            {holders.map((p) => <label key={p.id} className="check"><input type="checkbox" checked={held.includes(p.id)} onChange={(e) => setHeld(toggle(held, p.id, e.target.checked))} /> {p.email}</label>)}
          </div>
          <p className="small muted">Everyone else stops seeing these values at once. Someone needs every label that a property has.</p>
        </div>
        <div className="stack tight">
          <h3>Who looks after it</h3>
          <div className="row wrap" style={{ maxHeight: 180, overflowY: "auto" }}>
            {people.filter((p) => p.role === "owner").map((p) => <label key={p.id} className="check"><input type="checkbox" checked={keepers.includes(p.id)} onChange={(e) => setKeepers(toggle(keepers, p.id, e.target.checked))} /> {p.email}</label>)}
          </div>
          <p className="small muted">{strict ? "Only they can change this label. An owner who does not hold it is kept out too, also one who looks after it." : "Nobody: every owner sees these values and can change the label. Choose an owner to keep the others out."}</p>
        </div>
        <div className="stack tight">
          <h3>Asking for a reason</h3>
          <select className="input" style={{ maxWidth: 340 }} value={hours} aria-label="Asking for a reason" onChange={(e) => setHours(Number(e.target.value))}>
            <option value={0}>Always open to those who may see it</option>
            {[...new Set([1, 2, 4, 8, 24, hours])].filter(Boolean).sort((a, b) => a - b).map((h) => <option key={h} value={h}>Opens for {h === 1 ? "1 hour" : `${h} hours`} after a reason</option>)}
          </select>
          <p className="small muted">{hours ? "Everyone who may see these values, owners too, first says why. What they said is listed here." : "Choose a time to have people say why they need these values before they see them."}</p>
          {label.reasons.length > 0 && <div className="table-wrap" style={{ maxHeight: 220, overflowY: "auto" }}><table className="data">
            <thead><tr><th>Who</th><th>Why</th><th>When</th></tr></thead>
            <tbody>{label.reasons.map((r, i) => <tr key={i}><td className="small">{r.email}</td><td className="small" style={{ whiteSpace: "normal" }}>{r.reason}</td><td className="small">{when(r.at)}</td></tr>)}</tbody>
          </table></div>}
        </div>
        {label.id && <div><button className="btn sm danger" disabled={busy} onClick={() => run(() => del(`/workspaces/${ws}/labels/${label.id}`), "Label deleted").then(done)}>Delete label</button> <span className="small muted">Everyone sees again what only this label covered.</span></div>}
      </div>
    </Modal>
  );
}
