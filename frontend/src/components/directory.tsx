import { useState } from "react";
import { ArrowDown, ArrowUp, Building2, Trash2 } from "lucide-react";
import { put } from "../api";
import { Async, Badge, Field, Modal, useAction, useApi } from "./ui";

interface Rule { directory_group: string; note: string; role: "viewer" | "editor"; group_id: string | null; labels: string[] }
interface Directory { connected: string | null; rules: Rule[] }
interface Named { id: string | null; name: string }

/** Which groups of the company directory let people in here, and what they get. */
export function DirectoryPanel({ ws, onSaved }: { ws: string; onSaved: () => void }) {
  const state = useApi<Directory>(`/workspaces/${ws}/directory`, [ws]);
  const groups = useApi<{ items: Named[] }>(`/workspaces/${ws}/groups`, [ws]);
  const labels = useApi<{ items: Named[] }>(`/workspaces/${ws}/labels`, [ws]);
  const [editing, setEditing] = useState<{ rule: Rule; at: number } | null>(null);
  const { run, busy } = useAction();
  const save = (rules: Rule[], said: string) => run(() => put(`/workspaces/${ws}/directory`, { rules }), said).then((r) => { if (r) { state.reload(); onSaved(); } return !!r; });
  const change = (rule: Rule, at: number) => { groups.reload(); labels.reload(); setEditing({ rule, at }); };
  const name = (list: Named[] | undefined, id: string) => list?.find((x) => x.id === id)?.name ?? "";
  return (
    <Async state={state}>
      {(d) => !d.connected && d.rules.length === 0 ? <></> : (
        <section className="panel" aria-label="Company directory">
          <div className="panel-head"><h2 className="row"><Building2 size={15} /> Company directory</h2>
            <button className="btn sm" onClick={() => change({ directory_group: "", note: "", role: "viewer", group_id: null, labels: [] }, d.rules.length)}>New rule</button></div>
          {!d.connected && <div className="note-box">No directory is connected to this server any more, so these rules let nobody in. Deleting one still takes away what it gave.</div>}
          {d.rules.length === 0 ? (
            <p className="panel-body small muted">Let people in by the group they are in at your company. They sign in with {d.connected}, and lose this workspace when they leave the group.</p>
          ) : <>
            <div className="table-wrap"><table className="data">
              <thead><tr><th>Directory group</th><th>Role</th><th>Sees</th><th>Labels</th><th /></tr></thead>
              <tbody>{d.rules.map((r, i) => {
                const move = (to: number) => { const list = [...d.rules]; [list[i], list[to]] = [list[to], list[i]]; save(list, "Order saved"); };
                return (
                  <tr key={r.directory_group}>
                    <td>{r.note || r.directory_group}{r.note && <div className="xs muted">{r.directory_group}</div>}</td>
                    <td><Badge>{r.role}</Badge></td>
                    <td className="small">{r.group_id ? `What the group ${name(groups.data?.items, r.group_id)} sees` : <span className="muted">Everything</span>}</td>
                    <td className="small">{r.labels.map((l) => name(labels.data?.items, l)).join(", ")}</td>
                    <td className="num nowrap">
                      <button className="btn sm ghost icon" disabled={busy || i === 0} onClick={() => move(i - 1)} aria-label={`Move ${r.directory_group} up`}><ArrowUp size={13} /></button>
                      <button className="btn sm ghost icon" disabled={busy || i === d.rules.length - 1} onClick={() => move(i + 1)} aria-label={`Move ${r.directory_group} down`}><ArrowDown size={13} /></button>
                      <button className="btn sm ghost" onClick={() => change(r, i)} aria-label={`Change ${r.directory_group}`}>Change</button></td>
                  </tr>);
              })}</tbody></table></div>
            <p className="panel-body small muted">For someone in several of these groups, the first one here decides the role and what they see. Labels add up.</p>
          </>}
          {editing && <Editor rule={editing.rule} isNew={editing.at === d.rules.length} groups={groups.data?.items ?? []} labels={labels.data?.items ?? []} busy={busy} onClose={() => setEditing(null)}
            onSave={(r) => save(d.rules.length === editing.at ? [...d.rules, r] : d.rules.map((x, i) => (i === editing.at ? r : x)), "Rule saved").then((ok) => ok && setEditing(null))}
            onDelete={() => save(d.rules.filter((_, i) => i !== editing.at), "Rule deleted").then((ok) => ok && setEditing(null))} />}
        </section>
      )}
    </Async>
  );
}

function Editor({ rule, isNew, groups, labels, busy, onSave, onDelete, onClose }: { rule: Rule; isNew: boolean; groups: Named[]; labels: Named[]; busy: boolean; onSave: (r: Rule) => void; onDelete: () => void; onClose: () => void }) {
  const [r, setR] = useState(rule);
  return (
    <Modal title={isNew ? "New rule" : `Rule for ${rule.note || rule.directory_group}`} onClose={onClose} footer={<>
      <button className="btn" onClick={onClose}>Cancel</button>
      <button className="btn primary" disabled={busy || !r.directory_group.trim()} onClick={() => onSave(r)}>Save</button></>}>
      <div className="stack">
        <Field label="Directory group"><input className="input" value={r.directory_group} maxLength={200} onChange={(e) => setR({ ...r, directory_group: e.target.value })} /></Field>
        <p className="small muted">As the directory sends it. Microsoft Entra ID sends the group's Object ID, not its name.</p>
        <Field label="What you call it (optional)"><input className="input" value={r.note} maxLength={200} onChange={(e) => setR({ ...r, note: e.target.value })} /></Field>
        <Field label="Role"><select className="input" value={r.role} onChange={(e) => setR({ ...r, role: e.target.value as Rule["role"], group_id: null })}><option value="viewer">Viewer</option><option value="editor">Editor</option></select></Field>
        <Field label="Sees"><select className="input" value={r.group_id ?? ""} onChange={(e) => setR({ ...r, group_id: e.target.value || null })}>
          <option value="">Everything</option>{groups.map((g) => <option key={g.id} value={g.id ?? ""}>What the group {g.name} sees</option>)}</select></Field>
        {!r.group_id && <p className="small muted">Someone who already has a limit here keeps it until you take it away.</p>}
        {labels.length > 0 && <fieldset className="choices"><legend className="small">Holds these labels</legend><div className="row wrap">
          {labels.map((l) => <label key={l.id} className="check"><input type="checkbox" checked={r.labels.includes(l.id ?? "")} onChange={(e) => setR({ ...r, labels: e.target.checked ? [...r.labels, l.id ?? ""] : r.labels.filter((x) => x !== l.id) })} /> {l.name}</label>)}</div></fieldset>}
        <p className="small muted">This works at once for people who have signed in before. A change in the directory itself counts from their next sign-in.</p>
        {!isNew && <div><button className="btn sm danger" disabled={busy} onClick={onDelete}><Trash2 size={13} /> Delete rule</button> <span className="small muted">People whom no other rule lets in lose this workspace.</span></div>}
      </div>
    </Modal>
  );
}
