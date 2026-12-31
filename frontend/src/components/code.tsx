/** Functions that an owner writes in code, with the examples that each version has to get right. */
import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { Check, ListChecks, MessageCircleQuestion, Pencil, Plus, Trash2, X } from "lucide-react";
import { del, post, put } from "../api";
import { num, show, stamp } from "../format";
import { PickObject } from "./actions";
import type { Kind } from "./savedsql";
import { CasesDialog } from "./cases";
import { EditSteps, type StepsOf } from "./steps";
import { Async, Badge, Empty, Field, Modal, TypeChip, useAction, useApi } from "./ui";

type Value = string | number | boolean | null;
export interface FunctionInput { name: string; kind: string; blank: boolean; object_type_id?: string | null }
export type Given = Value | Value[];
export interface Example { given: Given[]; gives: Given; today?: string | null }
export interface CodeFunction {
  on_records?: boolean; asks?: string[]; asks_model?: boolean;
  name: string; version: number; code: string; steps: StepsOf | null; examples: Example[]; by: string | null; at: string; used_by: string[]; use: string; about: string;
  inputs: FunctionInput[]; gives: string | null; problem: string | null; earlier: { version: number; code: string; steps: StepsOf | null; by: string | null; at: string }[];
}
interface Tried { on_records: boolean; use: string; inputs: FunctionInput[]; gives: string; examples: { gives: Given; problem: string | null; right: boolean }[] }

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
export const said = (v: Value | undefined) => (v === null || v === undefined ? "" : v === true ? "yes" : v === false ? "no" : String(v));
export const isList = (i: FunctionInput) => i.kind.startsWith("list of ");
const fits = (e: Example, inputs: FunctionInput[], gives = ""): Example => ({ ...e, gives: !gives ? e.gives : gives.startsWith("list of ") ? (Array.isArray(e.gives) || e.gives === null ? e.gives : [e.gives]) : Array.isArray(e.gives) ? e.gives[0] ?? null : e.gives, given: inputs.map((input, i) => {
  const v = e.given[i] ?? null;
  return isList(input) ? (Array.isArray(v) ? v : v === null ? [] : [v]) : Array.isArray(v) ? v[0] ?? null : v;
}) });
// The values of a list with ; between them. One that is blank has nothing before its ; and so the last one needs its own.
export const listed = (v: Value[]) => v.map(said).join("; ") + (v.length > 0 && !said(v[v.length - 1]) ? ";" : "");
const unlisted = (text: string): Value[] => {
  const parts = text.split(";").map((p) => p.trim());
  return (parts[parts.length - 1] ? parts : parts.slice(0, -1)).map((p) => p || null);
};

/** Keeps what is typed as it is typed, so that a ; at the end does not vanish. */
export function ListInput({ label, value, onChange }: { label: string; value: Value[]; onChange: (v: Value[]) => void }) {
  const [text, setText] = useState(listed(value));
  const shown = JSON.stringify(unlisted(text)) === JSON.stringify(value.map((v) => said(v) || null)) ? text : listed(value);
  return <input className="input" aria-label={label} value={shown} placeholder="1; 2; 3" onChange={(e) => { setText(e.target.value); onChange(unlisted(e.target.value)); }} />;
}

export interface Seen { id: string; title: string; type: string }
export interface Answer { gives: string; today: string | null; value: Given; records: Seen[] | null; looked_at: { count: number; records: Seen[] }; model_looked?: Looked[] }
/** What a model did by itself for one question: its searches, and the functions it called, which say what they ``gave``. ``what`` is null for a search that could not be made. */
export interface Looked { question: string; searches: { what: string | null; found: number; titles: string[]; problem: string | null; gave?: string | null; noted?: boolean | null }[] }

export const ModelLooked = ({ of }: { of?: Looked[] }) => <>{(of ?? []).map((q, i) => <details key={i} className="more"><summary>{q.searches.length ? `The model took ${q.searches.length === 1 ? "one step" : `${q.searches.length} steps`}` : "The model answered at once"}: {q.question}</summary>
  <ol className="small">{q.searches.map((s, n) => <li key={n}>{s.problem ? <>{s.what ?? "A search"} did not work: {s.problem}</> : s.noted != null ? <>{s.what} {s.noted ? <>was <b>asked for</b></> : "would change nothing"}</> : s.gave != null ? <>{s.what} gave <b>{s.gave}</b></> : <>{s.what}: {s.found === 0 ? "nothing found" : <><b>{num(s.found)}</b> found{s.titles.length > 0 && <span className="muted"> ({s.titles.join(", ")}{s.found > s.titles.length ? ", …" : ""})</span>}</>}</>}</li>)}</ol></details>)}</>;

/** What a function gives, in words: "list of Invoice record" is a list of Invoice records. */
const givesText = (gives: string) => (gives.startsWith("list of ") ? `${gives.slice(0, 8)}${gives.endsWith(" record") ? `${gives.slice(8)}s` : gives.slice(8)}` : gives);
/** Those that anyone can ask. One that says what to change belongs to an action. */
export const canAsk = (f: CodeFunction) => !f.problem && !!f.gives && f.gives !== "changes";

const KIND: Record<string, Kind> = { text: "text", number: "number", date: "date", "yes or no": "yesno" };
/** One value that is filled in by hand: not a record, and not a list. */
export const isPlain = (i: FunctionInput) => i.kind in KIND;
export const plainInputs = (f?: CodeFunction) => (f?.inputs ?? []).filter(isPlain).map((i) => ({ name: i.name, type: KIND[i.kind], default: null, blank: i.blank }));

const Records = ({ ws, items }: { ws: string; items: Seen[] }) => <table className="data"><tbody>{items.map((r) => (
  <tr key={r.id}><td><Link to={`/w/${ws}/objects/${r.id}`} target="_blank">{r.title}</Link></td><td><TypeChip name={r.type} /></td></tr>))}</tbody></table>;

/** An answer, what it was worked out from, and the day it is about. ``total``: how many records there are, when only the first are here. */
export function Answered({ ws, answer, total = answer.records?.length ?? 0 }: { ws: string; answer: Answer; total?: number }) {
  const plain = answer.records === null ? (Array.isArray(answer.value) ? listed(answer.value) || "An empty list" : answer.value === null ? "" : show(answer.value)) : "";
  return (
    <>
      {answer.records ? (answer.records.length === 0 ? <p><b>No records.</b></p> : <><p><b>{num(total)} {total === 1 ? "record" : "records"}</b></p><div style={{ maxHeight: 260, overflow: "auto" }}><Records ws={ws} items={answer.records} /></div>
        {total > answer.records.length && <p className="xs muted">The first {answer.records.length} are shown.</p>}</>)
        : <p style={{ fontSize: 20, fontWeight: 600, margin: 0 }}>{plain || "Nothing: a value that it needs is blank"}</p>}
      {answer.today && <p className="xs muted">As of {show(answer.today)}. It can be different on another day.</p>}
      <ModelLooked of={answer.model_looked} />
      {answer.looked_at.count > 0 && <details className="more"><summary>Looked at {num(answer.looked_at.count)} {answer.looked_at.count === 1 ? "record" : "records"}</summary>
        <div style={{ maxHeight: 260, overflow: "auto" }}><Records ws={ws} items={answer.looked_at.records} /></div>
        {answer.looked_at.count > answer.looked_at.records.length && <p className="xs muted">The first {answer.looked_at.records.length} are shown.</p>}</details>}
    </>
  );
}

const isRecord = (i: FunctionInput) => i.kind.endsWith(" record");
type Named = { id: string; title: string } | null;
export const missingInput = (inputs: FunctionInput[], given: Record<string, Given>, chosen: (i: FunctionInput) => Named) =>
  inputs.some((i) => !i.blank && !isList(i) && (isRecord(i) ? !chosen(i) : !said((given[i.name] ?? null) as Value)));

/** A field for each input of a function. */
export function GivenInputs({ ws, inputs, given, setGiven, chosen, pick }: { ws: string; inputs: FunctionInput[]; given: Record<string, Given>; setGiven: (v: Record<string, Given>) => void; chosen: (i: FunctionInput) => Named; pick: (name: string, x: Named) => void }) {
  const set = (key: string, v: Given) => setGiven({ ...given, [key]: v });
  return (
    <>
      {inputs.map((i) => { const label = `${i.name}${i.blank && !isList(i) ? " (optional)" : ""}`, one = chosen(i); return isRecord(i) ? (
        <div key={i.name} className="field"><span>{label}</span>
          {one ? <div className="row"><b>{one.title}</b><button type="button" className="btn sm" onClick={() => pick(i.name, null)}>Choose another</button></div>
            : <PickObject ws={ws} typeId={i.object_type_id ?? undefined} exclude="" label={`Find ${i.name}`} onPick={(n) => pick(i.name, { id: n.id, title: n.title })} />}
        </div>
      ) : <Field key={i.name} label={isList(i) ? `${label}, with ; between the values` : label}>
        {isList(i) ? <ListInput label={label} value={(given[i.name] ?? []) as Value[]} onChange={(v) => set(i.name, v)} />
          : i.kind === "yes or no" ? <select className="input" value={said((given[i.name] ?? null) as Value)} onChange={(e) => set(i.name, e.target.value || null)}><option value="" /><option value="yes">Yes</option><option value="no">No</option></select>
            : <input className="input" type={i.kind === "date" ? "date" : "text"} inputMode={i.kind === "number" ? "decimal" : undefined} value={said((given[i.name] ?? null) as Value)} onChange={(e) => set(i.name, e.target.value || null)} />}
      </Field>; })}
    </>
  );
}

/** Ask a function a question. ``about`` is the record that the page shows, which fills in the first input that takes one. */
export function AskFunction({ ws, functions, about, onClose }: { ws: string; functions: CodeFunction[]; about?: { id: string; title: string; type_id: string }; onClose: () => void }) {
  const [name, setName] = useState(functions[0].name);
  const f = functions.find((x) => x.name === name) ?? functions[0];
  const first = f.inputs.find((i) => about && i.object_type_id === about.type_id)?.name;
  const [given, setGiven] = useState<Record<string, Given>>({});
  const [picked, setPicked] = useState<Record<string, { id: string; title: string } | null>>({});
  const [answer, setAnswer] = useState<Answer | null>(null);
  const { run, busy } = useAction();
  const chosen = (i: FunctionInput) => (i.name in picked ? picked[i.name] : i.name === first ? about ?? null : null);
  const missing = missingInput(f.inputs, given, chosen);
  // An answer that comes after the question was changed is not an answer to it.
  const question = JSON.stringify([f.name, given, picked]), now = useRef(question);
  now.current = question;
  const ask = () => run(() => post<Answer>(`/workspaces/${ws}/functions/${f.name}/ask`, {
    inputs: Object.fromEntries(f.inputs.map((i) => [i.name, isRecord(i) ? chosen(i)?.id ?? null : given[i.name] ?? (isList(i) ? [] : null)])) })).then((r) => { if (r && now.current === question) setAnswer(r); });
  return (
    <Modal title={functions.length > 1 ? "Ask a function" : `Ask ${f.name}`} onClose={onClose} footer={<>
      <button className="btn" onClick={onClose}>Close</button>
      <button className="btn primary" disabled={busy || missing} onClick={ask}>Ask</button>
    </>}>
      {functions.length > 1 && <Field label="Function"><select className="input" value={f.name} onChange={(e) => { setName(e.target.value); setGiven({}); setPicked({}); setAnswer(null); }}>
        {functions.map((x) => <option key={x.name} value={x.name}>{x.use}</option>)}</select></Field>}
      {f.about && <p className="small muted" style={{ margin: 0 }}>{f.about}</p>}
      <GivenInputs key={f.name} ws={ws} inputs={f.inputs} given={given} setGiven={(v) => { setGiven(v); setAnswer(null); }} chosen={chosen} pick={(input, x) => { setPicked({ ...picked, [input]: x }); setAnswer(null); }} />
      <div aria-live="polite" data-testid="answer">{answer && <div className="stack tight">
        <Answered ws={ws} answer={answer} />
      </div>}</div>
    </Modal>
  );
}

function Edit({ ws, old, start, onClose, onSaved }: { ws: string; old: CodeFunction | null; start?: string; onClose: () => void; onSaved: () => void }) {
  const [code, setCode] = useState(start ?? old?.code ?? START);
  const [examples, setExamples] = useState<Example[]>(old?.examples ?? (start ? [] : [{ given: ["1000", "45"], gives: "10" }]));
  const [inputs, setInputs] = useState<FunctionInput[]>(old?.inputs ?? []);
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
        : fresh?.d ? <p>{fresh.d.use} {fresh.d.gives === "changes" ? "says what has to change. An action calls it, and shows everything it would change before it is run." : onRecords ? `gives a ${givesText(fresh.d.gives)}. It reads records, so people and agents ask it${/ record$|^list/.test(fresh.d.gives) ? "" : ", and an action can look up its value"}. A formula cannot call it.` : `gives a ${givesText(fresh.d.gives)}.`} {onRecords ? "" : examples.length === 0 ? "Add an example to save it." : right ? "Every example comes out as it says." : "Not every example comes out as it says."}</p> : <p className="muted">Trying…</p>}</div>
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
          <p>It cannot read files or web pages, and it stops after 20,000 steps. In a formula it cannot read objects either. Hand it the values it needs from a formula, such as <span className="mono">late_fee(amount, days_between(due, today()))</span>.</p>
          <p>An input can also be a list, such as <span className="mono">amounts: list[number]</span>. A formula fills it with a value of each linked record: <span className="mono">still_open(list(Invoice, amount))</span>. Two lists of the same records are in the same order, so <span className="mono">zip(dates, amounts)</span> puts what belongs together side by side.</p>
          <p>It can also give a list: <span className="mono">-&gt; list[number | None]</span>. An action can then write one value on each linked record, such as a payment spread over the oldest invoices. A blank leaves that record as it is.</p>
          <p>With <span className="mono">-&gt; changes</span> it decides everything that an action changes. An input can then be a record, as in <span className="mono">customer: Customer</span> or <span className="mono">order: "Sales order"</span>. Read a property as <span className="mono">customer.city</span> or <span className="mono">customer["Credit limit"]</span>, follow a link with <span className="mono">customer.linked(Invoice)</span>, and search with <span className="mono">find(Invoice, state="open")</span>.</p>
          <p className="mono xs">change(invoice, paid=100) create(Booking, amount=100) link(booking, invoice) unlink(booking, invoice) delete(booking)</p>
          <p>One that gives a value can read, follow and search records too, and it can give records: <span className="mono">-&gt; list[Invoice]</span>. Members ask it on this page or on a record, and an action can look up a single value with it.</p>
          <p>It can ask another system that an owner added under Integrations, such as <span className="mono">ask_system("rates", currency="USD")</span>, and work on with the answer, as in <span className="mono">found["rate"]</span>. The answer is blank when that system knows nothing. A formula, metric or rule cannot use such a function.</p>
          <p>If an owner allows it under Administration, it can ask a model: <span className="mono">ask_model("What does the customer want?", gives=["refund", "repair", "other"], message=note.text)</span>. The answer is one of these words, or <span className="mono">"number"</span>, <span className="mono">"text"</span>, <span className="mono">"date"</span>, <span className="mono">"yesno"</span> or a table of them, and blank when the values do not tell. A model can be wrong, so let a person approve what matters. With <span className="mono">{'reads={"Invoice": ["number", "amount"]}'}</span> it can look up records of these types by itself, and sees only these properties.</p>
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
  const [editing, setEditing] = useState<CodeFunction | "new" | "steps" | null>(null);
  const [code, setCode] = useState<string | null>(null);  // steps that go on as code
  const [asking, setAsking] = useState<CodeFunction | null>(null);
  const [cases, setCases] = useState<CodeFunction | null>(null);
  const { run, busy } = useAction();
  const changed = () => { state.reload(); onChanged(); };
  return (
    <div className="stack">
      <div className="row between wrap">
        <p className="small muted" style={{ margin: 0, maxWidth: 640 }}>A function works out what a formula cannot say, such as a fee with several rates. It is put together from steps, or written in code. A formula then calls it by its name, on an object type, in a metric or inside an action. One can also read records and answer a question about them. Owners write them.</p>
        {isOwner && <span className="row"><button className="btn primary" onClick={() => setEditing("steps")}><Plus size={14} /> New function without code</button>
          <button className="btn" onClick={() => setEditing("new")}>Write one in code</button></span>}
      </div>
      <div className="panel"><Async state={state}>{(d) => d.items.length === 0 ? <Empty title="No functions yet" /> : (
        <div className="table-wrap"><table className="data" data-testid="code-functions">
          <thead><tr><th>Function</th><th>Gives</th><th>Used by</th><th>Version</th><th aria-label="Change" /></tr></thead>
          <tbody>{d.items.map((f) => (
            <tr key={f.name}>
              <td><span className="mono">{f.use}</span>{f.about && <div className="small muted">{f.about}</div>}{f.problem && <div className="xs" style={{ color: "var(--warn)" }}>{f.problem}.</div>}
                {!isOwner && <details className="more"><summary>Code</summary><pre className="xs">{f.code}</pre></details>}</td>
              <td>{f.gives ? givesText(f.gives) : <Badge tone="warn">needs attention</Badge>}</td>
              <td className="small">{f.used_by.join(", ") || "nothing yet"}</td>
              <td className="small nowrap">{f.version}, {stamp(f.at)}<div className="xs muted">{f.by}</div></td>
              <td><span className="row">
                {canAsk(f) && <button className="btn sm" aria-label={`Ask function ${f.name}`} onClick={() => setAsking(f)}><MessageCircleQuestion size={12} /> Ask</button>}
                {isOwner && canAsk(f) && f.on_records && <button className="btn sm" aria-label={`Cases of ${f.name}`} onClick={() => setCases(f)}><ListChecks size={12} /> Cases</button>}
                {isOwner && <>
                <button className="btn sm ghost icon" aria-label={`Edit function ${f.name}`} onClick={() => setEditing(f)}><Pencil size={12} /></button>
                <button className="btn sm ghost icon" aria-label={`Delete function ${f.name}`} disabled={busy} onClick={() => run(() => del(`/workspaces/${ws}/functions/${f.name}?version=${f.version}`), "Function deleted").then((r) => { if (r) changed(); })}><Trash2 size={12} /></button></>}
              </span></td>
            </tr>))}</tbody>
        </table></div>)}</Async></div>
      {asking && <AskFunction ws={ws} functions={[asking]} onClose={() => setAsking(null)} />}
      {cases && <CasesDialog ws={ws} f={cases} onClose={() => setCases(null)} />}
      {editing && (code === null && (editing === "steps" || editing !== "new" && editing.steps)
        ? <EditSteps ws={ws} old={editing === "steps" ? null : editing} onClose={() => setEditing(null)} onSaved={changed} onCode={setCode} />
        : <Edit ws={ws} old={typeof editing === "string" ? null : editing} start={code ?? undefined} onClose={() => { setEditing(null); setCode(null); }} onSaved={changed} />)}
    </div>
  );
}
