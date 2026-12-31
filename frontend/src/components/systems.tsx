import { useRef, useState } from "react";
import { Pencil, Plus, Trash2 } from "lucide-react";
import { del, post, put } from "../api";
import { OwnServerButton } from "./ownServer";
import { KEYS } from "./sources";
import { Async, Badge, Empty, Field, Modal, useAction, useApi } from "./ui";

interface Asked { name: string; about: string; url: string; method: "GET" | "POST"; body: string; answer: string; secret_in: string; secret_name: string; keep_minutes: number; for_programs: boolean }
interface System extends Asked { id: string; use: string; gaps: string[]; has_secret: boolean; used_by: string[] }
interface Found { found: boolean; answer: string; cut: boolean }
const NEW: Asked = { name: "", about: "", url: "https://", method: "GET", body: "", answer: "", secret_in: "none", secret_name: "", keep_minutes: 60, for_programs: false };
const KEPT: [number, string][] = [[0, "Do not keep it, ask each time"], [1, "1 minute"], [10, "10 minutes"], [60, "1 hour"], [1440, "1 day"]];

/** Systems that a function in code can ask. Rendered for owners only; the API enforces it too. */
export function SystemsPanel({ ws }: { ws: string }) {
  const state = useApi<{ items: System[] }>(`/workspaces/${ws}/outside-systems`, [ws]);
  const [open, setOpen] = useState<System | "new" | null>(null);
  const { run, busy } = useAction();
  return (
    <div className="panel" data-testid="systems">
      <div className="panel-head">
        <div><h2>Systems to ask</h2><p className="small muted">A function in code can ask another system a question, such as today's exchange rate or what a register says about a tax number, and work on with the answer.</p></div>
        <span className="row wrap"><OwnServerButton ws={ws} onAdded={state.reload} /><button className="btn primary" onClick={() => setOpen("new")}><Plus size={14} /> Add system</button></span>
      </div>
      <Async state={state}>
        {(d) => d.items.length === 0 ? <Empty title="No systems yet" /> : (
          <div className="table-wrap"><table className="data">
            <thead><tr><th>Name</th><th>In a function</th><th>Asked by</th><th>Key</th><th /></tr></thead>
            <tbody>{d.items.map((s) => (
              <tr key={s.id}>
                <td><span style={{ fontWeight: 500 }}>{s.name}</span>{s.about && <div className="xs muted">{s.about}</div>}</td>
                <td className="mono xs">{s.use}</td>
                <td className="small">{s.used_by.join(", ") || "–"}{s.for_programs && <div><Badge>Also for agents and programs</Badge></div>}</td>
                <td className="small">{s.has_secret ? "Saved" : "None"}</td>
                <td><span className="row">
                  <button className="btn sm ghost icon" aria-label={`Change ${s.name}`} onClick={() => setOpen(s)}><Pencil size={13} /></button>
                  <button className="btn sm ghost icon" aria-label={`Delete ${s.name}`} disabled={busy} onClick={() => run(() => del(`/workspaces/${ws}/outside-systems/${s.name}`), "System deleted").then(state.reload)}><Trash2 size={13} /></button>
                </span></td>
              </tr>
            ))}</tbody>
          </table></div>
        )}
      </Async>
      {open && <Editor ws={ws} old={open === "new" ? null : open} onClose={() => setOpen(null)} onSaved={() => { setOpen(null); state.reload(); }} />}
    </div>
  );
}

/** JSON without its escapes, in which { can also be written as \u007b. While it is being written it may not be JSON yet. */
const plain = (body: string) => { try { return JSON.stringify(JSON.parse(body)); } catch { return body; } };

/** The names in small letters between { and }, once each, in the address and the body. */
const gapsOf = (f: Asked) => [...new Set([...(f.url + (f.method === "POST" ? plain(f.body) : "")).matchAll(/\{([a-z][a-z0-9_]*)\}/g)].map((m) => m[1]))];

function Editor({ ws, old, onClose, onSaved }: { ws: string; old: System | null; onClose: () => void; onSaved: () => void }) {
  const [f, setF] = useState<Asked>(() => old ? Object.fromEntries(Object.keys(NEW).map((k) => [k, old[k as keyof Asked]])) as unknown as Asked : NEW);
  const [secret, setSecret] = useState("");
  const [values, setValues] = useState<Record<string, string>>({});
  const [found, setFound] = useState<Found | null>(null);
  const { run, busy } = useAction();
  const turn = useRef(0); // an answer counts only while nothing was changed since it was asked for
  const forget = () => { turn.current += 1; setFound(null); };
  const set = (x: Partial<Asked>) => { setF({ ...f, ...x }); forget(); };
  const keyName = KEYS.find(([v]) => v === f.secret_in)?.[2] ?? "";
  const gaps = gapsOf(f);
  const body = () => ({ ...f, body: f.method === "POST" ? f.body : "", secret_name: keyName ? f.secret_name.trim() : "", secret: f.secret_in !== "none" && secret ? secret : null });
  const attempt = () => { const mine = ++turn.current; run(() => post<Found>(`/workspaces/${ws}/outside-systems/try`, { ...body(), values: Object.fromEntries(gaps.filter((g) => values[g]).map((g) => [g, values[g]])) })).then((r) => { if (mine === turn.current) setFound(r ?? null); }); };
  const save = () => run(() => put(`/workspaces/${ws}/outside-systems`, body()), "System saved").then((r) => { if (r) onSaved(); });
  const ready = f.name && f.url.length > 8;
  return (
    <Modal title={old ? `Change ${old.name}` : "Add a system to ask"} onClose={onClose} footer={<><button className="btn" onClick={onClose}>Cancel</button><button className="btn" disabled={busy || !ready} onClick={attempt}>Try it</button><button className="btn primary" disabled={busy || !ready} onClick={save}>Save</button></>}>
      <Field label="Name in the code"><input className="input mono" value={f.name} disabled={!!old} onChange={(e) => set({ name: e.target.value })} /><span className="xs muted">{"Small letters, such as rates"}</span></Field>
      <Field label="What it knows (optional)"><input className="input" value={f.about} maxLength={200} onChange={(e) => set({ about: e.target.value })} /></Field>
      <Field label="Address (HTTPS, on the public internet)"><input className="input mono" value={f.url} onChange={(e) => set({ url: e.target.value })} /><span className="xs muted">{"Write {currency} where the function fills in a value. The host has to be fixed."}</span></Field>
      <Field label="How it is asked"><select className="input" value={f.method} onChange={(e) => set({ method: e.target.value as Asked["method"] })}><option value="GET">With the address alone (GET)</option><option value="POST">With a body (POST)</option></select></Field>
      {f.method === "POST" && <Field label="Body, as JSON"><textarea className="input mono" rows={4} value={f.body} onChange={(e) => set({ body: e.target.value })} /><span className="xs muted">{'Put each gap inside quotes, as in {"number": "{tax_number}"}. A number stays a number.'}</span></Field>}
      {f.method === "POST" && <p className="small muted">Use this only for questions. The same one can be asked more than once, for example before and after an approval. To tell a system about a change, add a webhook.</p>}
      <Field label="Key"><select className="input" value={f.secret_in} onChange={(e) => set({ secret_in: e.target.value })}><option value="none">It needs no key</option>{KEYS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></Field>
      {keyName && <Field label={keyName}><input className="input" value={f.secret_name} onChange={(e) => set({ secret_name: e.target.value })} /></Field>}
      {f.secret_in !== "none" && <Field label={old?.has_secret ? "New key (leave empty to keep the saved one)" : "The key itself"}><input className="input" type="password" autoComplete="off" value={secret} onChange={(e) => { setSecret(e.target.value); forget(); }} /></Field>}
      <Field label="Where the answer is (optional)"><input className="input mono" value={f.answer} onChange={(e) => set({ answer: e.target.value })} /><span className="xs muted">{"Such as data.rates. Empty: all of it"}</span></Field>
      <Field label="Keep an answer for"><select className="input" value={f.keep_minutes} onChange={(e) => set({ keep_minutes: Number(e.target.value) })}>{[...KEPT, ...(KEPT.some(([m]) => m === f.keep_minutes) ? [] : [[f.keep_minutes, `${f.keep_minutes} minutes`] as [number, string]])].map(([m, l]) => <option key={m} value={m}>{l}</option>)}</select></Field>
      <label className="check"><input type="checkbox" checked={f.for_programs} onChange={(e) => set({ for_programs: e.target.checked })} /> Agents and programs with a token may ask it too, through a function</label>
      {gaps.length > 0 && <fieldset className="stack tight" style={{ border: 0, padding: 0, margin: 0 }}>
        <legend className="small muted">To try it, fill in{f.method === "POST" && " (each is sent as text here)"}</legend>
        {gaps.map((g) => <Field key={g} label={g}><input className="input" value={values[g] ?? ""} onChange={(e) => { setValues({ ...values, [g]: e.target.value }); forget(); }} /></Field>)}
      </fieldset>}
      <div aria-live="polite">{found && (found.found ? <><p className="small">It answered:</p><pre className="mono xs" style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere", maxHeight: 180, overflow: "auto" }}>{found.answer}{found.cut && " …"}</pre></> : <p className="small">It has nothing for this. The function gets a blank.</p>)}</div>
    </Modal>
  );
}
