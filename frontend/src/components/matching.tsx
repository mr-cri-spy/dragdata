/** How duplicates of one type are found: which properties count, how sure to be, and what earlier decisions teach. */
import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { put } from "../api";
import { num, when } from "../format";
import { Async, Badge, ErrorBox, Field, Modal, useAction, useApi } from "./ui";

interface Settings { ask: "unsure" | "likely" | "sure"; ignore: string[]; identify: string[]; learn: boolean }
interface Matching extends Settings {
  properties: string[]; looking: boolean;
  looked: { at: string; compared: number; suggested: number; added: number; closed: number } | null;
  lesson: { same: number; different: number; spared: number; missed: number; helps: boolean; needs: number; each: number; weights: { sign: string; weight: number }[] };
}
type Use = "counts" | "ignore" | "identify";
const ASK = { unsure: "Also when it is unsure", likely: "When it is more likely than not", sure: "Only when it is nearly sure" };
const USE: Record<Use, string> = { counts: "Counts as evidence", ignore: "Does not count", identify: "If it differs, they are different" };
const people = (n: number, one: string, many = `${one}s`) => `${num(n)} ${n === 1 ? one : many}`;

/** "same:phone" as a person would say it. */
export function saySign(sign: string): string {
  const [how, prop] = [sign.split(":")[0], sign.slice(sign.indexOf(":") + 1)];
  if (sign === "any") return "Any suggestion";
  if (how === "name") return prop === "same" ? "The same name" : "Another spelling of the name";
  return `${{ same: "The same", similar: "A similar", different: "Another" }[how] ?? how} ${prop}`;
}

function Taught({ m }: { m: Matching }) {
  const l = m.lesson, all = l.same + l.different;
  const speaking = l.weights.filter((w) => Math.abs(w.weight) >= 0.3).slice(0, 6);
  if (all < l.needs || Math.min(l.same, l.different) < l.each) return (
    <p className="xs muted">So far {people(l.same, "pair")} merged and {num(l.different)} kept apart. It takes {l.needs} decisions, with at least {l.each} of each kind.</p>
  );
  return (
    <div className="stack tight" data-testid="lesson">
      <p className="small">
        From {people(all, "decision")}, each tried with what the others teach: {l.spared === 0 ? "none" : num(l.spared)} of the {num(l.different)} pairs that you kept apart would not have been asked about, and {l.missed === 0 ? "none" : num(l.missed)} of the {num(l.same)} that you merged would have been missed.
        {!l.helps && " That does not help enough, so nothing changes until it does."}
      </p>
      {l.helps && speaking.length > 0 && <div className="row wrap">{speaking.map((w) => <Badge key={w.sign} tone={w.weight > 0 ? "ok" : "warn"}>{saySign(w.sign)}: {w.weight > 0 ? "more" : "less"} likely the same</Badge>)}</div>}
    </div>
  );
}

function Form({ m, at, onSaved }: { m: Matching; at: string; onSaved: () => void }) {
  const { ws = "" } = useParams();
  const [ask, setAsk] = useState(m.ask), [learn, setLearn] = useState(m.learn);
  const [use, setUse] = useState<Record<string, Use>>(() => Object.fromEntries(m.properties.map((p) => [p, m.ignore.includes(p) ? "ignore" : m.identify.includes(p) ? "identify" : "counts"])));
  const { run, busy } = useAction();
  const those = (u: Use) => m.properties.filter((p) => use[p] === u);
  return (
    <div className="stack">
      <Field label="Ask about two records"><select className="input" value={ask} onChange={(e) => setAsk(e.target.value as Settings["ask"])}>{Object.entries(ASK).map(([k, w]) => <option key={k} value={k}>{w}</option>)}</select></Field>
      {m.properties.length > 0 && <div className="table-wrap" style={{ maxHeight: 260 }}><table className="data"><thead><tr><th>Property</th><th>What it says</th></tr></thead><tbody>
        {m.properties.map((p) => <tr key={p}><td className="mono small">{p}</td><td>
          <select className="input" style={{ height: 28 }} aria-label={`What ${p} says`} value={use[p]} onChange={(e) => setUse({ ...use, [p]: e.target.value as Use })}>{Object.entries(USE).map(([k, w]) => <option key={k} value={k}>{w}</option>)}</select>
        </td></tr>)}
      </tbody></table></div>}
      <label className="row small"><input type="checkbox" checked={learn} onChange={(e) => setLearn(e.target.checked)} /> Learn from what people decide in the review queue</label>
      <Taught m={m} />
      <div className="row between wrap">
        <span className="xs muted" data-testid="looked">{m.looking ? "Comparing all records now" : m.looked ? `Compared ${people(m.looked.compared, "record")} ${when(m.looked.at)}: ${people(m.looked.added, "new suggestion")}, ${num(m.looked.closed)} taken away.` : "Records are compared when a file brings or changes them."} <Link to={`/w/${ws}/reviews`}>Review queue</Link></span>
        <button className="btn primary" disabled={busy || m.looking} onClick={() => run(() => put(at, { ask, learn, ignore: those("ignore"), identify: those("identify") }), "Saved. All records are compared again").then((r) => { if (r) onSaved(); })}>Save and compare all</button>
      </div>
      <p className="xs muted">DataGram only suggests. Nothing is merged until a person says so, and a merge can be undone. Pairs that somebody decided about are not asked again.</p>
    </div>
  );
}

export function MatchingForm({ type, onClose }: { type: { id: string; name: string }; onClose: () => void }) {
  const { ws = "" } = useParams();
  const at = `/workspaces/${ws}/ontology/types/${type.id}/matching`;
  const state = useApi<Matching>(at, [ws, type.id]);
  const looking = !!state.data?.looking, reload = state.reload;
  useEffect(() => {
    if (!looking) return;
    const t = setInterval(reload, 3000);
    return () => clearInterval(t);
  }, [looking, reload]);
  return (
    <Modal title={`Finding duplicates of ${type.name}`} onClose={onClose} footer={<button className="btn" onClick={onClose}>Close</button>}>
      {/* A look at how far it is can fail, and what was typed since must not go with it. */}
      {state.data && state.error && <ErrorBox error={state.error} onRetry={state.reload} />}
      {state.data ? <Form m={state.data} at={at} onSaved={state.reload} /> : <Async state={state}>{() => null}</Async>}
    </Modal>
  );
}
