import { useState } from "react";
import { Send, SlidersHorizontal } from "lucide-react";
import { get, post, put } from "../api";
import { stamp } from "../format";
import { Async, Badge, Field, Modal, useAction, useApi } from "./ui";

type Section = Record<string, boolean | number | number[]>;
type Checks = Record<string, Section>;
interface Saved { version: number; checks: Checks; defaults: Checks; history: { version: number; created_at: string; by: string | null }[] }
interface Effect { opened: number; cleared: number; active: number; high_priority: number; open_exposure: number }

/** One row per check: what it looks for, and the settings that belong to it. */
const CHECKS: [string, string, string, [string, string][]][] = [
  ["delivered_not_invoiced", "Delivered, not invoiced", "Goods were accepted but the order has no invoice.", [["wait_days", "Wait this many days"]]],
  ["overdue_invoice", "Overdue invoice", "Nothing is paid and the due date has passed.", [["grace_days", "Extra days allowed"], ["minimum_balance", "Ignore balances up to (₹)"]]],
  ["short_payment", "Short payment", "Part of the invoice is paid and a balance is left.", [["minimum_balance", "Ignore balances up to (₹)"]]],
  ["duplicate_invoice", "Possible duplicate", "The same invoice number appears more than once.", []],
  ["po_mismatch", "Purchase order mismatch", "The invoice differs from its order by more than both limits.", [["tolerance_amount", "Allowed difference (₹)"], ["tolerance_percent", "Allowed difference (%)"]]],
  ["unmatched_payment", "Unmatched receipt", "A payment names no invoice we know.", []],
  ["receipt_not_in_bank", "Receipt not in the bank statement", "The books show a receipt that the imported bank statements do not.", [["wait_days", "Days for it to reach the bank"]]],
];

const rupees = (n: number) => "₹" + n.toLocaleString("en-IN", { maximumFractionDigits: 0 });
const cases = (n: number) => `${n} case${n === 1 ? "" : "s"}`;

function NumberField({ label, value, disabled, onChange }: { label: string; value: number; disabled: boolean; onChange: (n: number) => void }) {
  return <Field label={label}><input className="input" type="number" min={0} step="any" disabled={disabled} value={Number.isNaN(value) ? "" : value} onChange={(e) => onChange(e.target.valueAsNumber)} /></Field>;
}

export function ChecksButton({ ws, isOwner, onSaved }: { ws: string; isOwner: boolean; onSaved: () => void }) {
  const [open, setOpen] = useState(false);
  return <>
    <button className="btn" onClick={() => setOpen(true)}><SlidersHorizontal size={14} /> Checks</button>
    {open && <ChecksModal ws={ws} isOwner={isOwner} onClose={() => setOpen(false)} onSaved={() => { setOpen(false); onSaved(); }} />}
  </>;
}

function ChecksModal({ ws, isOwner, onClose, onSaved }: { ws: string; isOwner: boolean; onClose: () => void; onSaved: () => void }) {
  const saved = useApi<Saved>(`/workspaces/${ws}/cashflow/checks`, [ws]);
  const [edited, setEdited] = useState<Checks | null>(null);
  const [effect, setEffect] = useState<Effect | null>(null);
  const { run, busy } = useAction();
  const now = edited ?? saved.data?.checks;
  const change = (section: string, key: string, value: Section[string]) => {
    if (!now) return;
    setEdited({ ...now, [section]: { ...now[section], [key]: value } });
    setEffect(null);
  };
  const preview = () => run(() => post<Effect>(`/workspaces/${ws}/cashflow/checks/preview`, now)).then((r) => r && setEffect(r));
  const save = () => run(() => put(`/workspaces/${ws}/cashflow/checks`, { version: saved.data?.version, checks: now }), "Checks saved and run again").then((r) => r && onSaved());
  const steps = (now?.ranking.value_steps ?? []) as number[];
  return (
    <Modal title="CashFlow checks" onClose={onClose} footer={isOwner ? <>
      <button className="btn" disabled={busy || !saved.data} onClick={() => { setEdited(saved.data!.defaults); setEffect(null); }}>Use the defaults</button>
      <button className="btn" disabled={busy || !edited} onClick={preview}>See the effect</button>
      <button className="btn primary" disabled={busy || !effect} onClick={save}>Save and run</button>
    </> : undefined}>
      <Async state={saved}>
        {(d) => !now ? null : <>
          <p className="small muted">
            {isOwner ? "Choose when each check raises a case. See the effect before you save." : "A workspace owner can change these."}
            {" "}{d.version === 0 ? "These are the defaults." : `Version ${d.version}, saved ${stamp(d.history[0].created_at)} by ${d.history[0].by ?? "a former member"}.`}
          </p>
          {CHECKS.map(([kind, name, about, fields]) => (
            <fieldset key={kind} className="check-set" disabled={!isOwner}>
              <label className="check"><input type="checkbox" checked={now[kind].enabled as boolean} onChange={(e) => change(kind, "enabled", e.target.checked)} /> <strong>{name}</strong></label>
              <p className="small muted">{about}</p>
              <div className="check-fields">
                {fields.map(([key, label]) => <NumberField key={key} label={label} disabled={!now[kind].enabled} value={now[kind][key] as number} onChange={(n) => change(kind, key, n)} />)}
                <NumberField label="Risk points (0 to 25)" disabled={!now[kind].enabled} value={now[kind].risk_points as number} onChange={(n) => change(kind, "risk_points", n)} />
              </div>
            </fieldset>
          ))}
          <fieldset className="check-set" disabled={!isOwner}>
            <strong>Ranking</strong>
            <p className="small muted">A larger amount earns more points: 5, 10, 20 or 30, split at the three amounts below.</p>
            <div className="check-fields">
              {steps.map((step, i) => <NumberField key={i} label={`Amount ${i + 1} (₹)`} disabled={false} value={step} onChange={(n) => change("ranking", "value_steps", steps.map((s, j) => (j === i ? n : s)))} />)}
              <NumberField label="Medium priority from" disabled={false} value={now.ranking.medium_from as number} onChange={(n) => change("ranking", "medium_from", n)} />
              <NumberField label="High priority from" disabled={false} value={now.ranking.high_from as number} onChange={(n) => change("ranking", "high_from", n)} />
            </div>
          </fieldset>
          {effect && <p className="small" role="status" data-testid="check-effect">
            Saving opens {cases(effect.opened)} and clears {cases(effect.cleared)}. The queue would hold {cases(effect.active)}, {effect.high_priority} of them high priority, worth {rupees(effect.open_exposure)}.
          </p>}
        </>}
      </Async>
    </Modal>
  );
}

// ------------------------------------------------------------------ one case
interface Entry { id: string; action: string; note: string; created_at: string; by: string | null; detail: { message?: string } }
const DID: Record<string, string> = {
  start_review: "Review started", resolve: "Marked resolved", dismiss: "Dismissed", reopen: "Reopened",
  cleared: "Cleared, the checks no longer find it", found_again: "Opened again, the checks found it again", follow_up_sent: "Follow-up sent",
};

export function CaseHistory({ ws, id, refresh }: { ws: string; id: string; refresh: unknown }) {
  const state = useApi<{ items: Entry[] }>(`/workspaces/${ws}/cashflow/exceptions/${id}/history`, [ws, id, refresh]);
  if (!state.data?.items.length) return null;
  return (
    <div data-testid="case-history">
      <h3 className="cashflow-section-title">History</h3>
      <ul className="case-history">{state.data.items.map((e) => (
        <li key={e.id} className="small">
          <strong>{DID[e.action] ?? e.action}</strong> <span className="muted">{e.by ? `by ${e.by}, ` : ""}{stamp(e.created_at)}</span>
          {e.note && <div>{e.note}</div>}
          {e.detail.message && <details><summary>Message</summary><p>{e.detail.message}</p></details>}
        </li>
      ))}</ul>
    </div>
  );
}

export function FollowUpButton({ ws, id, onSent }: { ws: string; id: string; onSent: () => void }) {
  const path = `/workspaces/${ws}/cashflow/exceptions/${id}/follow-up`;
  const [draft, setDraft] = useState<{ subject: string; message: string; receivers: number } | null>(null);
  const { run, busy } = useAction();
  const send = () => run(() => post(path, { subject: draft!.subject, message: draft!.message }), "Follow-up sent to your connected system").then((r) => { if (r) { setDraft(null); onSent(); } });
  return <>
    <button className="btn" disabled={busy} onClick={() => run(() => get<NonNullable<typeof draft>>(path)).then((r) => r && setDraft(r))}><Send size={14} /> Write follow-up</button>
    {draft && (
      <Modal title="Follow-up" onClose={() => setDraft(null)} footer={<>
        <button className="btn" onClick={() => setDraft(null)}>Cancel</button>
        <button className="btn primary" disabled={busy || !draft.receivers || !draft.subject.trim() || !draft.message.trim()} onClick={send}>Send to connected system</button>
      </>}>
        <Field label="Subject"><input className="input" maxLength={200} value={draft.subject} onChange={(e) => setDraft({ ...draft, subject: e.target.value })} /></Field>
        <Field label="Message"><textarea className="input" rows={12} maxLength={5000} value={draft.message} onChange={(e) => setDraft({ ...draft, message: e.target.value })} /></Field>
        {draft.receivers
          ? <p className="small muted">DataGram does not send email itself. The text and this case go to the webhooks your owner connected, which deliver it.</p>
          : <p className="small"><Badge tone="warn">Not connected</Badge> You can copy this text. To send it from here, an owner adds a webhook for CashFlow follow-ups on the Integrations page.</p>}
      </Modal>
    )}
  </>;
}
