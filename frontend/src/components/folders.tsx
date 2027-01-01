import { useMemo, useState } from "react";
import { Folder as Icon, FolderPlus, Lock, Users } from "lucide-react";
import { del, post, put, type FileRow } from "../api";
import { Async, Badge, Field, Modal, useAction, useApi } from "./ui";

export interface Folder { id: string; name: string; parent_id: string | null; labels: string[]; files: number; may_change: boolean; in_team: boolean; only_team: boolean; people?: string[] }
type Placed = Folder & { path: string; covered: string[]; all: number };

/** The folders in the order of a tree, each with its whole path and the number of files in it and in those inside it. */
export function inOrder(all: Folder[]): Placed[] {
  const out: Placed[] = [], inside = new Map<string | null, Folder[]>();
  for (const f of all) inside.set(f.parent_id, [...(inside.get(f.parent_id) ?? []), f]);
  const walk = (parent: string | null, path: string, covered: string[]): number => (inside.get(parent) ?? []).reduce((sum, f) => {
    const here = { ...f, path: path + f.name, covered: [...new Set([...covered, ...f.labels])], all: f.files };
    out.push(here);
    here.all += walk(f.id, `${here.path} / `, here.covered);
    return sum + here.all;
  }, 0);
  walk(null, "", []);
  return out;
}

/** With `off` it asks for nothing, for someone who sees only some records. */
export function useFolders(ws: string, off = false) {
  const state = useApi<{ items: Folder[] }>(off ? null : `/workspaces/${ws}/folders`, [ws]);
  const items = useMemo(() => inOrder(state.data?.items ?? []), [state.data]);
  return { ...state, items };
}
export type Folders = ReturnType<typeof useFolders>;

/** The chosen folder with those inside it, from a list in the order of the tree. */
function within(all: Placed[], id: string): Set<string> {
  const out = new Set([id]);
  all.forEach((f) => { if (f.parent_id && out.has(f.parent_id)) out.add(f.id); });
  return out;
}

export function FolderBar({ ws, folders, chosen, onChoose, canEdit, owner, onChanged }: {
  owner: boolean; ws: string; folders: Folders; chosen: string | null; onChoose: (id: string | null) => void; canEdit: boolean; onChanged: () => void;
}) {
  const [editing, setEditing] = useState<{ id: string | null; name: string; parent_id: string | null } | null>(null);
  const [team, setTeam] = useState<Placed | null>(null);
  const { run, busy } = useAction();
  const here = folders.items.find((f) => f.id === chosen);
  if (!folders.items.length && !canEdit) return null;
  return (
    <section className="panel" aria-label="Folders">
      <div className="panel-head"><h2 className="row"><Icon size={15} /> Folders</h2>
        {canEdit && <div className="row wrap">
          {here && owner && <button className="btn sm ghost" onClick={() => setTeam(here)}><Users size={13} /> Team</button>}
          {here?.may_change && <button className="btn sm ghost" onClick={() => setEditing(here)}>Rename or move</button>}
          {here?.may_change && <button className="btn sm ghost" disabled={busy} onClick={() => run(() => del(`/workspaces/${ws}/folders/${here.id}`), `${here.name} deleted. What was in it is ${here.parent_id ? "in the folder around it" : "in no folder now"}`).then((r) => { if (r) { onChoose(null); onChanged(); } })}>Delete folder</button>}
          <button className="btn sm" onClick={() => setEditing({ id: null, name: "", parent_id: here?.may_change ? chosen : null })}><FolderPlus size={13} /> New folder</button>
        </div>}
      </div>
      <div className="panel-body stack tight">
        {folders.items.length === 0 ? <p className="small muted">Put files, dashboards, object types, metrics and actions that belong together in a folder. A security label on a folder covers all of them, also those you add later.</p> : (
          <div className="row wrap" role="group" aria-label="Choose a folder">
            <button className={`btn sm ${chosen === null ? "primary" : "ghost"}`} aria-pressed={chosen === null} onClick={() => onChoose(null)}>All files</button>
            {folders.items.map((f) => (
              <button key={f.id} className={`btn sm ${chosen === f.id ? "primary" : "ghost"}`} aria-pressed={chosen === f.id} onClick={() => onChoose(f.id)}>
                {f.covered.length > 0 && <Lock size={11} aria-label="Has a security label" />} {f.path} <span className="xs">{f.all}</span>
              </button>
            ))}
          </div>
        )}
        {here && <p className="small muted">{here.may_change ? <>Files you add now go to {here.path}. </> : here.only_team ? "Only the team of this folder and the owners change what is in it. " : null}{here.covered.length > 0 && <>Covered by <Badge tone="warn">{here.covered.join(", ")}</Badge>, with everything that comes in.</>}</p>}
      </div>
      {team && <Team ws={ws} folder={team} onClose={() => setTeam(null)} onDone={onChanged} />}
      {editing && <Editor ws={ws} folder={editing} all={folders.items} onClose={() => setEditing(null)} onDone={(id) => { onChanged(); onChoose(id); }} />}
    </section>
  );
}

function Editor({ ws, folder, all, onClose, onDone }: { ws: string; folder: { id: string | null; name: string; parent_id: string | null }; all: Folders["items"]; onClose: () => void; onDone: (id: string) => void }) {
  const [name, setName] = useState(folder.name);
  const [parent, setParent] = useState(folder.parent_id ?? "");
  const { run, busy } = useAction();
  const own = folder.id ? within(all, folder.id) : new Set<string>();
  const save = () => run(() => put<{ id: string }>(`/workspaces/${ws}/folders`, { id: folder.id, name, parent_id: parent || null }), "Folder saved").then((r) => { if (r) { onDone(r.id); onClose(); } });
  return (
    <Modal title={folder.id ? `Folder ${folder.name}` : "New folder"} onClose={onClose} footer={<>
      <button className="btn" onClick={onClose}>Cancel</button>
      <button className="btn primary" disabled={busy || !name.trim()} onClick={save}>Save</button>
    </>}>
      <form className="stack" onSubmit={(e) => { e.preventDefault(); if (name.trim() && !busy) save(); }}>
        <Field label="Name"><input className="input" autoFocus value={name} maxLength={80} placeholder="Payroll" onChange={(e) => setName(e.target.value)} /></Field>
        <Field label="Inside"><select className="input" value={parent} onChange={(e) => setParent(e.target.value)}>
          <option value="">No other folder</option>
          {all.filter((f) => !own.has(f.id) && (f.may_change || f.id === folder.parent_id)).map((f) => <option key={f.id} value={f.id}>{f.path}</option>)}
        </select></Field>
      </form>
    </Modal>
  );
}

/** Who may change what is in a folder, whatever their role in the workspace. */
function Team({ ws, folder, onClose, onDone }: { ws: string; folder: Placed; onClose: () => void; onDone: () => void }) {
  const members = useApi<{ items: { id: string; name: string; email: string; role: string; sees: unknown[] | null }[] }>(`/workspaces/${ws}/members`, [ws]);
  const [people, setPeople] = useState(folder.people ?? []);
  const [only, setOnly] = useState(folder.only_team);
  const { run, busy } = useAction();
  return (
    <Modal title={`Team of ${folder.path}`} onClose={onClose} footer={<>
      <button className="btn" onClick={onClose}>Cancel</button>
      <button className="btn primary" disabled={busy || !members.data} onClick={() => run(() => put(`/workspaces/${ws}/folders/${folder.id}/team`, { people, only_team: only }), "Team saved").then((r) => { if (r) { onDone(); onClose(); } })}>Save</button>
    </>}>
      <div className="stack">
        <p className="small muted">These people add files to this folder and to those inside it, and make and change the dashboards, object types and metrics there, also when they can only read the rest. A change to an action there waits until an owner approves it. It shows them nothing that is hidden from them.</p>
        <Async state={members} rows={2}>{(d) => <fieldset className="field choices"><legend className="small">People</legend>
          <div className="stack tight" style={{ maxHeight: 220, overflowY: "auto" }}>{d.items.filter((m) => m.role !== "owner" || people.includes(m.id)).map((m) => (
            <label key={m.id} className="check"><input type="checkbox" checked={people.includes(m.id)} onChange={(e) => setPeople(e.target.checked ? [...people, m.id] : people.filter((x) => x !== m.id))} /> {m.name || m.email} <span className="xs muted">{m.role}{m.sees && ", sees only some records, so a team changes nothing for them"}</span></label>
          ))}</div>
          {d.items.every((m) => m.role === "owner") && <p className="small muted">Everybody here is an owner, who may change everything.</p>}
        </fieldset>}</Async>
        <label className="check"><input type="checkbox" checked={only} onChange={(e) => setOnly(e.target.checked)} /> Nobody else changes what is in it, except owners</label>
      </div>
    </Modal>
  );
}

/** Which folder something is in, to change it. `canEdit` is whether they may change what is in no folder. */
export function Place({ name, at: now, folders, canEdit, fixed, onMove }: { name: string; at: string | null; folders: Folders; canEdit: boolean; fixed?: boolean; onMove: (to: string | null) => Promise<unknown> }) {
  const [busy, setBusy] = useState(false);
  if (!folders.items.length) return null;
  const at = folders.items.find((f) => f.id === now);
  if (fixed || !(at ? at.may_change : canEdit)) return at ? <><span className="faint">Folder</span> {at.path}</> : null;
  return (
    <label className="row"><span className="faint">Folder</span>
      <select className="input sm" style={{ width: "auto" }} disabled={busy} value={now ?? ""} aria-label={`Folder of ${name}`}
        onChange={(e) => { setBusy(true); void onMove(e.target.value || null).finally(() => setBusy(false)); }}>
        {(canEdit || !at) && <option value="">None</option>}
        {folders.items.filter((f) => f.may_change || f.id === at?.id).map((f) => <option key={f.id} value={f.id}>{f.path}{f.covered.length ? ` (${f.covered.join(", ")})` : ""}</option>)}
      </select>
    </label>
  );
}

/** Where the team of a folder asks for an action. Under a label others could read what they ask for. */
export const asksIn = (f: Placed) => f.in_team && f.covered.length === 0;

/** The folder in which something new is made. With `loose` it can be in none. `may` is which ones they can choose. */
export function ChooseFolder({ folders, value, loose, may = (f) => f.may_change, onChange }: { folders: Folders; may?: (f: Placed) => boolean; value: string | null; loose: boolean; onChange: (id: string | null) => void }) {
  const open = folders.items.filter(may);
  if (!open.length) return null;
  return (
    <Field label="Folder"><select className="input" value={value ?? ""} onChange={(e) => onChange(e.target.value || null)}>
      {loose ? <option value="">None</option> : value === null && <option value="" disabled>Choose one</option>}
      {open.map((f) => <option key={f.id} value={f.id}>{f.path}{f.covered.length ? ` (${f.covered.join(", ")})` : ""}</option>)}
    </select></Field>
  );
}

/** Which folder a file is in. */
export function InFolder({ ws, file, folders, canEdit, onChanged }: { ws: string; file: FileRow; folders: Folders; canEdit: boolean; onChanged: () => void }) {
  const { run } = useAction();
  return <Place name={file.filename} at={file.folder_id ?? null} folders={folders} canEdit={canEdit}
    onMove={(to) => run(() => post(`/workspaces/${ws}/folders/files`, { files: [file.id], folder_id: to }), "Moved, with every version of the file").then(onChanged)} />;
}
