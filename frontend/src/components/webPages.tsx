import { useState } from "react";
import { Plus } from "lucide-react";
import { del, post, put } from "../api";
import { Choose, NOTHING, type Chosen } from "./agents";
import { Async, Empty, Field, Modal, useAction, useApi } from "./ui";

interface WebPage { id: string; name: string; returns: string[]; only: Chosen; people: number }
interface Form { id: string | null; name: string; returns: string; only: Chosen }

/** Owners register web pages of their own here, where members sign in and work with their own rights. */
export function WebPagesPanel({ ws }: { ws: string }) {
  const state = useApi<{ possible: boolean; items: WebPage[] }>(`/workspaces/${ws}/web-pages`, [ws]);
  const [form, setForm] = useState<Form | null>(null);
  const [closing, setClosing] = useState<WebPage | null>(null);
  const { run, busy } = useAction();
  const save = (f: Form) => run(() => {
    const body = { name: f.name.trim(), returns: f.returns.split("\n").map((r) => r.trim()).filter(Boolean), only: f.only };
    return f.id ? put(`/workspaces/${ws}/web-pages/${f.id}`, body) : post(`/workspaces/${ws}/web-pages`, body);
  }, savedAs(f)).then((r) => { if (r) { setForm(null); state.reload(); } });
  const close = (p: WebPage) => run(() => del(`/workspaces/${ws}/web-pages/${p.id}`), "Page closed").then((r) => { if (r) { setClosing(null); state.reload(); } });
  return (
    <div className="panel" data-testid="web-pages">
      <div className="panel-head">
        <div><h2>Your own web pages</h2><p className="small muted">Build a page for your team and let members sign in to it with their DataGram account. Each person sees and does there only what they may here, and only with the parts you choose.</p></div>
        {state.data?.possible && <button className="btn primary" onClick={() => setForm({ id: null, name: "", returns: "", only: NOTHING })}><Plus size={14} /> Add page</button>}
      </div>
      <Async state={state}>
        {(d) => !d.possible ? <Empty title="Not possible on this server yet">It does not know its public address, so nobody could sign in. Whoever runs it sets DATAGRAM_PUBLIC_URL.</Empty>
          : d.items.length === 0 ? <Empty title="No page yet" /> : (
          <div className="table-wrap"><table className="data">
            <thead><tr><th>Name</th><th>Can use</th><th className="num">Signed in</th><th>Library</th><th /></tr></thead>
            <tbody>{d.items.map((p) => (
              <tr key={p.id}>
                <td><span style={{ fontWeight: 500 }}>{p.name}</span>{p.returns.map((r) => <div key={r} className="xs muted mono">{r}</div>)}</td>
                <td className="small">{p.only.types.length} {p.only.types.length === 1 ? "type" : "types"}{p.only.actions.length > 0 && `, ${p.only.actions.length} ${p.only.actions.length === 1 ? "action" : "actions"}`}</td>
                <td className="num">{p.people}</td>
                <td><a className="small" href={`/api/dg/workspaces/${ws}/library/typescript?page=${p.id}`} download>TypeScript</a></td>
                <td><div className="row"><button className="btn sm" aria-label={`Change ${p.name}`} disabled={busy} onClick={() => setForm({ id: p.id, name: p.name, returns: p.returns.join("\n"), only: p.only })}>Change</button>
                  <button className="btn sm" aria-label={`Close ${p.name}`} disabled={busy} onClick={() => setClosing(p)}>Close</button></div></td>
              </tr>))}</tbody>
          </table></div>)}
      </Async>
      {form && (
        <Modal title={form.id ? "Change page" : "Add page"} onClose={() => setForm(null)} footer={<><button className="btn" onClick={() => setForm(null)}>Cancel</button><button className="btn primary" disabled={busy || !form.name.trim() || !form.returns.trim() || form.only.types.length === 0} onClick={() => save(form)}>Save</button></>}>
          <Field label="Name, which people see when they sign in"><input className="input" maxLength={60} value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></Field>
          <Field label="Addresses that people come back to, one on each line"><textarea className="input mono" rows={3} placeholder="https://sales.example.com/" value={form.returns} onChange={(e) => setForm({ ...form, returns: e.target.value })} /></Field>
          <p className="xs muted">Each is compared exactly, sign by sign. Use https, or http://localhost while you build it.</p>
          <Choose ws={ws} chosen={form.only} onChange={(only) => setForm({ ...form, only })} people />
          <p className="small muted">An action, function or metric still works as it was made, also where it reads other types. The library names the parts you choose, so whoever opens your page can find those names in it, but no data.{form.id && " Everybody has to sign in to the page again after you save. Download its library again if you change the parts."}</p>
        </Modal>
      )}
      {closing && (
        <Modal title={`Close ${closing.name}?`} onClose={() => setClosing(null)} footer={<><button className="btn" onClick={() => setClosing(null)}>Cancel</button><button className="btn primary" disabled={busy} onClick={() => close(closing)}>Close page</button></>}>
          <p className="small">Everybody is signed out of it at once, and nobody can sign in again. To open it later you register it anew, and it needs a new library.</p>
        </Modal>
      )}
    </div>
  );
}

const savedAs = (f: Form) => f.id ? "Page changed" : "Page added";
