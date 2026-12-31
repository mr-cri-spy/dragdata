/** How duplicates of one type are found: which properties count, how sure to be, and what earlier decisions teach. */
import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { post, put } from "../api";
import { num, when } from "../format";
import { Async, Badge, ErrorBox, Field, Modal, StatusPill, useAction, useApi } from "./ui";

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

interface Run { id: string; at_least: number; alike: boolean; status: "merging" | "merged" | "undoing" | "undone" | "stopped"; by: string; created_at: string; found: number; merged: number; left: number; undone: number; stuck: number }
interface Many { open: number; would: number; some: { id: string; title: string; score: number; reasons: string[] }[]; people: { same: number; different: number }; runs: Run[] }
const CERTAIN = [0.999, 0.99, 0.95, 0.9];
const percent = (x: number) => `${Math.round(x * 1000) / 10}%`;
const how = (r: Run) => ({
  merging: `${num(r.merged)} of ${people(r.found, "pair")} so far`,
  merged: `${people(r.merged, "pair")} merged${r.left ? `, ${num(r.left)} left for a person` : ""}`,
  undoing: `${num(r.undone)} of ${people(r.merged, "pair")} taken back so far`,
  undone: `${people(r.undone, "merge")} taken back${r.stuck ? `, ${num(r.stuck)} could not be` : ""}`,
  stopped: `Stopped after ${people(r.merged, "pair")}, as something went wrong`,
})[r.status];

/** Merge all suggestions that are nearly certain. An owner sees how many there are and some of them first. */
function MergeMany({ at }: { at: string }) {
  const [least, setLeast] = useState(0.99), [alike, setAlike] = useState(true), [sure, setSure] = useState(false);
  const state = useApi<Many>(`${at}?at_least=${least}&alike=${alike}`, []);
  const { run, busy } = useAction();
  const d = state.data, going = d?.runs.some((r) => r.status === "merging" || r.status === "undoing"), reload = state.reload;
  useEffect(() => {
    if (!going) return;
    const t = setInterval(reload, 3000);
    return () => clearInterval(t);
  }, [going, reload]);
  useEffect(() => setSure(false), [least, alike]);
  if (!d) return <Async state={state}>{() => null}</Async>;
  if (!d.open && !d.runs.length) return null;
  const said = d.people.same + d.people.different;
  return (
    <div className="stack" data-testid="merge-many" style={{ borderTop: "1px solid var(--line)", paddingTop: 14, marginTop: 14 }}>
      <h3>Merge many at once</h3>
      {state.error && <ErrorBox error={state.error} onRetry={reload} />}
      {d.open > 0 && !going && <>
        <div className="row wrap">
          <Field label="Pairs that are at least"><select className="input" value={least} onChange={(e) => setLeast(Number(e.target.value))}>{CERTAIN.map((x) => <option key={x} value={x}>{percent(x)} certain</option>)}</select></Field>
          <label className="row small"><input type="checkbox" checked={alike} onChange={(e) => setAlike(e.target.checked)} /> Leave out pairs where a value differs</label>
        </div>
        <p className="small" data-testid="would">{num(d.would)} of {people(d.open, "open suggestion")}. {said > 0 ? `People merged ${num(d.people.same)} of the ${num(said)} like these that they decided about.` : d.would > 0 ? "Nobody has decided about one like these yet, so look at some first." : ""}</p>
        {d.some.length > 0 && <div className="table-wrap" style={{ maxHeight: 220 }}><table className="data"><thead><tr><th>Some of them, picked at random</th><th className="num">Certain</th></tr></thead><tbody>
          {d.some.map((x) => <tr key={x.id}><td className="small">{x.title.replace("Possible duplicate: ", "")}<div className="xs muted">{x.reasons.join(", ")}</div></td><td className="num small">{percent(x.score)}</td></tr>)}
        </tbody></table></div>}
        {d.would > 0 && <div className="row between wrap">
          <label className="row small"><input type="checkbox" checked={sure} onChange={(e) => setSure(e.target.checked)} /> I looked at some of them, and they are the same things</label>
          <button className="btn primary" disabled={busy || !sure || state.loading || !!state.error} onClick={() => run(() => post(at, { at_least: least, alike }), "They are merged in the background").then((r) => { if (r) { setSure(false); reload(); } })}>Merge {people(d.would, "pair")}</button>
        </div>}
        {d.would > 0 && <p className="xs muted">The record with more sources stays and keeps its own values. What the other one says is kept as history.</p>}
      </>}
      {d.runs.map((r) => (
        <div key={r.id} className="row between wrap small" data-testid="merge-run">
          <span className="row wrap"><StatusPill state={r.status} /> {how(r)} <span className="xs faint">{percent(r.at_least)} certain, {r.by}, {when(r.created_at)}</span></span>
          {(r.status === "merged" || r.status === "merging" || r.status === "stopped") && <button className="btn sm" disabled={busy} onClick={() => run(() => post(`${at}/${r.id}/undo`), "They are taken back in the background").then(reload)}>Undo all</button>}
        </div>
      ))}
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
      <MergeMany at={at.replace(/matching$/, "duplicates")} />
    </Modal>
  );
}
