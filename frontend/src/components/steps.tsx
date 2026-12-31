/** Functions that an owner puts together from steps, without code. The form keeps what the server keeps, and sends it whole. */
import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { ArrowDown, ArrowUp, Play, Plus, Trash2 } from "lucide-react";
import { post, put } from "../api";
import { show, stamp } from "../format";
import type { ObjectType, LinkType } from "../pages/Ontology";
import { Planned, type Change } from "./actions";
import { Answered, GivenInputs, ModelLooked, isList, missingInput, type Answer, type CodeFunction, type Example, type FunctionInput, type Given } from "./code";
import { Field, Modal, useAction, useApi } from "./ui";

// --------------------------------------------------------------------------- what the server keeps
type Form = "number" | "text" | "date" | "yesno";
/** ``as`` is only here: what is written by hand, while its field is still empty. */
interface Val { of?: string | null; part?: string | null; fixed?: string | number | boolean | null; is_date?: boolean; today?: boolean; if_blank?: string | number | boolean | null; as?: "text" | "number" | "date" }
interface Test { left: Val; op: string; right?: Val | null }
interface Tests { match: "all" | "any"; tests: Test[] }
interface SetTo { property: string; value: Val }
interface Handed { name: string; value: Val }
interface Readable { type: string; properties: string[] }
type Gives = Form | string[] | Record<string, Form | string[]>;
/** Every kind of step in one, with the fields that its kind has. */
export interface Step {
  do: string; name?: string;
  type?: string | null; equal?: SetTo[]; linked_to?: string | null; link?: string | null; among?: string | null; only?: Tests | null; by?: string | null; largest_first?: boolean; first?: number | null; one?: boolean;
  how?: string; of?: string; to?: string; part?: string | null;
  start?: Val; then?: { op: string; value: Val }[]; decimals?: number | null;
  text?: string; cases?: { when: Tests; value: Val }[]; otherwise?: Val | Step[] | null;
  question?: string; gives?: Gives; hand?: Handed[]; reads?: Readable[]; calls?: string[]; does?: string[]; system?: string; function?: string; values?: Val[]; set?: SetTo[]; steps?: Step[]; when?: Tests;
}
interface StepInput { name: string; kind?: Form | null; type?: string | null; many?: boolean; blank?: boolean }
interface Out { kind?: Form | null; type?: string | null; many?: boolean; value?: Val | null }
export interface StepsOf { name: string; about: string; inputs: StepInput[]; steps: Step[]; gives: Out }

interface Tried { on_records: boolean; use: string; inputs: FunctionInput[]; gives: string; code: string; examples: { gives: Given; problem: string | null; right: boolean }[] }
interface Ran extends Omit<Answer, "gives"> { gives: string; problem: string | null; changes: Change[] | null; seen: { line: number; step: string | null; name: string; times: number; values: string[] }[] }
interface System { name: string; use: string; gaps: string[] }

// --------------------------------------------------------------------------- what a name stands for
/** What a step can read: a value, one record or a list of them, or what a model or another system answered. */
interface Known { name: string; is: "value" | "values" | "record" | "records" | "answer" | "answers"; type?: string | null; parts?: string[] }
interface World { types: ObjectType[]; links: LinkType[]; functions: CodeFunction[]; systems: System[]; seen: Ran["seen"]; changing: boolean }
const Around = createContext<World>({ types: [], links: [], functions: [], systems: [], seen: [], changing: false });
const same = (a?: string | null, b?: string | null) => !!a && a.toLowerCase() === (b ?? "").toLowerCase();
const propertiesOf = (w: World, type?: string | null) => w.types.find((t) => same(t.name, type))?.properties.map((p) => p.name) ?? [];
/** The ends of the links of a type. The other type says which link it is, unless there are two to the same one. */
function linksOf(w: World, type?: string | null): { word: string; type: string }[] {
  const id = w.types.find((t) => same(t.name, type))?.id;
  const ends = w.links.filter((l) => l.status !== "rejected").flatMap((l) => [...(l.source_type_id === id ? [[l.name, l.target_type_id]] : []), ...(l.target_type_id === id && l.source_type_id !== id ? [[l.name, l.source_type_id]] : [])])
    .flatMap(([name, other]) => { const t = w.types.find((x) => x.id === other); return t ? [{ name, type: t.name }] : []; });
  return ends.map((e) => ({ word: ends.filter((x) => x.type === e.type).length > 1 ? e.name : e.type, type: e.type }));
}
const one = (is: Known["is"]): Known["is"] => (is === "records" ? "record" : is === "answers" ? "answer" : "value");

/** What a step adds to the names that the steps after it can use. */
function adds(w: World, s: Step, before: Known[]): Known | null {
  if (!s.name || s.do === "for_each") return null;
  const name = s.name, of = (n?: string | null) => before.find((k) => k.name === n);
  if (s.do === "records") {
    const from = of(s.among), type = s.type ?? (s.linked_to ? linksOf(w, of(s.linked_to)?.type).find((l) => l.word === s.link)?.type : from?.type);
    const is = from && !["records", "record"].includes(from.is) ? from.is : "records";
    return { name, is: s.one ? one(is) : is, type, parts: from?.parts };
  }
  if (s.do === "create") return { name, is: "record", type: s.type };
  if (s.do === "total") return { name, is: s.how === "values" ? "values" : "value" };
  if (s.do === "ask_system") return { name, is: "answer" };
  if (s.do === "ask_model") return s.gives && typeof s.gives === "object" && !Array.isArray(s.gives) ? { name, is: "answer", parts: Object.keys(s.gives) } : { name, is: "value" };
  if (s.do === "call") {
    const gives = w.functions.find((f) => f.name === s.function)?.gives ?? "", many = gives.startsWith("list of "), what = gives.replace(/^list of /, "");
    return what.endsWith(" record") ? { name, is: many ? "records" : "record", type: what.slice(0, -7) } : { name, is: many ? "values" : "value" };
  }
  return { name, is: "value" };
}
/** The names there are before each step of a list, and after the last. */
function scopes(w: World, steps: Step[], before: Known[]): Known[][] {
  const out = [before];
  for (const s of steps) { const k = adds(w, s, out[out.length - 1]); out.push(k ? [...out[out.length - 1].filter((x) => x.name !== k.name), k] : out[out.length - 1]); }
  return out;
}
const nested = (s: Step): Step[] => [...(s.steps ?? []), ...(Array.isArray(s.otherwise) ? s.otherwise : [])];
const names = (steps: Step[]): string[] => steps.flatMap((s) => [...(s.name ? [s.name] : []), ...names(nested(s))]);
const every = (d: StepsOf) => [...d.inputs.map((i) => i.name), ...names(d.steps)];
function unused(taken: string[], word: string): string {
  let n = 1, out = word;
  while (taken.includes(out)) out = `${word}_${++n}`;
  return out;
}

/** The same steps with another name for one thing, wherever it is used. */
function renamed<T>(x: T, old: string, now: string, key = ""): T {
  if (Array.isArray(x)) return x.map((v) => renamed(v, old, now, key)) as T;
  if (x && typeof x === "object") return Object.fromEntries(Object.entries(x).map(([k, v]) => [k, (k === "name" && key !== "hand" || ["of", "to", "among", "linked_to"].includes(k)) && v === old ? now
    : k === "text" && typeof v === "string" ? v.replace(/\{([^{}.]*)(\.[^{}]*)?\}/g, (all, name: string, part?: string) => (name.trim() === old ? `{${now}${part ?? ""}}` : all)) : renamed(v, old, now, k)])) as T;
  return x;
}
/** Without what only the form knows. */
const sent = (x: unknown): unknown => (Array.isArray(x) ? x.map(sent) : x && typeof x === "object" ? Object.fromEntries(Object.entries(x).filter(([k]) => k !== "as").map(([k, v]) => [k, sent(v)])) : x);

const empty = (v?: Val | null) => !v || !(v.of || v.part || v.today || (v.fixed !== undefined && v.fixed !== null && v.fixed !== ""));
const noTest = (t?: Tests | null) => !!t && t.tests.some((x) => empty(x.left) || !x.op.endsWith("blank") && empty(x.right));
const noSet = (s?: SetTo[]) => (s ?? []).some((x) => !x.property || empty(x.value));
/** What still has to be chosen in a step, or nothing. */
function lacks(s: Step): string | null {
  switch (s.do) {
    case "records": return !(s.type || s.linked_to && s.link || s.among) ? "where the records come from" : noSet(s.equal) || noTest(s.only) ? "what they are compared with" : null;
    case "total": return !s.of ? "a list" : null;
    case "calculate": return empty(s.start) || s.then?.some((x) => empty(x.value)) ? "the values" : null;
    case "text": return s.text ? null : "the text";
    case "choose": return s.cases?.some((c) => noTest(c.when) || empty(c.value)) ? "a condition and its value" : null;
    case "ask_model": return !s.question?.trim() ? "the question" : s.hand?.some((h) => !h.name || empty(h.value)) || !s.hand?.length && !s.reads?.length ? "what the model reads" : s.reads?.some((r) => !r.type || !r.properties.length) ? "what the model can look up" : null;
    case "ask_system": return !s.system ? "the system" : s.hand?.some((h) => !h.name || empty(h.value)) ? "what it is asked with" : null;
    case "call": return !s.function ? "the function" : s.values?.some(empty) ? "its values" : null;
    case "create": return !s.type ? "the type" : noSet(s.set) ? "its values" : null;
    case "change": return !s.of ? "the record" : noSet(s.set) ? "what it gets" : null;
    case "link": case "unlink": return s.of && s.to ? null : "the two records";
    case "delete": return s.of ? null : "the record";
    case "for_each": return !s.of ? "a list" : s.steps?.length ? null : "a step for each of them";
    case "when": return noTest(s.when) ? "the condition" : s.steps?.length ? null : "a step for when it holds";
    default: return null;
  }
}
function firstLack(steps: Step[], before = ""): string | null {
  for (let i = 0; i < steps.length; i++) {
    const s = steps[i], why = lacks(s);
    if (why) return `Step ${before}${i + 1}: choose ${why}`;
    const inside = firstLack(s.steps ?? [], `${before}${i + 1}.`) ?? firstLack(Array.isArray(s.otherwise) ? s.otherwise : [], `${before}${i + 1}.else.`);
    if (inside) return inside;
  }
  return null;
}

// --------------------------------------------------------------------------- one value
const typed = (v: Val): Val["as"] => v.as ?? (v.is_date ? "date" : typeof v.fixed === "number" ? "number" : typeof v.fixed === "string" ? "text" : undefined);

/** A value: a name from before or a part of it, one that is written down, or today. ``row``: the type of the records that a list is narrowed down by. */
function Pick({ v, set, known, label, row, whole, zero }: { v: Val; set: (v: Val) => void; known: Known[]; label: string; row?: Known; whole?: boolean; zero?: boolean }) {
  const w = useContext(Around);
  const as = typed(v), of = known.find((k) => k.name === v.of);
  const [number, setNumber] = useState(typeof v.fixed === "number" ? String(v.fixed) : "");
  const parts = (k: Known) => (k.type ? propertiesOf(w, k.type) : k.parts ?? []);
  const key = v.today ? "today" : v.fixed === true ? "yes" : v.fixed === false ? "no" : as ? `as:${as}` : v.of || v.part ? JSON.stringify([v.of ?? null, of?.is === "answer" && !of.parts ? null : v.part ?? null]) : "";
  const choose = (k: string) => set(k === "" ? {} : k === "today" ? { today: true } : k === "yes" || k === "no" ? { fixed: k === "yes" } : k.startsWith("as:") ? { fixed: "", as: k.slice(3) as Val["as"], is_date: k === "as:date" }
    : (([name, part]) => ({ ...(name ? { of: name } : {}), ...(part ? { part } : {}), ...(zero && v.if_blank !== null && v.if_blank !== undefined ? { if_blank: v.if_blank } : {}) }))(JSON.parse(k) as [string | null, string | null]));
  const plain = known.filter((k) => k.is === "value" || whole || k.is === "answer" && !k.parts);
  const options = new Set<string>();
  const option = (name: string | null, part: string | null, text: string) => { const value = JSON.stringify([name, part]); options.add(value); return <option key={value} value={value}>{text}</option>; };
  const body = <>
    {row && parts(row).length > 0 && <optgroup label="Of each one">{parts(row).map((p) => option(null, p, p))}</optgroup>}
    {plain.length > 0 && <optgroup label="From before">{plain.map((k) => option(k.name, null, k.name))}</optgroup>}
    {known.filter((k) => ["record", "answer"].includes(k.is) && parts(k).length > 0).map((k) => <optgroup key={k.name} label={k.name}>{parts(k).map((p) => option(k.name, p, `${k.name}: ${p}`))}</optgroup>)}
  </>;
  const gone = key.startsWith("[") && !options.has(key);
  return (
    <span className="row wrap" style={{ gap: 6 }}>
      <select className="input" style={{ width: 190 }} aria-label={label} value={key} onChange={(e) => { setNumber(""); choose(e.target.value); }}>
        <option value="">Choose…</option>
        {gone && <option value={key}>{[v.of, v.part].filter(Boolean).join(": ")} (not there)</option>}
        {body}
        <optgroup label="Written here"><option value="as:number">A number</option><option value="as:text">A text</option><option value="as:date">A day</option><option value="yes">Yes</option><option value="no">No</option><option value="today">Today</option></optgroup>
      </select>
      {as === "number" ? <input className="input" style={{ width: 100 }} inputMode="decimal" aria-label={`${label}: the number`} value={number} onChange={(e) => { setNumber(e.target.value); const n = Number(e.target.value.replace(",", ".")); set({ as, fixed: e.target.value.trim() && Number.isFinite(n) ? n : "" }); }} />
        : as && <input className="input" style={{ width: 160 }} type={as === "date" ? "date" : "text"} aria-label={`${label}: the ${as === "date" ? "day" : "text"}`} value={String(v.fixed ?? "")} onChange={(e) => set({ as, fixed: e.target.value, is_date: as === "date" })} />}
      {of?.is === "answer" && !of.parts && <input className="input" style={{ width: 130 }} aria-label={`${label}: part of the answer`} placeholder="part, as in rate" value={v.part ?? ""} onChange={(e) => set({ ...v, part: e.target.value || null })} />}
      {zero && (v.of || v.part) && <label className="row xs" style={{ gap: 4 }}><input type="checkbox" checked={v.if_blank === 0} onChange={(e) => set({ ...v, if_blank: e.target.checked ? 0 : null })} />0 if blank</label>}
    </span>
  );
}

/** One of the names from before that stands for what the step needs. */
function One({ value, set, known, is, label }: { value?: string | null; set: (v: string) => void; known: Known[]; is: Known["is"][]; label: string }) {
  const fit = known.filter((k) => is.includes(k.is));
  return <select className="input" style={{ width: 190 }} aria-label={label} value={value ?? ""} onChange={(e) => set(e.target.value)}>
    <option value="">{fit.length === 0 ? "Nothing before it fits" : "Choose…"}</option>
    {value && !fit.some((k) => k.name === value) && <option value={value}>{value} (not there)</option>}
    {fit.map((k) => <option key={k.name} value={k.name}>{k.name}{k.type ? ` (${k.type})` : ""}</option>)}
  </select>;
}
const Choice = ({ value, set, options, label, first = "Choose…", width = 170 }: { value?: string | null; set: (v: string) => void; options: (string | [string, string])[]; label: string; first?: string | null; width?: number }) => (
  <select className="input" style={{ width }} aria-label={label} value={value ?? ""} onChange={(e) => set(e.target.value)}>
    {first !== null && <option value="">{first}</option>}
    {value && !options.some((o) => (Array.isArray(o) ? o[0] : o) === value) && <option value={value}>{value} (not there)</option>}
    {options.map((o) => (Array.isArray(o) ? <option key={o[0]} value={o[0]}>{o[1]}</option> : <option key={o} value={o}>{o}</option>))}
  </select>);
const Remove = ({ label, onClick }: { label: string; onClick: () => void }) => <button type="button" className="btn sm ghost icon" aria-label={label} onClick={onClick}><Trash2 size={12} /></button>;
const Add = ({ children, onClick, disabled }: { children: ReactNode; onClick: () => void; disabled?: boolean }) => <button type="button" className="btn sm" style={{ alignSelf: "flex-start", justifySelf: "start" }} disabled={disabled} onClick={onClick}><Plus size={12} /> {children}</button>;
const swapped = <T,>(list: T[], at: number, x: T | null): T[] => (x === null ? list.filter((_, i) => i !== at) : list.map((y, i) => (i === at ? x : y)));

const OPS: [string, string][] = [["is", "is"], ["is_not", "is not"], ["more", "is more than"], ["at_least", "is at least"], ["less", "is less than"], ["at_most", "is at most"], ["contains", "contains"], ["blank", "is blank"], ["not_blank", "is not blank"]];
const TEST: Test = { left: {}, op: "is", right: {} };
function TestsField({ t, set, known, row, label }: { t: Tests; set: (t: Tests | null) => void; known: Known[]; row?: Known; label: string }) {
  const put = (i: number, x: Test | null) => { const tests = swapped(t.tests, i, x); set(tests.length ? { ...t, tests } : null); };
  return (
    <div className="stack tight">
      {t.tests.length > 1 && <Choice width={230} label={`${label}: how many have to hold`} first={null} value={t.match} set={(v) => set({ ...t, match: v as Tests["match"] })} options={[["all", "All of these have to hold"], ["any", "One of these is enough"]]} />}
      {t.tests.map((x, i) => (
        <div key={i} className="row wrap" style={{ gap: 6 }}>
          <Pick label={`${label} ${i + 1}: value`} v={x.left} known={known} row={row} set={(left) => put(i, { ...x, left })} />
          <Choice width={140} label={`${label} ${i + 1}: comparison`} first={null} value={x.op} options={OPS} set={(op) => put(i, { ...x, op, right: op.endsWith("blank") ? null : x.right ?? {} })} />
          {!x.op.endsWith("blank") && <Pick label={`${label} ${i + 1}: compared with`} v={x.right ?? {}} known={known} row={row} set={(right) => put(i, { ...x, right })} />}
          {(t.tests.length > 1 || row) && <Remove label={`Remove ${label.toLowerCase()} ${i + 1}`} onClick={() => put(i, null)} />}
        </div>))}
      <Add disabled={t.tests.length >= 10} onClick={() => set({ ...t, tests: [...t.tests, TEST] })}>And a condition</Add>
    </div>
  );
}

function Sets({ of, set, type, known, add, label }: { of: SetTo[]; set: (v: SetTo[]) => void; type?: string | null; known: Known[]; add: string; label: string }) {
  const w = useContext(Around);
  return <div className="stack tight">
    {of.map((x, i) => <div key={i} className="row wrap" style={{ gap: 6 }}>
      <Choice label={`${label} ${i + 1}: property`} first="Property…" value={x.property} options={propertiesOf(w, type)} set={(property) => set(swapped(of, i, { ...x, property }))} />
      <span className="small">is</span><Pick label={`${label} ${i + 1}: value`} v={x.value} known={known} set={(value) => set(swapped(of, i, { ...x, value }))} />
      <Remove label={`Remove ${label.toLowerCase()} ${i + 1}`} onClick={() => set(swapped(of, i, null))} />
    </div>)}
    <Add disabled={!type} onClick={() => set([...of, { property: "", value: {} }])}>{add}</Add>
  </div>;
}

function Hand({ of, set, known, fixed, none }: { of: Handed[]; set: (v: Handed[]) => void; known: Known[]; fixed?: boolean; none?: boolean }) {
  return <div className="stack tight">
    {of.map((h, i) => <div key={i} className="row wrap" style={{ gap: 6 }}>
      {fixed ? <span className="small mono">{h.name}</span> : <input className="input" style={{ width: 130 }} aria-label={`What value ${i + 1} is called`} placeholder="what it is" value={h.name} onChange={(e) => set(swapped(of, i, { ...h, name: e.target.value.replace(/\W/g, "_") }))} />}
      <Pick label={`Value ${i + 1}`} v={h.value} known={known} whole set={(value) => set(swapped(of, i, { ...h, value }))} />
      {!fixed && (of.length > 1 || none) && <Remove label={`Remove value ${i + 1}`} onClick={() => set(swapped(of, i, null))} />}
    </div>)}
    {!fixed && <Add disabled={of.length >= 8} onClick={() => set([...of, { name: "", value: {} }])}>{of.length ? "Another value" : "Hand it a value"}</Add>}
  </div>;
}

/** The types whose records the model may search by itself, and what it sees of them. */
function Reads({ of, set }: { of: Readable[]; set: (v: Readable[]) => void }) {
  const w = useContext(Around);
  return <div className="stack tight">
    {of.map((r, i) => <div key={i} className="stack tight" style={{ borderLeft: "2px solid var(--line)", paddingLeft: 10 }}>
      <div className="row wrap" style={{ gap: 6 }}><Choice label={`Type ${i + 1} that it can look up`} value={r.type} options={w.types.map((t) => t.name).filter((t) => t === r.type || !of.some((x) => x.type === t))} set={(type) => set(swapped(of, i, { type, properties: [] }))} />
        <Remove label={`Remove type ${i + 1}`} onClick={() => set(swapped(of, i, null))} /></div>
      {r.type && <div className="row wrap" role="group" aria-label={`What it sees of each ${r.type}`} style={{ gap: 10 }}>{[...new Set([...propertiesOf(w, r.type), ...r.properties])].map((p) => <label key={p} className="check small"><input type="checkbox" checked={r.properties.includes(p)}
        disabled={!r.properties.includes(p) && r.properties.length >= 10} onChange={(e) => set(swapped(of, i, { ...r, properties: e.target.checked ? [...r.properties, p] : r.properties.filter((x) => x !== p) }))} />{p}</label>)}</div>}
    </div>)}
    <Add disabled={of.length >= 5} onClick={() => set([...of, { type: "", properties: [] }])}>{of.length ? "Another type" : "Let it look up records"}</Add>
  </div>;
}

/** The functions that a model may use by itself: those that work on values alone, or those whose changes it may ask for. */
function Calls({ of, set, changing }: { of: string[]; set: (v: string[]) => void; changing?: boolean }) {
  const w = useContext(Around), can = w.functions.filter((f) => !f.problem && (changing ? f.gives === "changes" && !f.asks?.length && !f.asks_model : f.gives && !f.on_records));
  const [open, setOpen] = useState(of.length > 0);
  if (!can.length && !of.length) return null;
  if (!open) return <Add onClick={() => setOpen(true)}>{changing ? "Let it ask for changes" : "Let it use a function"}</Add>;
  return <div className="row wrap" role="group" aria-label={changing ? "Functions whose changes it can ask for" : "Functions that it can use"} style={{ gap: 10, borderLeft: "2px solid var(--line)", paddingLeft: 10 }}>
    <span className="small muted">{changing ? "It may ask for the changes of" : "It may use"}</span>
    {[...new Set([...can.map((f) => f.name), ...of])].map((name) => <label key={name} className="check small" title={can.find((f) => f.name === name)?.about}><input type="checkbox" checked={of.includes(name)}
      disabled={!of.includes(name) && of.length >= 5} onChange={(e) => set(e.target.checked ? [...of, name] : of.filter((x) => x !== name))} />{name}</label>)}
  </div>;
}

const FORMS: [string, string][] = [["text", "Text"], ["number", "A number"], ["date", "A day"], ["yesno", "Yes or no"], ["words", "One of these words"]];
/** What the model has to answer. The words stay as they are typed until they make sense. */
function FormField({ v, set, label }: { v: Form | string[]; set: (v: Form | string[]) => void; label: string }) {
  const [words, setWords] = useState(Array.isArray(v) ? v.join("; ") : "");
  return <span className="row wrap" style={{ gap: 6 }}>
    <Choice label={label} first={null} value={Array.isArray(v) ? "words" : v} options={FORMS} set={(k) => { setWords(k === "words" ? "yes; no" : ""); set(k === "words" ? ["yes", "no"] : k as Form); }} />
    {Array.isArray(v) && <input className="input" style={{ width: 260 }} aria-label={`${label}: the words, with ; between them`} placeholder="refund; repair; other" value={words} onChange={(e) => { setWords(e.target.value); set(e.target.value.split(";").map((x) => x.trim()).filter(Boolean)); }} />}
  </span>;
}
function GivesField({ v, set }: { v: Gives; set: (v: Gives) => void }) {
  const several = typeof v === "object" && !Array.isArray(v);
  const parts = several ? Object.entries(v) : [];
  const [names, setNames] = useState(parts.map(([k]) => k));
  const keep = (next: [string, Form | string[]][]) => { setNames(next.map(([k]) => k)); set(Object.fromEntries(next.filter(([k], i) => k && next.findIndex(([x]) => x === k) === i))); };
  const rows = names.map((k): [string, Form | string[]] => [k, several ? v[k] ?? "text" : "text"]);
  return <div className="stack tight">
    <Choice width={230} label="How many answers" first={null} value={several ? "several" : "one"} options={[["one", "One answer"], ["several", "Several, each with a name"]]} set={(k) => (k === "one" ? set("text") : keep([["kind", "text"]]))} />
    {!several ? <FormField label="The answer is" v={v as Form | string[]} set={set} /> : <>
      {rows.map(([k, form], i) => <div key={i} className="row wrap" style={{ gap: 6 }}>
        <input className="input" style={{ width: 130 }} aria-label={`Name of answer ${i + 1}`} value={k} onChange={(e) => keep(swapped(rows, i, [e.target.value.replace(/\W/g, "_"), form]))} />
        <FormField label={`Answer ${i + 1} is`} v={form} set={(f) => keep(swapped(rows, i, [k, f]))} />
        {rows.length > 1 && <Remove label={`Remove answer ${i + 1}`} onClick={() => keep(swapped(rows, i, null))} />}
      </div>)}
      <Add disabled={rows.length >= 10} onClick={() => keep([...rows, [unused(names, "part"), "text"]])}>Another answer</Add></>}
  </div>;
}

// --------------------------------------------------------------------------- one step
const KINDS: [string, [string, string][]][] = [
  ["Read", [["records", "Find records"], ["total", "Count or add up a list"], ["call", "Use another function"], ["ask_system", "Ask another system"], ["ask_model", "Ask a model"]]],
  ["Work out", [["calculate", "Calculate"], ["text", "Write a text"], ["choose", "Choose a value"]]],
  ["Go through", [["for_each", "For each of a list"], ["when", "Only when"]]],
  ["Change", [["change", "Change a record"], ["create", "Create a record"], ["link", "Link two records"], ["unlink", "Remove a link"], ["delete", "Delete a record"]]]];
const SAID = Object.fromEntries(KINDS.flatMap(([, k]) => k));
const START: Record<string, () => Partial<Step> & { word?: string }> = {
  records: () => ({ word: "found", type: "" }), total: () => ({ word: "total", how: "count", of: "" }), calculate: () => ({ word: "result", start: {}, then: [{ op: "*", value: {} }] }),
  text: () => ({ word: "message", text: "" }), choose: () => ({ word: "choice", cases: [{ when: { match: "all", tests: [TEST] }, value: {} }] }),
  ask_model: () => ({ word: "answer", question: "", gives: "text", hand: [{ name: "message", value: {} }] }), ask_system: () => ({ word: "reply", system: "", hand: [] }), call: () => ({ word: "given", function: "", values: [] }),
  create: () => ({ word: "created", type: "", set: [] }), change: () => ({ of: "", set: [{ property: "", value: {} }] }), link: () => ({ of: "", to: "" }), unlink: () => ({ of: "", to: "" }), delete: () => ({ of: "" }),
  for_each: () => ({ word: "each", of: "", steps: [] }), when: () => ({ when: { match: "all", tests: [TEST] }, steps: [] }) };
const DEEP = 3;

interface Editing { all: string[]; rename: (old: string, now: string) => string | null }
const Names = createContext<Editing>({ all: [], rename: () => null });

/** A name is changed everywhere once it is finished, and not with every letter. */
function NameField({ name, label }: { name: string; label: string }) {
  const { rename } = useContext(Names);
  const [text, setText] = useState(name), [why, setWhy] = useState<string | null>(null);
  useEffect(() => { setText(name); setWhy(null); }, [name]);
  const done = () => { if (text !== name) setWhy(rename(name, text)); };
  return <span><input className="input mono" style={{ width: 150 }} aria-label={label} aria-invalid={!!why} value={text} onChange={(e) => setText(e.target.value.toLowerCase().replace(/[^a-z0-9_]/g, "_"))} onBlur={done} onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); done(); } }} />
    {why && <span className="xs" role="alert" style={{ color: "var(--bad)" }}> {why}</span>}</span>;
}

/** The name for what a step works out. A value from before can get a new one, such as what is left to hand out. */
function Into({ s, set, known }: { s: Step; set: (s: Step) => void; known: Known[] }) {
  const { all } = useContext(Names);
  const before = known.filter((k) => k.is === "value").map((k) => k.name), again = before.includes(s.name ?? "");
  const may = ["calculate", "text", "choose"].includes(s.do) && before.length > 0;
  return <span className="row wrap" style={{ gap: 6 }}><span className="small">Call it</span>
    {may && <Choice width={190} label="Where the value goes" first={null} value={again ? s.name : ""} options={[["", "a new name"], ...before.map((n): [string, string] => [n, `${n}, instead of what it was`])]} set={(n) => set({ ...s, name: n || unused(all, String(START[s.do]().word)) })} />}
    {!again && <NameField name={s.name ?? ""} label={`Name of what "${SAID[s.do]}" gives`} />}</span>;
}

const Line = ({ children }: { children: ReactNode }) => <div className="row wrap" style={{ gap: 6 }}>{children}</div>;
const Says = ({ children }: { children: ReactNode }) => <span className="small">{children}</span>;

function Fields({ s, set, known, at, deep }: { s: Step; set: (s: Step) => void; known: Known[]; at: string; deep: number }) {
  const w = useContext(Around), types = w.types.map((t) => t.name);
  const of = known.find((k) => k.name === s.of);
  const into = <Into s={s} set={set} known={known} />;
  const patch = (x: Partial<Step>) => set({ ...s, ...x });
  if (s.do === "records") {
    const from = s.linked_to !== undefined && s.linked_to !== null ? "linked" : s.among !== undefined && s.among !== null ? "among" : "type";
    const holder = known.find((k) => k.name === s.linked_to), list = known.find((k) => k.name === s.among);
    const got = adds(w, { ...s, one: false }, known), row: Known | undefined = got ? { ...got, name: "row", is: "record" } : undefined, props = row?.type ? propertiesOf(w, row.type) : row?.parts ?? [];
    return <>
      <Line>
        <Choice width={210} label="Where the records come from" first={null} value={from} options={[["type", "All records of a type"], ["linked", "Those linked to a record"], ["among", "Some of an earlier list"]]}
          set={(k) => set({ do: s.do, name: s.name, ...(k === "type" ? { type: "" } : k === "linked" ? { linked_to: "", link: "" } : { among: "" }) })} />
        {from === "type" && <Choice label="Type of the records" value={s.type} options={types} set={(type) => patch({ type, equal: [], only: null, by: null })} />}
        {from === "linked" && <><One label="Linked to which record" is={["record"]} known={known} value={s.linked_to} set={(linked_to) => patch({ linked_to, link: "", only: null, by: null })} />
          <Choice label="Which linked records" value={s.link} options={linksOf(w, holder?.type).map((l): [string, string] => [l.word, l.word === l.type ? l.type : `${l.type} (${l.word})`])} set={(link) => patch({ link, only: null, by: null })} /></>}
        {from === "among" && <One label="Which list" is={["records", "answers"]} known={known} value={s.among} set={(among) => patch({ among, only: null, by: null })} />}
      </Line>
      {from === "type" && s.type && <Sets label="Looked for" add="Where a property is a value" type={s.type} known={known} of={s.equal ?? []} set={(equal) => patch({ equal })} />}
      {(row?.type || list) && (s.only ? <><Says>Only those where</Says><TestsField label="Condition" t={s.only} row={row} known={known} set={(only) => patch({ only })} /></> : <Add onClick={() => patch({ only: { match: "all", tests: [TEST] } })}>Only those where…</Add>)}
      {props.length > 0 && <Line><Says>In the order of</Says>
        <Choice label="In the order of" first="how they were loaded" value={s.by} options={props} set={(by) => patch({ by: by || null, ...(by ? {} : { largest_first: false }) })} />
        {s.by && <Choice width={210} label="Which comes first" first={null} value={s.largest_first ? "down" : "up"} options={[["up", "smallest or earliest first"], ["down", "largest or latest first"]]} set={(k) => patch({ largest_first: k === "down" })} />}
        <Choice width={150} label="How many of them" first={null} value={s.one ? "one" : s.first ? "some" : "all"} options={[["all", "all of them"], ["some", "the first few"], ["one", "only the first"]]} set={(k) => patch({ one: k === "one", first: k === "some" ? 10 : null })} />
        {!s.one && !!s.first && <input className="input" style={{ width: 80 }} type="number" min={1} max={2000} aria-label="How many" value={s.first} onChange={(e) => patch({ first: Math.max(1, Math.trunc(Number(e.target.value) || 1)) })} />}
      </Line>}
      {into}</>;
  }
  if (s.do === "total") return <><Line>
    <Choice width={150} label="What to work out" first={null} value={s.how} options={[["count", "How many"], ["sum", "The sum"], ["average", "The average"], ["smallest", "The smallest"], ["largest", "The largest"], ["values", "The list of"]]} set={(how) => patch({ how, ...(how === "count" ? { part: null } : {}) })} />
    {s.how !== "count" && of && of.is !== "values" && (of.is === "answers" && !of.parts ? <input className="input" style={{ width: 130 }} aria-label="Which part" value={s.part ?? ""} onChange={(e) => patch({ part: e.target.value || null })} /> : <Choice label="Which property" first="Property…" value={s.part} options={of.type ? propertiesOf(w, of.type) : of.parts ?? []} set={(part) => patch({ part: part || null })} />)}
    <Says>of</Says><One label="Which list" is={["records", "values", "answers"]} known={known} value={s.of} set={(v) => patch({ of: v, part: null })} /></Line>{into}</>;
  if (s.do === "calculate") return <><Line><Pick zero label="Start with" v={s.start ?? {}} known={known} set={(start) => patch({ start })} /></Line>
    {(s.then ?? []).map((x, i) => <Line key={i}><Choice width={110} label={`Calculation ${i + 1}`} first={null} value={x.op} options={[["+", "plus"], ["-", "minus"], ["*", "times"], ["/", "divided by"]]} set={(op) => patch({ then: swapped(s.then ?? [], i, { ...x, op }) })} />
      <Pick zero label={`Calculation ${i + 1}: value`} v={x.value} known={known} set={(value) => patch({ then: swapped(s.then ?? [], i, { ...x, value }) })} /><Remove label={`Remove calculation ${i + 1}`} onClick={() => patch({ then: swapped(s.then ?? [], i, null) })} /></Line>)}
    <Line><Add disabled={(s.then?.length ?? 0) >= 10} onClick={() => patch({ then: [...(s.then ?? []), { op: "+", value: {} }] })}>Go on calculating</Add>
      <Choice width={170} label="Rounding" first="not rounded" value={s.decimals === null || s.decimals === undefined ? "" : String(s.decimals)} options={[["0", "to a whole number"], ["1", "to 1 decimal"], ["2", "to 2 decimals"], ["3", "to 3 decimals"], ["4", "to 4 decimals"]]} set={(d) => patch({ decimals: d === "" ? null : Number(d) })} /></Line>
    {(s.then?.length ?? 0) > 1 && <p className="xs muted">One after the other, as on a pocket calculator.</p>}{into}</>;
  if (s.do === "text") return <><textarea className="input" rows={2} maxLength={2000} aria-label="The text" placeholder="Dear {customer.name}, you owe {total}." value={s.text ?? ""} onChange={(e) => patch({ text: e.target.value })} />
    <Line><Says>Put in</Says><Choice width={210} label="Put a value into the text" value="" options={known.flatMap((k): [string, string][] => (k.is === "value" ? [[k.name, k.name]] : ["record", "answer"].includes(k.is) ? (k.type ? propertiesOf(w, k.type) : k.parts ?? []).map((p): [string, string] => [`${k.name}.${p}`, `${k.name}: ${p}`]) : []))} set={(gap) => gap && patch({ text: `${s.text ?? ""}{${gap}}` })} /></Line>{into}</>;
  if (s.do === "choose") return <>{(s.cases ?? []).map((c, i) => <div key={i} className="stack tight" style={{ borderLeft: "2px solid var(--line)", paddingLeft: 10 }}>
      <Line><Pick label={`Case ${i + 1}: value`} v={c.value} known={known} set={(value) => patch({ cases: swapped(s.cases ?? [], i, { ...c, value }) })} /><Says>when</Says>{(s.cases?.length ?? 0) > 1 && <Remove label={`Remove case ${i + 1}`} onClick={() => patch({ cases: swapped(s.cases ?? [], i, null) })} />}</Line>
      <TestsField label={`Case ${i + 1}: condition`} t={c.when} known={known} set={(when) => when && patch({ cases: swapped(s.cases ?? [], i, { ...c, when }) })} /></div>)}
    <Add disabled={(s.cases?.length ?? 0) >= 10} onClick={() => patch({ cases: [...(s.cases ?? []), { when: { match: "all", tests: [TEST] }, value: {} }] })}>Another case</Add>
    <Line><Says>Otherwise</Says>{s.otherwise && !Array.isArray(s.otherwise) ? <><Pick label="Otherwise" v={s.otherwise} known={known} set={(otherwise) => patch({ otherwise })} /><Remove label="Remove the value for otherwise" onClick={() => patch({ otherwise: null })} /></> : <><Says>blank</Says><Add onClick={() => patch({ otherwise: {} })}>Give a value</Add></>}</Line>{into}</>;
  if (s.do === "ask_model") return <><textarea className="input" rows={2} maxLength={1000} aria-label="The question" placeholder="What does the customer want?" value={s.question ?? ""} onChange={(e) => patch({ question: e.target.value })} />
    <Says>It reads</Says><Hand none={!!s.reads?.length} of={s.hand ?? []} known={known} set={(hand) => patch({ hand })} />
    <Reads of={s.reads ?? []} set={(reads) => patch({ reads })} /><Calls of={s.calls ?? []} set={(calls) => patch({ calls })} />{w.changing || s.does?.length ? <Calls changing of={s.does ?? []} set={(does) => patch({ does })} /> : null}<Says>It answers with</Says><GivesField v={s.gives ?? "text"} set={(gives) => patch({ gives })} />
    <p className="xs muted">{s.reads?.length ? "It searches these records by itself and sees only what is ticked. " : ""}{s.calls?.length ? "It calls these functions with values that it chooses. " : ""}{s.does?.length ? "What it asks for joins the list of changes that a person sees first. " : ""}{s.reads?.length || s.calls?.length || s.does?.length ? "It can take up to 12 steps. " : ""}What it reads goes to the model that an owner allowed under Administration. It can be wrong, so let a person approve what matters.</p>{into}</>;
  if (s.do === "ask_system") return <>{w.systems.length === 0 ? <p className="small muted">An owner adds a system under Integrations first.</p> : <Line><Choice label="Which system" value={s.system} options={w.systems.map((x) => x.name)} set={(system) => patch({ system, hand: (w.systems.find((x) => x.name === system)?.gaps ?? []).map((name) => ({ name, value: {} })) })} /></Line>}
    {(s.hand?.length ?? 0) > 0 && <Hand fixed of={s.hand ?? []} known={known} set={(hand) => patch({ hand })} />}{into}</>;
  if (s.do === "call") { const f = w.functions.find((x) => x.name === s.function); return <>
    <Line><Choice label="Which function" value={s.function} options={w.functions.filter((x) => x.gives && x.gives !== "changes").map((x) => x.name)} set={(name) => patch({ function: name, values: (w.functions.find((x) => x.name === name)?.inputs ?? []).map(() => ({})) })} /></Line>
    {f && f.inputs.map((x, i) => <Line key={x.name}><Says>{x.name}</Says><Pick whole label={`Value for ${x.name}`} v={s.values?.[i] ?? {}} known={known} set={(v) => patch({ values: f.inputs.map((_, n) => (n === i ? v : s.values?.[n] ?? {})) })} /></Line>)}{into}</>; }
  if (s.do === "create") return <><Line><Choice label="Type of the new record" value={s.type} options={types} set={(type) => patch({ type, set: [] })} /></Line><Sets label="New value" add="Give it a value" type={s.type} known={known} of={s.set ?? []} set={(v) => patch({ set: v })} />{into}</>;
  if (s.do === "change") return <><Line><One label="Which record" is={["record"]} known={known} value={s.of} set={(v) => patch({ of: v, set: [{ property: "", value: {} }] })} /></Line><Sets label="New value" add="And another property" type={of?.type} known={known} of={s.set ?? []} set={(v) => patch({ set: v })} /></>;
  if (s.do === "link" || s.do === "unlink") return <Line><One label="Which record" is={["record"]} known={known} value={s.of} set={(v) => patch({ of: v, link: null })} /><Says>{s.do === "link" ? "to" : "from"}</Says><One label="Which other record" is={["record"]} known={known} value={s.to} set={(to) => patch({ to, link: null })} />
    {(() => { const to = known.find((k) => k.name === s.to)?.type, named = linksOf(w, of?.type).filter((l) => same(l.type, to) && l.word !== l.type); return named.length > 0 && <Choice label="Which link" value={s.link} options={named.map((l) => l.word)} set={(link) => patch({ link: link || null })} />; })()}</Line>;
  if (s.do === "delete") return <Line><One label="Which record" is={["record"]} known={known} value={s.of} set={(v) => patch({ of: v })} /></Line>;
  if (s.do === "for_each") { const inner: Known[] = of && s.name ? [...known, { ...of, name: s.name, is: one(of.is) }] : known; return <>
    <Line><One label="Which list" is={["records", "values", "answers"]} known={known} value={s.of} set={(v) => patch({ of: v })} /><Says>and call each one</Says><NameField name={s.name ?? ""} label="Name of each one" /></Line>
    <Block steps={s.steps ?? []} set={(steps) => patch({ steps })} known={inner} before={`${at}.`} deep={deep + 1} /></>; }
  return <><TestsField label="Condition" t={s.when ?? { match: "all", tests: [TEST] }} known={known} set={(when) => when && patch({ when })} />
    <Says>Then</Says><Block steps={s.steps ?? []} set={(steps) => patch({ steps })} known={known} before={`${at}.`} deep={deep + 1} />
    <details className="more" open={Array.isArray(s.otherwise) && s.otherwise.length > 0}><summary>Otherwise</summary><Block steps={Array.isArray(s.otherwise) ? s.otherwise : []} set={(otherwise) => patch({ otherwise })} known={known} before={`${at}.else.`} deep={deep + 1} /></details></>;
}

/** What a step gave in the last try, the last line of it. */
function Gave({ at }: { at: string }) {
  const seen = useContext(Around).seen.filter((x) => x.step === at), last = seen[seen.length - 1];
  if (!last) return null;
  return <p className="xs" data-testid={`gave-${at}`} style={{ margin: 0, overflowWrap: "anywhere" }}><b>Gave</b> {last.values.map((v, i) => <span key={i} className="badge" style={{ marginRight: 4, whiteSpace: "normal" }}>{v}</span>)}{last.times > last.values.length && ` and ${last.times - last.values.length} more`}</p>;
}

function Block({ steps, set, known, before, deep }: { steps: Step[]; set: (s: Step[]) => void; known: Known[]; before: string; deep: number }) {
  const w = useContext(Around), { all } = useContext(Names), scope = scopes(w, steps, known);
  const move = (i: number, by: number) => { const next = [...steps]; [next[i], next[i + by]] = [next[i + by], next[i]]; set(next); };
  return <div className="stack tight">
    {steps.map((s, i) => { const at = `${before}${i + 1}`; return (
      <div key={i} className="fn-step" style={{ margin: 0 }} data-testid={`step-${at}`}>
        <div className="row between"><b className="small">{at.replaceAll("else", "otherwise")}. {SAID[s.do] ?? s.do}</b><span className="row" style={{ gap: 2 }}>
          <button type="button" className="btn sm ghost icon" aria-label={`Move step ${at} up`} disabled={i === 0} onClick={() => move(i, -1)}><ArrowUp size={12} /></button>
          <button type="button" className="btn sm ghost icon" aria-label={`Move step ${at} down`} disabled={i === steps.length - 1} onClick={() => move(i, 1)}><ArrowDown size={12} /></button>
          <Remove label={`Remove step ${at}`} onClick={() => set(swapped(steps, i, null))} /></span></div>
        <Fields key={s.do} s={s} at={at} deep={deep} known={scope[i]} set={(x) => set(swapped(steps, i, x))} />
        <Gave at={at} />
      </div>); })}
    <select className="input" style={{ width: 200 }} aria-label={before ? `Add a step in ${before.slice(0, -1)}` : "Add a step"} value="" onChange={(e) => { const { word, ...rest } = START[e.target.value](); set([...steps, { do: e.target.value, ...(word ? { name: unused(all, word) } : {}), ...rest }]); }}>
      <option value="">Add a step…</option>
      {KINDS.filter(([group]) => group !== "Go through" || deep < DEEP).map(([group, kinds]) => <optgroup key={group} label={group}>{kinds.map(([k, text]) => <option key={k} value={k}>{text}</option>)}</optgroup>)}
    </select>
  </div>;
}

// --------------------------------------------------------------------------- what goes in and what comes out
function InputsField({ d, set }: { d: StepsOf; set: (d: StepsOf) => void }) {
  const w = useContext(Around);
  const put = (i: number, x: StepInput | null) => set({ ...d, inputs: swapped(d.inputs, i, x) });
  const kinds: [string, string][] = [["number", "a number"], ["text", "a text"], ["date", "a day"], ["yesno", "yes or no"], ...w.types.map((t): [string, string] => [`type:${t.name}`, `a record: ${t.name}`]), ["many:number", "a list of numbers"], ["many:text", "a list of texts"], ["many:date", "a list of days"]];
  return <div className="stack tight">
    {d.inputs.map((x, i) => <Line key={i}><NameField name={x.name} label={`Name of input ${i + 1}`} /><Says>is</Says>
      <Choice width={210} label={`What input ${i + 1} is`} first={null} value={x.type ? `type:${x.type}` : `${x.many ? "many:" : ""}${x.kind}`} options={kinds} set={(k) => put(i, { name: x.name, blank: x.blank, ...(k.startsWith("type:") ? { type: k.slice(5) } : { kind: k.replace("many:", "") as Form, many: k.startsWith("many:") }) })} />
      <label className="row xs" style={{ gap: 4 }}><input type="checkbox" checked={!!x.blank} onChange={(e) => put(i, { ...x, blank: e.target.checked })} />can be blank</label>
      {d.inputs.length > 1 && <Remove label={`Remove input ${i + 1}`} onClick={() => put(i, null)} />}</Line>)}
    <Add disabled={d.inputs.length >= 8} onClick={() => set({ ...d, inputs: [...d.inputs, { name: unused(every(d), "value"), kind: "number" }] })}>Another input</Add>
  </div>;
}

function GivesOut({ g, set, known }: { g: Out; set: (g: Out) => void; known: Known[] }) {
  const isType = !!g.type || g.value !== undefined && g.value !== null && g.kind === null;
  const kind = g.kind ? `${g.many ? "many:" : ""}${g.kind}` : isType ? (g.many ? "records" : "record") : "";
  const pick = (name: string, many: boolean) => set({ kind: null, type: known.find((k) => k.name === name)?.type ?? null, many, value: { of: name } });
  return <Line>
    <Choice width={220} label="What comes out" first="What it changes" value={kind} options={[["number", "A number"], ["text", "A text"], ["date", "A day"], ["yesno", "Yes or no"], ["record", "One record"], ["records", "A list of records"], ["many:number", "A list of numbers"], ["many:text", "A list of texts"], ["many:date", "A list of days"]]}
      set={(k) => set(!k ? {} : k === "record" || k === "records" ? { kind: null, type: null, many: k === "records", value: {} } : { kind: k.replace("many:", "") as Form, many: k.startsWith("many:"), value: {} })} />
    {isType ? <One label="Which one comes out" is={[g.many ? "records" : "record"]} known={known} value={g.value?.of} set={(n) => pick(n, !!g.many)} />
      : g.kind && (g.many ? <One label="Which list comes out" is={["values"]} known={known} value={g.value?.of} set={(n) => set({ ...g, value: { of: n } })} /> : <Pick label="Which value comes out" v={g.value ?? {}} known={known} set={(value) => set({ ...g, value })} />)}
  </Line>;
}

// --------------------------------------------------------------------------- the form
const NEW: StepsOf = { name: "", about: "", inputs: [{ name: "amount", kind: "number" }], steps: [], gives: {} };
const wordsOf = (examples: Given[]) => examples.map((v) => (Array.isArray(v) ? v.map((x) => show(x) || "blank").join("; ") : show(v) || "blank")).join(", ");

export function EditSteps({ ws, old, onClose, onSaved, onCode }: { ws: string; old: CodeFunction | null; onClose: () => void; onSaved: () => void; onCode: (code: string) => void }) {
  const [d, setD] = useState<StepsOf>(old?.steps ?? NEW);
  const [round, setRound] = useState(0);  // the fields start again when other steps are put into the form
  const [examples, setExamples] = useState<Example[]>(old?.examples ?? []);
  const [result, setResult] = useState<{ of: string; d?: Tried; error?: string } | null>(null);
  const [shape, setShape] = useState<Tried | null>(null);
  const [given, setGiven] = useState<Record<string, Given>>({});
  const [picked, setPicked] = useState<Record<string, { id: string; title: string } | null>>({});
  const [ran, setRan] = useState<{ of: string; d: Ran } | null>(null);
  const ontology = useApi<{ object_types: ObjectType[]; link_types: LinkType[] }>(`/workspaces/${ws}/ontology`, [ws]);
  const functions = useApi<{ items: CodeFunction[] }>(`/workspaces/${ws}/functions`, [ws]);
  const systems = useApi<{ items: System[] }>(`/workspaces/${ws}/outside-systems`, [ws]);
  const { run, busy } = useAction();
  const steps = sent(d) as StepsOf, body = JSON.stringify(steps), asked = JSON.stringify([steps, examples]);
  const lack = !d.name.trim() ? "Give the function a name" : firstLack(d.steps) ?? (d.gives.value !== undefined && d.gives.value !== null && empty(d.gives.value) ? "Choose what comes out" : null);
  useEffect(() => {
    if (lack) return;
    let current = true;
    const timer = setTimeout(() => {
      post<Tried>(`/workspaces/${ws}/functions/try`, { steps: JSON.parse(body), examples }).then((x) => { if (current) { setResult({ of: asked, d: x }); setShape(x); } }, (e: Error) => { if (current) setResult({ of: asked, error: e.message }); });
    }, 400);
    return () => { current = false; clearTimeout(timer); };
  }, [ws, lack, body, examples, asked]);
  const fresh = !lack && result?.of === asked ? result : null;
  const world: World = { types: (ontology.data?.object_types ?? []).filter((t) => t.status !== "rejected"), links: ontology.data?.link_types ?? [], functions: (functions.data?.items ?? []).filter((f) => f.name !== d.name), systems: systems.data?.items ?? [], seen: ran?.of === body ? ran.d.seen : [], changing: !d.gives.value };
  const start = d.inputs.map((i): Known => ({ name: i.name, is: i.type ? "record" : i.many ? "values" : "value", type: i.type }));
  const known = scopes(world, d.steps, start), taken = every(d);
  const rename = (was: string, now: string) => {
    if (!/^[a-z][a-z0-9_]*$/.test(now)) return "Start with a small letter";
    if (taken.includes(now)) return `There is already something called ${now}`;
    const { name, about, ...rest } = d;
    setD({ name, about, ...renamed(rest, was, now) });
    return null;
  };
  const inputs: FunctionInput[] = shape?.inputs.map((i) => ({ ...i, object_type_id: i.kind.endsWith(" record") ? world.types.find((t) => same(t.name, i.kind.slice(0, -7)))?.id : null })) ?? [];
  const values = () => Object.fromEntries(inputs.map((i) => [i.name, i.kind.endsWith(" record") ? picked[i.name]?.id ?? null : given[i.name] ?? (isList(i) ? [] : null)]));
  const now = useRef(body);
  now.current = body;
  const tryIt = () => run(() => post<Ran>(`/workspaces/${ws}/functions/run`, { steps: JSON.parse(body), inputs: values() })).then((x) => { if (x && now.current === body) setRan({ of: body, d: x }); });
  const out = ran?.of === body ? ran.d : null, onRecords = !!shape?.on_records;
  const right = !!fresh?.d && (onRecords || examples.length > 0 && fresh.d.examples.every((e) => e.right));
  const save = () => run(() => put(`/workspaces/${ws}/functions`, { steps: JSON.parse(body), examples: onRecords ? [] : examples, replaces: old?.version ?? 0 }), "Function saved").then((r) => { if (r) { onSaved(); onClose(); } });
  const forget = () => setRan(null);
  return (
    <Modal wide title={old ? `Function ${old.name}` : "New function without code"} onClose={onClose} footer={<>
      <button className="btn" onClick={onClose}>Cancel</button>
      <button className="btn primary" disabled={busy || !right} onClick={save}>Save</button>
    </>}>
      <Around.Provider value={world}><Names.Provider value={{ all: taken, rename }}><div key={round} className="stack">
        <div className="row wrap" style={{ alignItems: "flex-start" }}>
          <Field label="Name"><input className="input mono" value={d.name} disabled={!!old} placeholder="late_fee" onChange={(e) => setD({ ...d, name: e.target.value.toLowerCase().replace(/[^a-z0-9_]/g, "_") })} /></Field>
          <div className="grow"><Field label="What it is for"><input className="input" maxLength={300} value={d.about} onChange={(e) => setD({ ...d, about: e.target.value })} /></Field></div>
        </div>
        {old && old.used_by.length > 0 && <p className="xs muted">Used by {old.used_by.join(", ")}. What goes in and what comes out have to stay of the same kind.</p>}
        <fieldset className="choices"><legend><b className="small">What goes in</b></legend><InputsField d={d} set={setD} /></fieldset>
        <fieldset className="choices"><legend><b className="small">Steps</b></legend><Block steps={d.steps} set={(s) => setD({ ...d, steps: s })} known={start} before="" deep={0} /></fieldset>
        <fieldset className="choices"><legend><b className="small">What comes out</b></legend><GivesOut g={d.gives} set={(gives) => setD({ ...d, gives })} known={known[known.length - 1]} /></fieldset>
      </div></Names.Provider></Around.Provider>
      <div className="small" role="status" data-testid="steps-result">{lack ? <p className="muted">{lack}.</p> : fresh?.error ? <p style={{ color: "var(--bad)" }}>{fresh.error}.</p> : !fresh?.d ? <p className="muted">Checking…</p>
        : <p>{fresh.d.gives === "changes" ? "It says what has to change. An action calls it, and shows everything it would change before it is run." : right ? "It can be saved." : examples.length === 0 ? "Try it, and keep a right answer as an example. Then it can be saved." : "Not every example comes out as it says."}</p>}</div>
      {shape && !lack && <div className="fn-step"><b className="small">Try it</b>
        <GivenInputs ws={ws} inputs={inputs} given={given} setGiven={(v) => { setGiven(v); forget(); }} chosen={(i) => picked[i.name] ?? null} pick={(name, x) => { setPicked({ ...picked, [name]: x }); forget(); }} />
        <button type="button" className="btn" style={{ justifySelf: "start" }} disabled={busy || !fresh?.d || missingInput(inputs, given, (i) => picked[i.name] ?? null)} onClick={tryIt}><Play size={13} /> Try it</button>
        <div aria-live="polite" data-testid="tried" className="stack tight">{out && <>
          {(out.problem || out.changes) && <ModelLooked of={out.model_looked} />}{out.problem ? <p className="small" style={{ color: "var(--bad)" }}>{out.problem}.</p> : out.changes ? (out.changes.length ? <Planned ws={ws} changes={out.changes} /> : <p><b>Nothing would change.</b></p>) : <Answered ws={ws} answer={out} />}
          <p className="xs muted">Nothing was changed. What each step gave stands below it.</p>
          {!onRecords && !out.problem && <Add disabled={examples.length >= 20} onClick={() => setExamples([...examples, { given: inputs.map((i) => given[i.name] ?? (isList(i) ? [] : null)), gives: out.value, today: out.today }])}>This is right, keep it as an example</Add>}
        </>}</div>
      </div>}
      {!onRecords && examples.length > 0 && <div className="stack tight" data-testid="kept"><b className="small">Examples that every version has to get right</b>{examples.map((e, i) => { const got = fresh?.d?.examples[i]; return (
        <div key={i} className="row small"><span>{wordsOf(e.given)}{e.today ? ` on ${show(e.today)}` : ""} has to give {wordsOf([e.gives])}</span>{got && !got.right && <span style={{ color: "var(--bad)" }}>{got.problem ?? `gives ${wordsOf([got.gives])}`}</span>}<Remove label={`Remove example ${i + 1}`} onClick={() => setExamples(swapped(examples, i, null))} /></div>); })}</div>}
      {fresh?.d && <details className="more"><summary>The code that these steps make</summary><pre className="xs" data-testid="made">{fresh.d.code}</pre>
        <button type="button" className="btn sm" onClick={() => onCode(fresh.d!.code)}>Go on in code</button><p className="xs muted">Once it is saved as code, it no longer opens as steps.</p></details>}
      {old && old.earlier.length > 0 && <details className="more"><summary>Earlier versions ({old.earlier.length})</summary>
        <div className="stack tight">{old.earlier.map((v) => <div key={v.version} className="row between small"><span>Version {v.version}, {v.by}, {stamp(v.at)}{v.steps ? "" : ", written as code"}</span>
          {v.steps && <button type="button" className="btn sm" onClick={() => { setD(v.steps!); setRound(round + 1); forget(); }}>Put these steps above</button>}</div>)}</div></details>}
    </Modal>
  );
}
