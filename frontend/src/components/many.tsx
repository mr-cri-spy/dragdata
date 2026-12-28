import { useState } from "react";
import { post } from "../api";
import { show } from "../format";
import { Asked, human, InputField, type ActionType } from "./actions";
import { useForm, varies } from "./forms";
import { Field, Modal, useAction, useToast } from "./ui";

export const MAX_MANY = 200;
interface Plan { total: number; deletes: boolean; sets: { property: string; value: unknown }[]; will: { id: string; title: string; now: unknown[] }[]; skipped: { id: string; title: string; why: string }[]; requires_approval: boolean; shown: string }

/** An action that only fills in properties or deletes can run on many objects; the others need a look at each one. */
export const runsOnMany = (a: ActionType, typeId: string, role: string) => !a.problem && a.applies_to.includes(typeId) && (a.required_role === "editor" || role === "owner")
  && !a.lookups?.length && !varies(a) && a.edits.every((e) => e.op === "set_property" || e.op === "delete_object") && !a.parameters.some((p) => p.type === "object" || p.type === "file");

/** Fill in, see what would change on each object, then run. What runs is exactly what was shown. */
export function RunOnMany({ ws, action, explored, onDone, onClose }: { ws: string; action: ActionType; explored: unknown; onDone: () => void; onClose: () => void }) {
  const [values, setValues] = useState<Record<string, unknown>>({});
  const [note, setNote] = useState("");
  const [plan, setPlan] = useState<Plan | null>(null);
  const [together] = useState(() => crypto.randomUUID());
  const { run, busy } = useAction();
  const toast = useToast();
  const base = `/workspaces/${ws}/explore/actions/${action.name}`;
  const form = useForm(ws, action, undefined, values);
  const missing = !form.ready || form.missing.length > 0;
  const look = () => run(() => post<Plan>(`${base}/plan`, { explored, parameters: form.sent, note })).then((p) => { if (p) setPlan(p); });
  const go = () => run(() => post<{ objects: number; waiting: boolean }>(`${base}/runs`, { explored, parameters: form.sent, note, shown: plan?.shown, together })).then((r) => {
    if (!r) { setPlan(null); return; }
    toast(r.waiting ? `Sent ${r.objects} for approval, as one request.` : `${plan?.deletes ? "Deleted" : "Changed"} ${r.objects}. You can undo them together under Recent changes on the Ontology page, or on any of the objects.`);
    onDone(); onClose();
  });
  const why = Object.entries((plan?.skipped ?? []).reduce<Record<string, string[]>>((all, s) => ({ ...all, [s.why]: [...(all[s.why] ?? []), s.title] }), {}));
  return (
    <Modal title={action.title} onClose={onClose} footer={<>
      <button className="btn" onClick={plan ? () => setPlan(null) : onClose} disabled={busy}>{plan ? "Back" : "Cancel"}</button>
      {plan ? <button className="btn primary" disabled={busy || plan.will.length === 0} onClick={go}>{busy ? "Working…" : `${plan.requires_approval ? "Send for approval" : "Run"} (${plan.will.length})`}</button>
        : <button className="btn primary" disabled={busy || missing} onClick={look}>See what changes</button>}
    </>}>
      {!plan ? <>
        {action.description && <p className="small muted">{action.description}</p>}
        {form.error && <p className="small" style={{ color: "var(--bad)" }}>{form.error}</p>}
        <Asked action={action} asked={form.asked}>{(p) => <InputField key={p.name} label={(p.label || human(p.name)) + (p.required ? "" : " (optional)")} p={p} value={form.sent[p.name]} set={(v) => setValues({ ...values, [p.name]: v === "" ? undefined : v })} />}</Asked>
        <Field label="Note for the record (optional)"><input className="input" maxLength={500} value={note} onChange={(e) => setNote(e.target.value)} /></Field>
        <p className="small muted">Nothing changes yet. First you see the list.</p>
      </> : <div className="stack" data-testid="many-plan">
        <p><b>{plan.will.length} of {plan.total} would {plan.deletes ? "be deleted, with their links" : "change"}.</b> Either all of them are or none is.{plan.requires_approval && " Someone approves them as one request first."}</p>
        {plan.will.length > 0 && <div className="table-wrap" style={{ maxHeight: 300, overflow: "auto" }}><table className="data">
          <thead><tr><th>Name</th>{plan.sets.map((s) => <th key={s.property}>{human(s.property)}</th>)}</tr></thead>
          <tbody>{plan.will.map((w) => <tr key={w.id}><td>{w.title}</td>{plan.sets.map((s, i) => <td key={s.property}><span className="muted">{show(w.now[i])}</span> → <b>{show(s.value)}</b></td>)}</tr>)}</tbody>
        </table></div>}
        {why.map(([w, titles]) => <div key={w} className="small"><b>{titles.length} left out: {w}</b><div className="muted" style={{ maxHeight: 80, overflow: "auto" }}>{titles.join(", ")}</div></div>)}
      </div>}
    </Modal>
  );
}
