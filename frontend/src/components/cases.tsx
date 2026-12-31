/** Cases that a function on records, or one that asks elsewhere, has to get right. Rendered for owners only; the API enforces it too. */
import { useRef, useState } from "react";
import { Check, Pencil, Plus, Trash2, X } from "lucide-react";
import { del, post, put } from "../api";
import { num, show } from "../format";
import { GivenInputs, ListInput, ModelLooked, isList, listed, missingInput, said, type CodeFunction, type FunctionInput, type Given, type Looked, type Seen } from "./code";
import { Async, Empty, Field, Modal, useAction, useApi } from "./ui";

type How = "same" | "near" | "has";
interface Case { id: string; inputs: Record<string, Given>; how: How; gives: Given; within: number | null; titles: Record<string, string | null>; tries: Record<string, { right: boolean; at: string }> }
interface Listed { items: Case[]; versions: { version: number; right: number; tried: number }[] }
interface Out { version: number; right: boolean; problem: string | null; value: Given; records: Seen[] | null; count: number; model_looked: Looked[] }

const isRecord = (i: FunctionInput) => i.kind.endsWith(" record");
const text = (v: Given) => (Array.isArray(v) ? listed(v) || "an empty list" : v === null || v === "" ? "nothing" : show(v));
const gave = (o: Out) => (o.problem ?? (o.records ? (o.count === 0 ? "no records" : `${o.records.map((r) => r.title).join("; ")}${o.count > o.records.length ? "; …" : ""}`) : text(o.value)));
const must = (c: Case) => (c.how === "near" ? `${text(c.gives)}, give or take ${show(c.within ?? 0)}` : c.how === "has" ? `something with ${text(c.gives)}` : text(c.gives));

export function CasesDialog({ ws, f, onClose }: { ws: string; f: CodeFunction; onClose: () => void }) {
  const at = `/workspaces/${ws}/functions/${f.name}/cases`;
  const state = useApi<Listed>(at, [at]);
  const [version, setVersion] = useState(f.version);
  const [editing, setEditing] = useState<Case | "new" | null>(null);
  const [outs, setOuts] = useState<Record<string, Out>>({}); // what each gave just now, by version and case
  const [left, setLeft] = useState(0);
  const stop = useRef(false);
  const { run, busy } = useAction();
  const key = (c: Case) => `${version} ${c.id}`;
  /** One after the other, as each can wait for another system or a model. */
  const attempt = async (cases: Case[]) => {
    stop.current = false;
    for (const [n, c] of cases.entries()) {
      setLeft(cases.length - n);
      const o = await run(() => post<Out>(`${at}/${c.id}/try?version=${version}`));
      if (!o || stop.current) break;
      setOuts((before) => ({ ...before, [key(c)]: o }));
    }
    setLeft(0);
    if (!stop.current) state.reload();
  };
  const close = () => { stop.current = true; onClose(); };
  if (editing) return <EditCase at={at} ws={ws} f={f} old={editing === "new" ? null : editing} onClose={() => setEditing(null)} onSaved={() => { setEditing(null); setOuts({}); state.reload(); }} />;
  return (
    <Modal wide title={`Cases of ${f.name}`} onClose={close} footer={<>
      <button className="btn" onClick={close}>Close</button>
      <button className="btn" onClick={() => setEditing("new")}><Plus size={13} /> Add a case</button>
      <button className="btn primary" disabled={left > 0 || !state.data?.items.length} onClick={() => attempt(state.data?.items ?? [])}>{left > 0 ? `${left} to go…` : "Try all"}</button>
    </>}>
      <p className="small muted" style={{ margin: 0 }}>What the function has to give for some inputs. Try them after a change, or with an earlier version, to see which one gets more right. They use the records of now, and change nothing. An answer of a model or another system is kept and used again for the same question, so trying twice does not show whether a model would say something else.</p>
      <Async state={state}>{(d) => d.items.length === 0 ? <Empty title="No cases yet" /> : <>
        <Field label="Try them with"><select className="input" value={version} disabled={left > 0} onChange={(e) => setVersion(Number(e.target.value))}>
          {d.versions.map((v, i) => <option key={v.version} value={v.version}>Version {v.version}{i === 0 ? ", the newest" : ""}{v.tried > 0 ? `: ${num(v.right)} of ${num(v.tried)} right` : ": not tried"}</option>)}</select></Field>
        <div className="table-wrap" aria-live="polite"><table className="data" data-testid="cases">
          <thead><tr><th>For</th><th>Has to give</th><th>Version {version}</th><th aria-label="Change" /></tr></thead>
          <tbody>{d.items.map((c, n) => {
            const o = outs[key(c)], right = o?.right ?? c.tries[version]?.right;
            return (
              <tr key={c.id}>
                <td className="small" style={{ minWidth: 120 }}>{f.inputs.filter((i) => i.name in c.inputs && c.inputs[i.name] !== null).map((i) => { const v = c.inputs[i.name]; return <div key={i.name} style={{ overflowWrap: "anywhere" }}><span className="muted">{i.name}:</span> {isRecord(i) ? c.titles[String(v)] ?? "a record that is gone" : text(v)}</div>; })}</td>
                <td className="small" style={{ overflowWrap: "anywhere" }}>{must(c)}</td>
                <td className="small">{right === undefined ? <span className="muted">Not tried</span> : <span className="row" style={{ alignItems: "flex-start", color: right ? "var(--ok)" : "var(--bad)" }}>{right ? <Check size={13} aria-label="Right" /> : <X size={13} aria-label="Not right" />}<span style={{ overflowWrap: "anywhere" }}>{o ? gave(o) : right ? "Right" : "Not right"}</span></span>}
                  {o && <ModelLooked of={o.model_looked} />}</td>
                <td><span className="row">
                  <button className="btn sm" aria-label={`Try case ${n + 1}`} disabled={left > 0} onClick={() => attempt([c])}>Try</button>
                  <button className="btn sm ghost icon" aria-label={`Change case ${n + 1}`} disabled={left > 0} onClick={() => setEditing(c)}><Pencil size={12} /></button>
                  <button className="btn sm ghost icon" aria-label={`Delete case ${n + 1}`} disabled={busy || left > 0} onClick={() => run(() => del(`${at}/${c.id}`), "Case deleted").then((r) => { if (r) state.reload(); })}><Trash2 size={12} /></button>
                </span></td>
              </tr>);
          })}</tbody>
        </table></div>
      </>}</Async>
    </Modal>
  );
}

function EditCase({ at, ws, f, old, onClose, onSaved }: { at: string; ws: string; f: CodeFunction; old: Case | null; onClose: () => void; onSaved: () => void }) {
  const [given, setGiven] = useState<Record<string, Given>>(old?.inputs ?? {});
  const [picked, setPicked] = useState<Record<string, { id: string; title: string } | null>>(() => Object.fromEntries(f.inputs.filter((i) => isRecord(i) && old?.titles[String(old.inputs[i.name])]).map((i) => [i.name, { id: String(old?.inputs[i.name]), title: String(old?.titles[String(old.inputs[i.name])]) }])));
  const [how, setHow] = useState<How>(old?.how ?? "same");
  const [gives, setGives] = useState<Given>(old?.gives ?? null);
  const [within, setWithin] = useState(old?.within != null ? String(old.within) : "");
  const [now, setNow] = useState<string | null>(null);
  const { run, busy } = useAction();
  const turn = useRef(0); // an answer counts only while the inputs are the same
  const chosen = (i: FunctionInput) => picked[i.name] ?? null;
  const missing = missingInput(f.inputs, given, chosen);
  const kind = f.gives ?? "", many = kind.startsWith("list of "), records = kind.endsWith(" record");
  const list = many || records;
  const hows: [How, string][] = [["same", records ? "exactly these records, in any order" : "exactly this"], ...(kind === "number" ? [["near", "a number near this"] as [How, string]] : []), ...(many || kind === "text" ? [["has", many ? "at least these" : "a text with these words"] as [How, string]] : [])];
  const inputs = () => Object.fromEntries(f.inputs.map((i) => [i.name, isRecord(i) ? chosen(i)?.id ?? null : given[i.name] ?? (isList(i) ? [] : null)]));
  const changed = () => { turn.current += 1; setNow(null); };
  const correct = (v: Given) => { turn.current += 1; setGives(v); }; // an answer that is still to come does not replace it
  const look = () => { const mine = ++turn.current; run(() => post<{ value: Given; records: Seen[] | null }>(`/workspaces/${ws}/functions/${f.name}/ask`, { inputs: inputs() })).then((r) => {
    if (!r || mine !== turn.current) return;
    const v = r.records ? r.records.map((x) => x.title) : r.value;
    setNow(text(v)); setGives(v);
  }); };
  const body = () => ({ inputs: inputs(), how, gives: list ? gives ?? [] : gives, within: how === "near" ? Number(within || 0) : null });
  const save = () => run(() => (old ? put(`${at}/${old.id}`, body()) : post(at, body())), "Case saved").then((r) => { if (r) onSaved(); });
  return (
    <Modal title={old ? "Change the case" : `A case for ${f.name}`} onClose={onClose} footer={<>
      <button className="btn" onClick={onClose}>Back</button>
      <button className="btn" disabled={busy || missing} onClick={look}>See what it gives now</button>
      <button className="btn primary" disabled={busy || missing} onClick={save}>Save</button>
    </>}>
      <GivenInputs ws={ws} inputs={f.inputs} given={given} setGiven={(v) => { setGiven(v); changed(); }} chosen={chosen} pick={(name, x) => { setPicked({ ...picked, [name]: x }); changed(); }} />
      <Field label="It has to give"><select className="input" value={how} onChange={(e) => setHow(e.target.value as How)}>{hows.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></Field>
      {list ? <Field label={records ? "The names of the records, with ; between them" : "The values, with ; between them"}><ListInput key={now ?? ""} label="What it has to give" value={(Array.isArray(gives) ? gives : gives === null ? [] : [gives]) as (string | number | boolean | null)[]} onChange={correct} /></Field>
        : <Field label="The value">{kind === "yes or no" ? <select className="input" value={said(gives as string | null)} onChange={(e) => correct(e.target.value || null)}><option value="">blank</option><option value="yes">Yes</option><option value="no">No</option></select>
          : <input className="input" type={kind === "date" ? "date" : "text"} inputMode={kind === "number" ? "decimal" : undefined} value={said(gives as string | null)} placeholder="blank" onChange={(e) => correct(e.target.value || null)} />}</Field>}
      {how === "near" && <Field label="How far it may be off"><input className="input" type="number" min={0} step="any" value={within} onChange={(e) => setWithin(e.target.value)} /></Field>}
      <div aria-live="polite">{now !== null && <p className="small">It gives <b>{now}</b> now, which is filled in above. Correct it if that is wrong.</p>}</div>
    </Modal>
  );
}
