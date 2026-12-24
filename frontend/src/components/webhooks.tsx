import { useState } from "react";
import { Plus, Send, Trash2 } from "lucide-react";
import { del, post } from "../api";
import { stamp } from "../format";
import { Async, Badge, Empty, Field, Modal, useAction, useApi } from "./ui";

interface Hook { id: string; name: string; url: string; events: string[]; created_at: string }
interface Delivery { id: string; webhook_id: string; event: string; status: "pending" | "delivered" | "failed"; attempts: number; last_error: string; created_at: string; next_attempt_at: string }
const EVENT: Record<string, string> = { "action.applied": "A change is applied", "action.undone": "A change is undone", "cashflow.follow_up": "Someone sends a CashFlow follow-up", test: "Test" };
const TONE = { pending: "warn", delivered: "ok", failed: "bad" } as const;

/** Owners connect outside systems here. Rendered for owners only; the API enforces it too. */
export function WebhooksPanel({ ws }: { ws: string }) {
  const state = useApi<{ items: Hook[]; deliveries: Delivery[] }>(`/workspaces/${ws}/webhooks`, [ws]);
  const [adding, setAdding] = useState(false);
  const [secret, setSecret] = useState<string | null>(null);
  const [form, setForm] = useState({ name: "", url: "https://", applied: true, undone: true, followUp: false });
  const { run, busy } = useAction();
  const add = () => run(() => post<{ secret: string }>(`/workspaces/${ws}/webhooks`, {
    name: form.name, url: form.url, events: [form.applied && "action.applied", form.undone && "action.undone", form.followUp && "cashflow.follow_up"].filter(Boolean),
  })).then((r) => { if (r) { setSecret(r.secret); setAdding(false); state.reload(); } });
  return (
    <div className="panel" data-testid="webhooks">
      <div className="panel-head">
        <div><h2>Webhooks</h2><p className="small muted">Tell another system, such as your ERP or an automation tool, when a change is applied or undone, or someone sends a CashFlow follow-up.</p></div>
        <button className="btn primary" onClick={() => setAdding(true)}><Plus size={14} /> Add webhook</button>
      </div>
      <Async state={state}>
        {(d) => d.items.length === 0 ? <Empty title="No webhooks yet" /> : <>
          <div className="table-wrap"><table className="data">
            <thead><tr><th>Name</th><th>Address</th><th>Sent when</th><th /></tr></thead>
            <tbody>{d.items.map((h) => (
              <tr key={h.id}>
                <td style={{ fontWeight: 500 }}>{h.name}</td><td className="mono xs">{h.url}</td><td className="small">{h.events.map((e) => EVENT[e]).join(", ")}</td>
                <td><span className="row">
                  <button className="btn sm" disabled={busy} onClick={() => run(() => post(`/workspaces/${ws}/webhooks/${h.id}/test`), "Test queued. Refresh in a few seconds to see the result.").then(state.reload)}><Send size={13} /> Send a test</button>
                  <button className="btn sm ghost icon" aria-label={`Delete ${h.name}`} disabled={busy} onClick={() => run(() => del(`/workspaces/${ws}/webhooks/${h.id}`), "Webhook deleted").then(state.reload)}><Trash2 size={13} /></button>
                </span></td>
              </tr>
            ))}</tbody>
          </table></div>
          {d.deliveries.length > 0 && <>
            <div className="panel-head"><h3>Recent deliveries</h3><button className="btn sm" onClick={state.reload}>Refresh</button></div>
            <div className="table-wrap"><table className="data">
              <thead><tr><th>Webhook</th><th>Event</th><th>Status</th><th className="num">Tries</th><th>Detail</th><th>When</th><th /></tr></thead>
              <tbody>{d.deliveries.map((x) => (
                <tr key={x.id}>
                  <td>{d.items.find((h) => h.id === x.webhook_id)?.name}</td><td className="small">{EVENT[x.event] ?? x.event}</td>
                  <td><Badge tone={TONE[x.status]}>{x.status}</Badge></td><td className="num">{x.attempts}</td>
                  <td className="small">{x.last_error || "–"}{x.status === "pending" && x.attempts > 0 && <>. Next try {stamp(x.next_attempt_at)}</>}</td>
                  <td className="nowrap xs muted">{stamp(x.created_at)}</td>
                  <td>{x.status === "failed" && <button className="btn sm" disabled={busy} onClick={() => run(() => post(`/workspaces/${ws}/webhook-deliveries/${x.id}/retry`), "Queued again").then(state.reload)}>Send again</button>}</td>
                </tr>
              ))}</tbody>
            </table></div>
          </>}
        </>}
      </Async>
      {adding && (
        <Modal title="Add webhook" onClose={() => setAdding(false)} footer={<><button className="btn" onClick={() => setAdding(false)}>Cancel</button><button className="btn primary" disabled={busy || !form.name || form.url.length < 9 || !(form.applied || form.undone || form.followUp)} onClick={add}>Add webhook</button></>}>
          <Field label="Name"><input className="input" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></Field>
          <Field label="Address (HTTPS, on the public internet)"><input className="input" type="url" value={form.url} onChange={(e) => setForm({ ...form, url: e.target.value })} /></Field>
          <label className="check"><input type="checkbox" checked={form.applied} onChange={(e) => setForm({ ...form, applied: e.target.checked })} /> When a change is applied</label>
          <label className="check"><input type="checkbox" checked={form.undone} onChange={(e) => setForm({ ...form, undone: e.target.checked })} /> When a change is undone</label>
          <label className="check"><input type="checkbox" checked={form.followUp} onChange={(e) => setForm({ ...form, followUp: e.target.checked })} /> When someone sends a CashFlow follow-up</label>
          <p className="small muted">The changed values, or the follow-up and its case, are sent to this address.</p>
        </Modal>
      )}
      {secret && (
        <Modal title="Copy the signing secret now" onClose={() => setSecret(null)} footer={<button className="btn primary" onClick={() => setSecret(null)}>I have copied it</button>}>
          <p className="small">The receiver uses this secret to check that a message really came from DataGram. It is shown only once.</p>
          <input className="input mono" readOnly aria-label="Signing secret" value={secret} onFocus={(e) => e.target.select()} />
        </Modal>
      )}
    </div>
  );
}
