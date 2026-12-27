/** Functions that an owner writes in code, with the examples that each version has to get right. */
import { useEffect, useState } from "react";
import { Check, Pencil, Plus, Trash2, X } from "lucide-react";
import { del, post, put } from "../api";
import { stamp } from "../format";
import { Async, Badge, Empty, Field, Modal, useAction, useApi } from "./ui";

type Value = string | number | boolean | null;
interface Input { name: string; kind: string; blank: boolean }
type Given = Value | Value[];
interface Example { given: Given[]; gives: Given; today?: string | null }
interface CodeFunction {
  on_records?: boolean;
  name: string; version: number; code: string; examples: Example[]; by: string | null; at: string; used_by: string[]; use: string; about: string;
  inputs: Input[]; gives: string | null; problem: string | null; earlier: { version: number; code: string; by: string | null; at: string }[];
}
interface Tried { on_records: boolean; use: string; inputs: Input[]; gives: string; examples: { gives: Given; problem: string | null; right: boolean }[] }

const START = `def late_fee(amount: number, days: number) -> number:
    """What a late payer owes on top."""
    fee = 0
    for after, rate in [[30, 0.01], [90, 0.02]]:
        if days > after:
            fee = amount * rate
    return round(fee, 2)
`;
const CHANGES = `def settle(customer: Customer, received: number) -> changes:
    """Pays the oldest open invoices first."""
    for invoice in sorted(customer.linked(Invoice), key=lambda i: i.due):
        part = min(received, invoice.amount - invoice.paid)
        if part > 0:
            change(invoice, paid=invoice.paid + part)
            received -= part
`;
const said = (v: Value | undefined) => (v === null || v === undefined ? "" : v === true ? "yes" : v === false ? "no" : String(v));
const isList = (i: Input) => i.kind.startsWith("list of ");
const fits = (e: Example, inputs: Input[], gives = ""): Example => ({ ...e, gives: !gives ? e.gives : gives.startsWith("list of ") ? (Array.isArray(e.gives) || e.gives === null ? e.gives : [e.gives]) : Array.isArray(e.gives) ? e.gives[0] ?? null : e.gives, given: inputs.map((input, i) => {
  const v = e.given[i] ?? null;
  return isList(input) ? (Array.isArray(v) ? v : v === null ? [] : [v]) : Array.isArray(v) ? v[0] ?? null : v;
}) });
// The values of a list with ; between them. One that is blank has nothing before its ; and so the last one needs its own.
const listed = (v: Value[]) => v.map(said).join("; ") + (v.length > 0 && !said(v[v.length - 1]) ? ";" : "");
const unlisted = (text: string): Value[] => {
  const parts = text.split(";").map((p) => p.trim());
  return (parts[parts.length - 1] ? parts : parts.slice(0, -1)).map((p) => p || null);
};

/** Keeps what is typed as it is typed, so that a ; at the end does not vanish. */
function ListInput({ label, value, onChange }: { label: string; value: Value[]; onChange: (v: Value[]) => void }) {
  const [text, setText] = useState(listed(value));
  const shown = JSON.stringify(unlisted(text)) === JSON.stringify(value.map((v) => said(v) || null)) ? text : listed(value);
  return <input className="input" aria-label={label} value={shown} placeholder="1; 2; 3" onChange={(e) => { setText(e.target.value); onChange(unlisted(e.target.value)); }} />;
}

function Edit({ ws, old, onClose, onSaved }: { ws: string; old: CodeFunction | null; onClose: () => void; onSaved: () => void }) {
  const [code, setCode] = useState(old?.code ?? START);
  const [examples, setExamples] = useState<Example[]>(old?.examples ?? [{ given: ["1000", "45"], gives: "10" }]);
  const [inputs, setInputs] = useState<Input[]>(old?.inputs ?? []);
  const [gives, setGives] = useState(old?.gives ?? "");
  const [readsRecords, setReadsRecords] = useState(!!old?.on_records);
  const [result, setResult] = useState<{ of: string; d?: Tried; error?: string } | null>(null);
  const { run, busy } = useAction();
  const asked = JSON.stringify([code, examples]);
  useEffect(() => {
    let current = true;
    const timer = setTimeout(() => {
      // First what goes in, as that says how many values an example has.
      post<Tried>(`/workspaces/${ws}/functions/try`, { code, examples: [] }).then((shape) => {
        if (!current) return null;
        setInputs(shape.inputs); setGives(shape.gives); setReadsRecords(shape.on_records);
        if (shape.on_records) return shape;
        return post<Tried>(`/workspaces/${ws}/functions/try`, { code, examples: examples.map((e) => fits(e, shape.inputs, shape.gives)) });
      }).then((d) => { if (d && current) setResult({ of: asked, d }); }, (e: Error) => { if (current) setResult({ of: asked, error: e.message }); });
    }, 400);
    return () => { current = false; clearTimeout(timer); };
  }, [ws, code, examples, asked]);
  const change = (i: number, how: (e: Example) => Example) => setExamples(examples.map((e, at) => (at === i ? how(fits(e, inputs)) : e)));
  const fresh = result?.of === asked ? result : null;
  const onRecords = fresh?.d ? fresh.d.on_records : readsRecords;  // an example cannot hold a record
  const right = !!fresh?.d && (onRecords || examples.length > 0 && fresh.d.examples.every((e) => e.right));
  const dated = /\btoday\s*\(/.test(code);
  const save = () => run(() => put(`/workspaces/${ws}/functions`, { code, examples: onRecords ? [] : examples.map((e) => fits(e, inputs, gives)), replaces: old?.version ?? 0 }), "Function saved")
    .then((r) => { if (r) { onSaved(); onClose(); } });
  return (
    <Modal wide title={old ? `Function ${old.name}` : "New function"} onClose={onClose} footer={<>
      <button className="btn" onClick={onClose}>Cancel</button>
      <button className="btn primary" disabled={busy || !right} onClick={save}>Save</button>
    </>}>
      <Field label="Code"><textarea className="input mono" rows={12} maxLength={4000} spellCheck={false} value={code} onChange={(e) => setCode(e.target.value)} /></Field>
      {old && old.used_by.length > 0 && <p className="xs muted">Used by {old.used_by.join(", ")}. What goes in and what comes out have to stay of the same kind.</p>}
      <div className="small" role="status" data-testid="code-result">{fresh?.error ? <p style={{ color: "var(--bad)" }}>{fresh.error}.</p>
        : fresh?.d ? <p>{fresh.d.use} {fresh.d.gives === "changes" ? "says what has to change. An action calls it, and shows everything it would change before it is run." : onRecords ? `gives a ${fresh.d.gives}. It reads records, so only an action can use it, as a value that is looked up.` : `gives a ${fresh.d.gives}.`} {onRecords ? "" : examples.length === 0 ? "Add an example to save it." : right ? "Every example comes out as it says." : "Not every example comes out as it says."}</p> : <p className="muted">Trying…</p>}</div>
      {!old && code === START && <button type="button" className="btn sm" style={{ alignSelf: "flex-start" }} onClick={() => setCode(CHANGES)}>Start from one that changes records</button>}
      {!onRecords && <div className="table-wrap"><table className="data" data-testid="code-examples">
        <thead><tr>{inputs.map((i) => <th key={i.name}>{i.name}<div className="xs muted">{i.kind}{i.blank ? (isList(i) ? " or blanks" : " or blank") : ""}</div></th>)}{dated && <th>On the day</th>}<th>Has to give</th><th>Gives</th><th aria-label="Remove" /></tr></thead>
        <tbody>{examples.map((e, i) => {
          const got = fresh?.d?.examples[i];
          return (
            <tr key={i}>
              {inputs.map((input, at) => <td key={input.name}>{isList(input) ? <ListInput label={`${input.name} in example ${i + 1}`} value={fits(e, inputs).given[at] as Value[]}
                onChange={(list) => change(i, (x) => ({ ...x, given: x.given.map((v, n) => (n === at ? list : v)) }))} />
                : <input className="input" aria-label={`${input.name} in example ${i + 1}`} value={said(fits(e, inputs).given[at] as Value)} placeholder={input.kind === "date" ? "2026-12-31" : input.kind === "yes or no" ? "yes" : "blank"}
                onChange={(ev) => change(i, (x) => ({ ...x, given: x.given.map((v, n) => (n === at ? ev.target.value || null : v)) }))} />}</td>)}
              {dated && <td><input className="input" type="date" aria-label={`Day of example ${i + 1}`} value={e.today ?? ""} onChange={(ev) => change(i, (x) => ({ ...x, today: ev.target.value || null }))} /></td>}
              <td>{gives.startsWith("list of ") ? <ListInput label={`What example ${i + 1} has to give`} value={(fits(e, inputs, gives).gives ?? []) as Value[]} onChange={(list) => change(i, (x) => ({ ...x, gives: list }))} />
                : <input className="input" aria-label={`What example ${i + 1} has to give`} value={said(fits(e, inputs, gives).gives as Value)} placeholder="blank" onChange={(ev) => change(i, (x) => ({ ...x, gives: ev.target.value || null }))} />}</td>
              <td className="small">{got && <span className="row" style={{ color: got.right ? "var(--ok)" : "var(--bad)" }}>{got.right ? <Check size={13} aria-label="Right" /> : <X size={13} aria-label="Not right" />} {got.problem ?? ((Array.isArray(got.gives) ? listed(got.gives) : said(got.gives)) || "blank")}</span>}</td>
              <td><button type="button" className="btn sm ghost icon" aria-label={`Remove example ${i + 1}`} onClick={() => setExamples(examples.filter((_, at) => at !== i))}><Trash2 size={12} /></button></td>
            </tr>
          );
        })}</tbody>
      </table></div>}
      {!onRecords && (inputs.some(isList) || gives.startsWith("list of ")) && <p className="xs muted">Write the values of a list with ; between them, as in 100; 250.5; 70.</p>}
      {!onRecords && <button type="button" className="btn sm" style={{ alignSelf: "flex-start" }} disabled={examples.length >= 20} onClick={() => setExamples([...examples, { given: inputs.map((x) => (isList(x) ? [] : null)), gives: null }])}><Plus size={13} /> Add an example</button>}
      <details className="more"><summary>What the code can do</summary>
        <div className="small stack tight">
          <p>It is a small part of Python: names, if, for, while, lists, tables such as {"{\"A\": 1}"}, and text such as {"f\"{x:.2f}\""}. An input is a number, text, date or yesno. Without a value for one, the function gives a blank. Write <span className="mono">days: number | None</span> to handle the blank yourself.</p>
          <p className="mono xs">len min max sum abs round range sorted zip floor ceil str number date today</p>
          <p className="mono xs">.lower() .upper() .strip() .split() .replace() .join() .startswith() .endswith() .isdigit() .append() .get() .weekday() .year .month .day</p>
          <p>It can call the other functions here by their name, up to five deep.</p>
          <p>It cannot read files or the web, and it stops after 20,000 steps. In a formula it cannot read objects either. Hand it the values it needs from a formula, such as <span className="mono">late_fee(amount, days_between(due, today()))</span>.</p>
          <p>An input can also be a list, such as <span className="mono">amounts: list[number]</span>. A formula fills it with a value of each linked record: <span className="mono">still_open(list(Invoice, amount))</span>. Two lists of the same records are in the same order, so <span className="mono">zip(dates, amounts)</span> puts what belongs together side by side.</p>
          <p>It can also give a list: <span className="mono">-&gt; list[number | None]</span>. An action can then write one value on each linked record, such as a payment spread over the oldest invoices. A blank leaves that record as it is.</p>
          <p>With <span className="mono">-&gt; changes</span> it decides everything that an action changes. An input can then be a record, as in <span className="mono">customer: Customer</span> or <span className="mono">order: "Sales order"</span>. Read a property as <span className="mono">customer.city</span> or <span className="mono">customer["Credit limit"]</span>, follow a link with <span className="mono">customer.linked(Invoice)</span>, and search with <span className="mono">find(Invoice, state="open")</span>.</p>
          <p className="mono xs">change(invoice, paid=100) create(Booking, amount=100) link(booking, invoice) unlink(booking, invoice) delete(booking)</p>
          <p>One that gives a number, text or date can read, follow and search records too. An action uses what it gives as a value that is looked up.</p>
          <p>Nothing changes while it runs. The list of changes is shown first, and all of them are made together, or none is.</p>
        </div>
      </details>
      {old && old.earlier.length > 0 && <details className="more"><summary>Earlier versions ({old.earlier.length})</summary>
        <div className="stack tight">{old.earlier.map((v) => <div key={v.version}>
          <div className="row between small"><span>Version {v.version}, {v.by}, {stamp(v.at)}</span><button type="button" className="btn sm" onClick={() => setCode(v.code)}>Put this code above</button></div>
          <pre className="xs">{v.code}</pre>
        </div>)}</div>
      </details>}
    </Modal>
  );
}

export function CodeFunctionsPanel({ ws, isOwner, onChanged }: { ws: string; isOwner: boolean; onChanged: () => void }) {
  const state = useApi<{ items: CodeFunction[] }>(`/workspaces/${ws}/functions`, [ws]);
  const [editing, setEditing] = useState<CodeFunction | "new" | null>(null);
  const { run, busy } = useAction();
  const changed = () => { state.reload(); onChanged(); };
  return (
    <div className="stack">
      <div className="row between wrap">
        <p className="small muted" style={{ margin: 0, maxWidth: 640 }}>A function in code works out what a formula cannot say, such as a fee with several rates. A formula then calls it by its name, on an object type, in a metric or inside an action. Owners write them.</p>
        {isOwner && <button className="btn primary" onClick={() => setEditing("new")}><Plus size={14} /> New function</button>}
      </div>
      <div className="panel"><Async state={state}>{(d) => d.items.length === 0 ? <Empty title="No functions yet" /> : (
        <div className="table-wrap"><table className="data" data-testid="code-functions">
          <thead><tr><th>Function</th><th>Gives</th><th>Used by</th><th>Version</th><th aria-label="Change" /></tr></thead>
          <tbody>{d.items.map((f) => (
            <tr key={f.name}>
              <td><span className="mono">{f.use}</span>{f.about && <div className="small muted">{f.about}</div>}{f.problem && <div className="xs" style={{ color: "var(--warn)" }}>{f.problem}.</div>}
                {!isOwner && <details className="more"><summary>Code</summary><pre className="xs">{f.code}</pre></details>}</td>
              <td>{f.gives ?? <Badge tone="warn">needs attention</Badge>}</td>
              <td className="small">{f.used_by.join(", ") || "nothing yet"}</td>
              <td className="small nowrap">{f.version}, {stamp(f.at)}<div className="xs muted">{f.by}</div></td>
              <td>{isOwner && <span className="row">
                <button className="btn sm ghost icon" aria-label={`Edit function ${f.name}`} onClick={() => setEditing(f)}><Pencil size={12} /></button>
                <button className="btn sm ghost icon" aria-label={`Delete function ${f.name}`} disabled={busy} onClick={() => run(() => del(`/workspaces/${ws}/functions/${f.name}?version=${f.version}`), "Function deleted").then((r) => { if (r) changed(); })}><Trash2 size={12} /></button>
              </span>}</td>
            </tr>))}</tbody>
        </table></div>)}</Async></div>
      {editing && <Edit ws={ws} old={editing === "new" ? null : editing} onClose={() => setEditing(null)} onSaved={changed} />}
    </div>
  );
}
