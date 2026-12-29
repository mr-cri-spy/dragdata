/** What someone works on now: only the protected data that belongs to it is open to them, whatever labels they hold. */
import { useEffect, useState } from "react";
import { Focus } from "lucide-react";
import { del, get, post, put } from "../api";
import { useOnEvents } from "../state";
import { Async, Badge, Field, Modal, useAction, useApi } from "./ui";

interface Work { id: string; name: string; labels: { id: string; name: string }[] }
interface Mine { items: Work[]; chosen: string | null; name: string | null; may_see_all: boolean; asked: boolean }
type Must = "nobody" | "members" | "everyone";
const opens = (w: Work) => w.labels.length ? `Open: ${w.labels.map((l) => l.name).join(", ")}` : "No protected data is open";

/** The button at the top, which names the work while one is chosen or has to be. */
export function Working({ ws }: { ws: string }) {
  const [mine, setMine] = useState<Mine | null>(null);
  const [open, setOpen] = useState(false);
  const { run, busy } = useAction();
  const load = () => { get<Mine>(`/workspaces/${ws}/work/mine`).then(setMine).catch(() => {}); };
  useEffect(load, [ws]); // eslint-disable-line react-hooks/exhaustive-deps
  useOnEvents(load, 1500);
  useEffect(() => {  // an owner changed the choices or a label on this page
    window.addEventListener("datagram:labels", load);
    return () => window.removeEventListener("datagram:labels", load);
  }, [ws]); // eslint-disable-line react-hooks/exhaustive-deps
  if (!mine || (!mine.items.length && !mine.chosen && !mine.asked)) return null;
  const choose = (id: string | null) => run(() => post(`/workspaces/${ws}/work/choose`, { id }))
    .then((r) => { if (r) window.location.reload(); });  // every page reads its data again
  const now = mine.asked ? "Choose your work" : mine.name;
  return (
    <>
      <button className={`btn sm${now ? "" : " ghost"}`} onClick={() => { load(); setOpen(true); }} aria-label={now ? `What you work on: ${now}` : "What you work on: everything"} title="What you work on">
        <Focus size={15} />{now && <span className="truncate" style={{ maxWidth: 180 }}>{now}</span>}
      </button>
      {open && (
        <Modal title="What do you work on?" onClose={() => setOpen(false)}>
          <div className="stack">
            <p className="small muted">Protected data that does not belong to your work stays closed to you until you choose again, in every browser where you are signed in. Everything without a security label stays open.</p>
            {mine.asked && mine.chosen && <div className="note-box">What you chose was deleted, or needs a label now that you do not hold. Choose again.</div>}
            {mine.asked && !mine.items.length && <div className="note-box">An owner asks you to choose, but each kind of work needs a label that you do not hold. Ask an owner.</div>}
            {mine.items.map((w) => (
              <div key={w.id} className="row">
                <span className="grow"><strong>{w.name}</strong><br /><span className="small muted">{opens(w)}</span></span>
                {mine.chosen === w.id ? <Badge tone="ok">Now</Badge> : <button className="btn sm" disabled={busy} onClick={() => choose(w.id)} aria-label={`Work on ${w.name}`}>Choose</button>}
              </div>
            ))}
            {mine.may_see_all && (
              <div className="row">
                <span className="grow"><strong>Everything</strong><br /><span className="small muted">All that your role and your labels let you see</span></span>
                {mine.chosen === null ? <Badge tone="ok">Now</Badge> : <button className="btn sm" disabled={busy} onClick={() => choose(null)} aria-label="Work on everything">Choose</button>}
              </div>
            )}
          </div>
        </Modal>
      )}
    </>
  );
}

/** For owners: the kinds of work, and who has to choose one. */
export function WorkPanel({ ws, changed }: { ws: string; changed: number }) {
  const state = useApi<{ items: Work[]; must: Must }>(`/workspaces/${ws}/work`, [ws, changed]);
  const [editing, setEditing] = useState<Work | null>(null);
  const { run, busy } = useAction();
  const saved = () => { state.reload(); window.dispatchEvent(new Event("datagram:labels")); };
  return (
    <section className="panel" aria-label="Kinds of work">
      <div className="panel-head"><h2 className="row"><Focus size={15} /> Kinds of work</h2>
        <button className="btn sm" onClick={() => setEditing({ id: "", name: "", labels: [] })}>New kind of work</button>
      </div>
      <Async state={state}>
        {(d) => (
          <>
            {d.items.length === 0 ? (
              <p className="panel-body small muted">Name a kind of work, such as “Year-end audit” or “Sharing my screen”, and the security labels that stay open during it. People choose it at the top of the page, and all their other labels are closed until they choose again.</p>
            ) : (
              <>
                <div className="table-wrap"><table className="data">
                  <thead><tr><th>Work</th><th>Labels that stay open</th><th /></tr></thead>
                  <tbody>{d.items.map((w) => (
                    <tr key={w.id}>
                      <td>{w.name}</td>
                      <td>{w.labels.length ? <span className="row wrap">{w.labels.map((l) => <Badge key={l.id} tone="warn">{l.name}</Badge>)}</span> : <span className="small muted">None</span>}</td>
                      <td className="num"><button className="btn sm ghost" onClick={() => setEditing(w)} aria-label={`Change ${w.name}`}>Change</button></td>
                    </tr>
                  ))}</tbody>
                </table></div>
                <div className="panel-body">
                  <Field label="Who has to choose before any label opens to them?">
                    <select className="input" style={{ maxWidth: 340 }} value={d.must} disabled={busy} onChange={(e) => { void run(() => put(`/workspaces/${ws}/work/rule`, { must: e.target.value }), "Saved").then((r) => { if (r) saved(); }); }}>
                      <option value="nobody">Nobody. Who does not choose sees all they may</option>
                      <option value="members">Viewers and editors</option>
                      <option value="everyone">Everyone, owners too</option>
                    </select>
                  </Field>
                </div>
              </>
            )}
            {editing && <Editor ws={ws} work={editing} onDone={saved} onClose={() => setEditing(null)} />}
          </>
        )}
      </Async>
    </section>
  );
}

function Editor({ ws, work, onDone, onClose }: { ws: string; work: Work; onDone: () => void; onClose: () => void }) {
  const [name, setName] = useState(work.name);
  const [held, setHeld] = useState(work.labels.map((l) => l.id));
  const labels = useApi<{ items: { id: string; name: string }[] }>(`/workspaces/${ws}/labels`, [ws]);
  const { run, busy } = useAction();
  const done = (r: unknown) => { if (r) { onDone(); onClose(); } };
  return (
    <Modal title={work.id ? work.name : "New kind of work"} onClose={onClose} footer={
      <>
        <button className="btn" onClick={onClose}>Cancel</button>
        <button className="btn primary" disabled={busy || !name.trim()} onClick={() => run(() => put(`/workspaces/${ws}/work`, { id: work.id || null, name, labels: held }), "Saved").then(done)}>Save</button>
      </>
    }>
      <div className="stack">
        <Field label="Name"><input className="input" value={name} maxLength={60} placeholder="Year-end audit" onChange={(e) => setName(e.target.value)} /></Field>
        <div className="stack tight">
          <h3>Labels that stay open</h3>
          <Async state={labels}>
            {(d) => d.items.length ? <div className="row wrap" style={{ maxHeight: 220, overflowY: "auto" }}>{d.items.map((l) => <label key={l.id} className="check"><input type="checkbox" checked={held.includes(l.id)} onChange={(e) => setHeld(e.target.checked ? [...held, l.id] : held.filter((x) => x !== l.id))} /> {l.name}</label>)}</div>
              : <p className="small muted">There are no security labels yet.</p>}
          </Async>
          <p className="small muted">All other labels are closed during this work. Only people who may open every label chosen here can choose it, and it gives nobody a label. With none chosen, all protected data is closed, for example to share a screen.</p>
        </div>
        {work.id && <div><button className="btn sm danger" disabled={busy} onClick={() => run(() => del(`/workspaces/${ws}/work/${work.id}`), "Deleted").then(done)}>Delete</button> <span className="small muted">Whoever is in it sees no protected data until they choose again.</span></div>}
      </div>
    </Modal>
  );
}
