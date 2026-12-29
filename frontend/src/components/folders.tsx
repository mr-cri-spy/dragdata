import { useMemo, useState } from "react";
import { Folder as Icon, FolderPlus, Lock } from "lucide-react";
import { del, post, put, type FileRow } from "../api";
import { Badge, Field, Modal, useAction, useApi } from "./ui";

export interface Folder { id: string; name: string; parent_id: string | null; labels: string[]; files: number }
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

export function useFolders(ws: string) {
  const state = useApi<{ items: Folder[] }>(`/workspaces/${ws}/folders`, [ws]);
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

export function FolderBar({ ws, folders, chosen, onChoose, canEdit, onChanged }: {
  ws: string; folders: Folders; chosen: string | null; onChoose: (id: string | null) => void; canEdit: boolean; onChanged: () => void;
}) {
  const [editing, setEditing] = useState<{ id: string | null; name: string; parent_id: string | null } | null>(null);
  const { run, busy } = useAction();
  const here = folders.items.find((f) => f.id === chosen);
  if (!folders.items.length && !canEdit) return null;
  return (
    <section className="panel" aria-label="Folders">
      <div className="panel-head"><h2 className="row"><Icon size={15} /> Folders</h2>
        {canEdit && <div className="row wrap">
          {here && <button className="btn sm ghost" onClick={() => setEditing(here)}>Rename or move</button>}
          {here && <button className="btn sm ghost" disabled={busy} onClick={() => run(() => del(`/workspaces/${ws}/folders/${here.id}`), `${here.name} deleted. Its files are ${here.parent_id ? "in the folder around it" : "in no folder now"}`).then((r) => { if (r) { onChoose(null); onChanged(); } })}>Delete folder</button>}
          <button className="btn sm" onClick={() => setEditing({ id: null, name: "", parent_id: chosen })}><FolderPlus size={13} /> New folder</button>
        </div>}
      </div>
      <div className="panel-body stack tight">
        {folders.items.length === 0 ? <p className="small muted">Put files that belong together in a folder. A security label on a folder covers every file in it, also those you add later.</p> : (
          <div className="row wrap" role="group" aria-label="Choose a folder">
            <button className={`btn sm ${chosen === null ? "primary" : "ghost"}`} aria-pressed={chosen === null} onClick={() => onChoose(null)}>All files</button>
            {folders.items.map((f) => (
              <button key={f.id} className={`btn sm ${chosen === f.id ? "primary" : "ghost"}`} aria-pressed={chosen === f.id} onClick={() => onChoose(f.id)}>
                {f.covered.length > 0 && <Lock size={11} aria-label="Has a security label" />} {f.path} <span className="xs">{f.all}</span>
              </button>
            ))}
          </div>
        )}
        {here && <p className="small muted">{canEdit && <>Files you add now go to {here.path}. </>}{here.covered.length > 0 && <>Covered by <Badge tone="warn">{here.covered.join(", ")}</Badge>, with everything that comes in.</>}</p>}
      </div>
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
          {all.filter((f) => !own.has(f.id)).map((f) => <option key={f.id} value={f.id}>{f.path}</option>)}
        </select></Field>
      </form>
    </Modal>
  );
}

/** Which folder a file is in, to change it. */
export function InFolder({ ws, file, folders, canEdit, onChanged }: { ws: string; file: FileRow; folders: Folders; canEdit: boolean; onChanged: () => void }) {
  const { run, busy } = useAction();
  if (!folders.items.length) return null;
  const at = folders.items.find((f) => f.id === file.folder_id);
  if (!canEdit) return at ? <><span className="faint">Folder</span> {at.path}</> : null;
  return (
    <label className="row"><span className="faint">Folder</span>
      <select className="input sm" style={{ width: "auto" }} disabled={busy} value={file.folder_id ?? ""} aria-label={`Folder of ${file.filename}`}
        onChange={(e) => { const to = e.target.value || null; run(() => post(`/workspaces/${ws}/folders/files`, { files: [file.id], folder_id: to }), "Moved, with every version of the file").then(onChanged); }}>
        <option value="">None</option>
        {folders.items.map((f) => <option key={f.id} value={f.id}>{f.path}{f.covered.length ? ` (${f.covered.join(", ")})` : ""}</option>)}
      </select>
    </label>
  );
}
