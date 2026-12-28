import { useState } from "react";
import { Link } from "react-router-dom";
import { Pause, Play, Plus, RefreshCw, Trash2 } from "lucide-react";
import { del, patch, post } from "../api";
import { stamp } from "../format";
import { useOnEvents } from "../state";
import { Asked, InputField, human, type ActionType } from "./actions";
import { useForm, varies } from "./forms";
import type { Interface } from "./interfaces";
import { Async, Badge, Empty, ErrorBox, Field, Modal, useAction, useApi } from "./ui";

interface Found { problem?: string; matching?: number; asked?: number; withdrawn?: number; held_back?: number; refused?: { reason: string; objects: number }[] }
interface Automation { id: string; rule: string | null; action: string | null; parameters: Record<string, unknown>; active: boolean; checked_at: string | null; result: Found | null; waiting: number }
interface Rule { name: string; title: string; object_type_id: string }

function Define({ ws, rules, actions, interfaces, onDone, onClose }: { ws: string; rules: Rule[]; actions: ActionType[]; interfaces: Interface[]; onDone: () => void; onClose: () => void }) {
  const [ruleName, setRule] = useState(rules[0]?.name ?? "");
  const [actionName, setAction] = useState("");
  const [values, setValues] = useState<Record<string, unknown>>({});
  const [seen, setSeen] = useState<{ matching: number; first: number } | null>(null);
  const { run, busy } = useAction();
  const about = rules.find((r) => r.name === ruleName)?.object_type_id;
  const members = interfaces.find((i) => i.id === about)?.implementations.map((t) => t.object_type_id);
  const fits = actions.filter((a) => !a.lookups?.length && !a.by_function && !varies(a) && !a.parameters.some((p) => p.type === "file") && a.applies_to.some((t) => t === about || members?.includes(t)));
  const action = fits.find((a) => a.name === actionName);
  const form = useForm(ws, action, undefined, values, true);
  const body = { rule: ruleName, action: actionName, parameters: form.sent };
  const ready = action && form.ready && form.missing.length === 0;
  const reset = () => { setValues({}); setSeen(null); };
  return (
    <Modal title="Ask for an action automatically" onClose={onClose} footer={<>
      <button className="btn" onClick={onClose}>Cancel</button>
      {seen ? <button className="btn primary" disabled={busy} onClick={() => run(() => post(`/workspaces/${ws}/automations`, body), "Turned on").then((r) => { if (r) { onDone(); onClose(); } })}>Turn it on</button>
        : <button className="btn primary" disabled={busy || !ready} onClick={() => run(() => post<{ matching: number; first: number }>(`/workspaces/${ws}/automations/preview`, body)).then((r) => { if (r) setSeen(r); })}>See what it would do</button>}
    </>}>
      {/* The count belongs to these choices, so they stay put until it arrives. */}
      <fieldset disabled={busy} style={{ border: 0, margin: 0, padding: 0, minWidth: 0, display: "contents" }}>
      <Field label="When something starts to match"><select className="input" value={ruleName} onChange={(e) => { setRule(e.target.value); setAction(""); reset(); }}>{rules.map((r) => <option key={r.name} value={r.name}>{r.title}</option>)}</select></Field>
      {fits.length === 0 ? <p className="small">No action changes this kind of object yet. Define one on the <Link to={`/w/${ws}/ontology`}>Ontology page</Link>, under Actions.</p>
        : <Field label="Ask for this action"><select className="input" value={actionName} onChange={(e) => { setAction(e.target.value); reset(); }}><option value="">Choose…</option>{fits.map((a) => <option key={a.name} value={a.name}>{a.title}</option>)}</select></Field>}
      {form.error && <p className="small" style={{ color: "var(--bad)" }}>{form.error}</p>}
      {action && <Asked action={action} asked={form.asked}>{(p) => {
        const label = (p.label || human(p.name)) + (p.required ? "" : " (optional)");
        const set = (v: unknown) => { setValues({ ...values, [p.name]: v === "" ? undefined : v }); setSeen(null); };
        return p.type !== "object" ? <InputField key={p.name} label={label} p={p} value={form.sent[p.name]} set={set} />
          : <Field key={p.name} label={`${label}: object ${p.several ? "IDs with a space in between, the same ones" : "ID, the same one"} every time`}><input className="input mono" value={[form.sent[p.name] ?? ""].flat().join(" ")} onChange={(e) => set(p.several ? (e.target.value.trim() ? e.target.value.split(" ") : "") : e.target.value.trim())} /></Field>;
      }}</Asked>}
      </fieldset>
      {seen ? <p className="small" data-testid="automation-preview">{seen.matching} {seen.matching === 1 ? "object matches" : "objects match"} today{seen.matching > seen.first ? `. The first ${seen.first} go to the review queue, and the rest follow as you decide those` : seen.matching ? ", and will go to the review queue" : ""}.</p>
        : <p className="small muted">Nothing changes by itself. Each request waits in the review queue until a person approves it.</p>}
    </Modal>
  );
}

function Last({ a }: { a: Automation }) {
  const r = a.result;
  if (!r) return <span className="muted">Not checked yet</span>;
  if (r.problem) return <span style={{ color: "var(--warn)" }}>{r.problem}.</span>;
  return (
    <div className="stack tight">
      <span>{r.matching} matching</span>
      {!!r.held_back && <span className="xs muted">{r.held_back} more will follow as you decide the waiting ones</span>}
      {r.refused?.map((x) => <span key={x.reason} className="xs muted">{x.objects} not asked: {x.reason}</span>)}
    </div>
  );
}

/** Rules that put a request in the review queue. Owners only. */
export function AutomationsPanel({ ws, rules, interfaces }: { ws: string; rules: Rule[]; interfaces: Interface[] }) {
  const state = useApi<{ items: Automation[] }>(`/workspaces/${ws}/automations`, [ws]);
  const actions = useApi<{ items: ActionType[] }>(`/workspaces/${ws}/action-types`, [ws]);
  const [defining, setDefining] = useState(false);
  const { run, busy } = useAction();
  useOnEvents(state.reload, 3000);
  const act = (work: () => Promise<unknown>, said: string) => run(work, said).then((r) => { if (r) state.reload(); });
  if (!rules.length && !state.error && !state.data?.items.length) return null;
  return (
    <div className="panel">
      <div className="panel-head"><div><h2>Automatic requests</h2><p className="small muted">When something starts to match a rule, DataGram fills in an action and asks a person to approve it.</p></div>
        <button className="btn" disabled={!actions.data || !rules.length} onClick={() => setDefining(true)}><Plus size={14} /> New automatic request</button></div>
      {actions.error && <div style={{ padding: 12 }}><ErrorBox error={actions.error} onRetry={actions.reload} /></div>}
      <Async state={state}>{(d) => d.items.length === 0 ? <Empty title="None yet"><p>For example: when an invoice is overdue, ask to put the customer on hold.</p></Empty> : (
        <div className="table-wrap"><table className="data" data-testid="automations">
          <thead><tr><th>When this matches</th><th>Ask for</th><th>Last check</th><th>Waiting</th><th /></tr></thead>
          <tbody>{d.items.map((a) => (
            <tr key={a.id}>
              <td style={{ fontWeight: 500 }}>{a.rule ?? "Deleted rule"}{!a.active && <> <Badge>paused</Badge></>}</td>
              <td>{a.action ?? "Deleted action"}<div className="xs muted">{Object.entries(a.parameters).map(([k, v]) => `${human(k)}: ${String(v)}`).join(", ")}</div></td>
              <td className="small"><Last a={a} />{a.checked_at && <div className="xs muted">{stamp(a.checked_at)}</div>}</td>
              <td>{a.waiting ? <Link className="btn sm" to={`/w/${ws}/reviews`}>{a.waiting} to decide</Link> : "None"}</td>
              <td className="nowrap">
                {a.active && <button className="btn sm ghost icon" aria-label={`Check ${a.rule} now`} title="Check now" disabled={busy} onClick={() => act(() => post(`/workspaces/${ws}/automations/${a.id}/check`), "Checking now").then(() => setTimeout(state.reload, 2500))}><RefreshCw size={13} /></button>}
                <button className="btn sm ghost icon" aria-label={`${a.active ? "Pause" : "Resume"} ${a.rule}`} title={a.active ? "Pause" : "Resume"} disabled={busy} onClick={() => act(() => patch(`/workspaces/${ws}/automations/${a.id}`, { active: !a.active }), a.active ? "Paused" : "Resumed")}>{a.active ? <Pause size={13} /> : <Play size={13} />}</button>
                <button className="btn sm ghost icon" aria-label={`Delete ${a.rule}`} title="Delete" disabled={busy} onClick={() => act(() => del(`/workspaces/${ws}/automations/${a.id}`), "Deleted. Requests already waiting stay in the queue.")}><Trash2 size={13} /></button>
              </td>
            </tr>
          ))}</tbody>
        </table></div>
      )}</Async>
      {defining && <Define ws={ws} rules={rules} actions={(actions.data?.items ?? []).filter((a) => a.starts_from === "object")} interfaces={interfaces} onDone={() => { state.reload(); setTimeout(state.reload, 2500); }} onClose={() => setDefining(false)} />}
    </div>
  );
}
