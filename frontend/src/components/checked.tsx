import { useEffect, useState } from "react";
import { ListChecks, Pencil, Plus, Trash2 } from "lucide-react";
import { del, post, put } from "../api";
import { when } from "../format";
import { Async, Badge, Empty, Field, Modal, useAction, type Loaded } from "./ui";

interface Check { question: string; says: string[]; finds: string[]; never: string[]; asked_as: "agent" | "owner" }
export interface Kept extends Check { id: string; by: string; at: string; last: { passed: boolean | null; at: string } | null }
export interface KeptList { items: Kept[]; every: string | null; last_at: string | null; asking: boolean }
interface Tried { of: string; at: string; passed: boolean; answer: string; problems: string[] }
export interface Questions { of: number; tried: number; items: { question: string; asked_as: string; before: boolean; after: boolean; answer_before: string; answer: string; problems: string[] }[] }

const EVERY: [string, string][] = [["", "Only when you ask"], ["arrival", "Soon after new data"], ["hour", "Every hour"], ["day", "Every day"], ["week", "Every week"]];

const lines = (t: string) => t.split("\n").map((x) => x.trim()).filter(Boolean);
const asker = (who: string) => (who === "owner" ? "asked as an owner" : "asked as an agent");
// An answer only counts for the question as it was when it was asked. Another owner may have changed it since.
const content = (x: Check) => JSON.stringify([x.question, x.says, x.finds, x.never, x.asked_as]);
const verdict = (ok: boolean) => <Badge tone={ok ? "ok" : "bad"}>{ok ? "Right" : "Wrong"}</Badge>;

/** Questions with a known right answer, asked again whenever an owner wants to know. */
export function CheckedQuestions({ ws, state, onNew }: { ws: string; state: Loaded<KeptList>; onNew: () => void }) {
  const at = `/workspaces/${ws}/checked-questions`;
  const [got, setGot] = useState<Record<string, Tried>>({});
  const [asking, setAsking] = useState<string | null>(null);
  const [edit, setEdit] = useState<Kept | null>(null);
  const [going, setGoing] = useState<string | null>(null);
  const { run, busy } = useAction();
  // One request each, so that a long list never waits in a single one, and each result shows as it comes.
  const askAll = async (items: Kept[]) => {
    setGot({});
    for (const x of items) {
      setAsking(x.id);
      const r = await run(() => post<Tried>(`${at}/${x.id}/ask`));
      if (r === undefined) break;
      setGot((g) => ({ ...g, [x.id]: { ...r, of: content(x) } }));
    }
    setAsking(null);
  };
  const { reload, loading, data } = state;
  const waits = data?.asking ? 5_000 : data?.every ? 60_000 : 0;  // a later round starts without this page knowing
  useEffect(() => {  // a round that runs shows what it found without a reload of the page
    if (!waits || loading) return;
    const t = setTimeout(reload, waits);
    return () => clearTimeout(t);
  }, [waits, loading, reload]);
  return (
    <section className="panel" aria-label="Checked questions" data-testid="checked">
      <div className="panel-head">
        <h2 className="row"><ListChecks size={16} /> Checked questions</h2>
        <div className="row">
          <button className="btn sm" onClick={onNew}><Plus size={13} /> New</button>
          {!!state.data?.items.length && <button className="btn sm primary" disabled={!!asking} onClick={() => void askAll(state.data!.items)}>{asking ? "Asking" : "Ask all again"}</button>}
        </div>
      </div>
      <Async state={state}>{({ items, every, last_at, asking: running }) => {
        // Nor when a round has asked it since.
        const result = (x: Kept) => got[x.id]?.of === content(x) && (x.last?.at ?? "") <= got[x.id].at ? got[x.id] : undefined;
        const verdictOf = (x: Kept) => result(x)?.passed ?? x.last?.passed;  // the one that its row shows
        const done = items.filter((x) => typeof verdictOf(x) === "boolean"), wrong = done.filter((x) => !verdictOf(x));
        return !items.length ? <Empty title="No checked questions yet">Ask something above and keep it with its right answer. DataGram can then ask it again after a change, and tells you what a change to a definition would break before you approve it.</Empty> : <div className="panel-body stack">
          <p className="small" aria-live="polite">{asking ? `${items.filter(result).length} of ${items.length} asked.` : done.length === items.length ? (wrong.length ? `${wrong.length} of ${items.length} are wrong.` : `All ${items.length} are right.`) : "Only owners see these. No AI model is called."}</p>
          <div className="row wrap small">
            <label className="row">Ask them on their own <select className="input" style={{ width: "auto" }} disabled={busy} value={every ?? ""} onChange={(e) => void run(() => put(`/workspaces/${ws}/question-schedule`, { every: e.target.value || null }), "Saved").then((ok) => { if (ok) state.reload(); })}>{EVERY.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></label>
            <span className="muted">{running ? "They are being asked now." : every ? `${last_at ? `Last asked ${when(last_at)}. ` : ""}Owners get a note when one breaks.` : "Choose a time, and owners get a note when one breaks."}</span>
          </div>
          <div className="table-wrap"><table className="data"><tbody>
            {items.map((x) => { const r = result(x); return (
              <tr key={x.id}>
                <td><div style={{ fontWeight: 500 }}>{x.question}</div><div className="xs faint">{asker(x.asked_as)}</div></td>
                <td className="small">
                  {x.says.length > 0 && <div>Says {x.says.join(", ")}</div>}
                  {x.finds.length > 0 && <div>Finds {x.finds.join(", ")}</div>}
                  {x.never.length > 0 && <div>Never has {x.never.join(", ")}</div>}
                </td>
                <td className="small">{r ? <div className="stack tight"><div>{verdict(r.passed)}</div>{!r.passed && <>{r.problems.map((p, i) => <div key={i} style={{ color: "var(--warn)" }}>{p}</div>)}{r.answer && <div className="muted">It answers: {r.answer}</div>}</>}</div> : asking === x.id ? <span className="faint">Asking</span> : x.last ? <div className="stack tight"><div>{x.last.passed === null ? <Badge>Not known</Badge> : verdict(x.last.passed)}</div><div className="xs faint">{x.last.passed === null ? "It could not be asked, or took too long" : "On its own"}, {when(x.last.at)}</div></div> : null}</td>
                <td className="nowrap">{going === x.id
                  ? <span className="row"><button className="btn sm" onClick={() => setGoing(null)}>Keep it</button><button className="btn sm danger" disabled={busy} onClick={() => void run(() => del(`${at}/${x.id}`), "Deleted").then((ok) => { if (ok) { setGoing(null); state.reload(); } })}>Delete</button></span>
                  : <span className="row"><button className="btn sm ghost" aria-label={`Change ${x.question}`} disabled={!!asking} onClick={() => setEdit(x)}><Pencil size={13} /></button><button className="btn sm ghost" aria-label={`Delete ${x.question}`} onClick={() => setGoing(x.id)}><Trash2 size={13} /></button></span>}</td>
              </tr>); })}
          </tbody></table></div>
        </div>;
      }}</Async>
      {edit && <KeepQuestion ws={ws} start={edit} id={edit.id} onClose={() => setEdit(null)} onDone={() => { setEdit(null); state.reload(); }} />}
    </section>
  );
}

/** What a right answer looks like. Starts from the answer that was just given, if there is one. */
export function KeepQuestion({ ws, start, id, onClose, onDone }: { ws: string; start?: Partial<Check>; id?: string; onClose: () => void; onDone: () => void }) {
  const [question, setQuestion] = useState(start?.question ?? "");
  const [says, setSays] = useState((start?.says ?? []).join("\n"));
  const [finds, setFinds] = useState((start?.finds ?? []).join("\n"));
  const [never, setNever] = useState((start?.never ?? []).join("\n"));
  const [as, setAs] = useState<Check["asked_as"]>(start?.asked_as ?? "agent");
  const { run, busy } = useAction();
  const body: Check = { question: question.trim(), says: lines(says), finds: lines(finds), never: lines(never), asked_as: as };
  const at = `/workspaces/${ws}/checked-questions`;
  const save = () => void run(() => (id ? put(`${at}/${id}`, body) : post(at, body)), "Kept").then((ok) => { if (ok) onDone(); });
  return (
    <Modal title={id ? "Change this question" : "Keep a question with its right answer"} onClose={onClose}
      footer={<><button className="btn" data-close onClick={onClose}>Cancel</button><button className="btn primary" disabled={busy || !body.question || !(body.says.length || body.finds.length || body.never.length)} onClick={save}>Keep</button></>}>
      <Field label="Question"><input className="input" maxLength={500} value={question} onChange={(e) => setQuestion(e.target.value)} /></Field>
      <Field label="The answer must say (one per line)"><textarea className="input" rows={2} value={says} onChange={(e) => setSays(e.target.value)} /></Field>
      <Field label="It must find these objects, by their title (one per line)"><textarea className="input" rows={2} value={finds} onChange={(e) => setFinds(e.target.value)} /></Field>
      <Field label="It must never have, such as something that is hidden (one per line)"><textarea className="input" rows={2} value={never} onChange={(e) => setNever(e.target.value)} /></Field>
      <Field label="Asked as"><select className="input" value={as} onChange={(e) => setAs(e.target.value as Check["asked_as"])}><option value="agent">An agent, who sees only what everyone may see</option><option value="owner">An owner, who sees everything</option></select></Field>
      <p className="xs muted">Capital letters, spaces and the commas in a number make no difference. 30 is not found in 130.</p>
    </Modal>
  );
}

/** In the effect of a change: which of them would no longer be right. */
export function QuestionsEffect({ found, after }: { found: Questions; after: string }) {
  const broken = found.items.filter((x) => x.before && !x.after).length;
  return <>
    <p className="small" style={broken ? { color: "var(--warn)" } : undefined}>{!found.tried ? "The checked questions take too long to ask here. Ask them again after the change." : broken ? `${broken} checked ${broken === 1 ? "question" : "questions"} would get a wrong answer.` : "No checked question that is right now would get a wrong answer."}
      {found.tried > 0 && found.tried < found.of && ` Only ${found.tried} of ${found.of} were tried, since they take long here.`}</p>
    {found.items.length > 0 && <div className="table-wrap"><table className="data"><thead><tr><th>Checked question</th><th>Now</th><th>{after}</th></tr></thead>
      <tbody>{found.items.map((x, i) => <tr key={i}><td>{x.question}<div className="xs faint">{asker(x.asked_as)}</div></td><td className="small">{verdict(x.before)} <span className="muted">{x.answer_before}</span></td>
        <td className="small">{verdict(x.after)} {x.answer}{x.problems.map((p, j) => <div key={j} style={{ color: "var(--warn)" }}>{p}</div>)}</td></tr>)}</tbody></table></div>}
  </>;
}
