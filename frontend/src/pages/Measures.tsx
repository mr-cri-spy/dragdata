import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { Plus, Sparkles, Trash2 } from "lucide-react";
import { del, draftOf, post, put, type NodeView } from "../api";
import { PageHead } from "../components/Shell";
import { Async, Badge, Empty, Field, Modal, TypeChip, useAction, useApi } from "../components/ui";
import { PLACEHOLDER, SHAPE, show } from "../format";
import { useOnEvents, useSession } from "../state";
import { Value, useFormats, type Format } from "../values";
import { AutomationsPanel } from "../components/automations";
import { canAsk, isList, isPlain, plainInputs, type CodeFunction } from "../components/code";
import { ChooseFolder, Place, useFolders, type Folders } from "../components/folders";
import { DraftButton } from "../components/drafts";
import { PartOf, isGroups } from "../components/groups";
import { InputFields, isOpen, typed, type Inputs, type SavedQuery, type Scalar } from "../components/savedsql";
import { Trend, dayName, isDay } from "../components/trend";
import type { Interface } from "../components/interfaces";
import { exploreLink } from "./Explore";
import type { ObjectType } from "./Ontology";

export interface Condition { property?: string | null; part?: string | null; link_type_id?: string | null; query?: string; function?: string; inputs?: Record<string, Scalar>; op: string; value?: unknown; days_from_today?: number | null }
interface Definition { kind: "metric" | "rule"; name: string; title: string; description?: string; object_type_id: string; conditions: Condition[]; aggregate: string; property?: string | null; times?: string | null; group_by?: string | null; group_every?: string | null; year_starts?: number | null; group_bands?: number[]; group_width?: number | null; percentile?: number | null; then_by?: string | null; plus?: string[]; minus?: string[]; over?: string | null; percent?: boolean; severity: "low" | "medium" | "high" }
interface Part { name: string; title: string; value: number | string | null; objects_used: number; left_out: Record<string, number> }
interface Group { group: string | null; value: number | string | null; objects: number }
export interface Result { divided?: number | string | null; over?: Part; own?: number | string | null; parts?: (Part & { role: "plus" | "minus" })[]; value: number | string | null; objects_used: number; left_out: Record<string, number>; warning: string | null; groups?: Group[]; groups_hidden?: number; columns?: Group[]; columns_hidden?: number; cells?: (number | string | null)[][]; objects?: (NodeView & { value: unknown })[] }
export interface Measure extends Definition { id: string; folder_id?: string | null; may_change?: boolean; object_type: string | null; version: number; result: Result | null; problem: string | null; format?: Format }
interface Suggestion { definition: Definition; object_type: string; why: string; result: Result }
interface LinkType { id: string; name: string; source_type_id: string; target_type_id: string; status: string }

const LEFT_OUT: Record<string, string> = { no_value: "with no value", not_a_number: "not a number", not_a_date: "not a date", referenced_only: "only mentioned by other records" };
export const number = (v: unknown) => (typeof v === "number" ? v.toLocaleString(undefined, { maximumFractionDigits: Math.abs(v) < 100 ? 4 : 2 }) : show(v));
export const amount = (v: unknown, percent?: boolean) => (percent && v !== null && Number.isFinite(Number(v)) ? `${(Number(v) * 100).toLocaleString(undefined, { maximumFractionDigits: 2 })}%` : number(v));
export const leftOut = (r: Pick<Part, "left_out">) => Object.entries(r.left_out).map(([k, n]) => `${n} ${LEFT_OUT[k] ?? k}`).join(", ");
const TONE = { low: "", medium: "warn", high: "bad" } as const;

type Shown = { percent?: boolean; format?: Format };

/** The groups of a metric: bars, or a table when they are split again. Periods stay in order, and the latest are shown. */
export function Groups({ r, every, bands, width, all, onPick, ...how }: { r: Result; every?: string | null; bands?: number[]; width?: number | null; all?: boolean; onPick?: (group: string | null) => void } & Shown) {
  const groups = r.groups ?? [], hidden = r.groups_hidden ?? 0;
  const banded = !!bands?.length || !!width, room = all || banded ? groups.length : 8, from = every ? Math.max(0, groups.length - room) : 0;
  const some = groups.slice(from, from + room), more = groups.length - some.length + hidden;
  const pick = every || banded ? undefined : onPick;  // a filter compares with one value, and a month has many days
  const label = (g: Group) => pick ? <button type="button" className="btn sm ghost" title="Show only these" onClick={() => pick(g.group)}>{g.group ?? "No value"}</button> : g.group ?? (every ? "No date" : "No value");
  const value = (v: unknown) => <Value v={v} f={how.format} plain={(x) => amount(x, how.percent)} />;
  const top = Math.max(...groups.map((g) => Math.abs(Number(g.value) || 0)), 0) || 1;
  const dates = groups.some((g) => isDay(g.value));  // a bar has no length for a day
  const rest = more > 0 && <p className="xs muted">{more} {every ? "earlier or without a date" : `more ${more === 1 ? "group" : "groups"}`}</p>;
  if (r.columns) return (
    <div className="stack tight" data-testid="split-table">
      <div className="table-wrap"><table className="data">
        <thead><tr><th />{r.columns.map((c) => <th key={String(c.group)} className="num">{c.group ?? "No value"}</th>)}<th className="num">All</th></tr></thead>
        <tbody>{some.map((g, i) => <tr key={String(g.group)}><td className="small nowrap">{label(g)}</td>{r.cells?.[from + i]?.map((v, k) => <td key={k} className="num">{value(v)}</td>)}<td className="num" style={{ fontWeight: 500 }}>{value(g.value)}</td></tr>)}</tbody>
      </table></div>
      {rest}
      {!!r.columns_hidden && <p className="xs muted">{r.columns_hidden} more {r.columns_hidden === 1 ? "column" : "columns"}, counted in All</p>}
    </div>
  );
  return (
    <div className="stack tight" data-testid="groups">
      <table className="data"><tbody>
        {some.map((g) => (
          <tr key={String(g.group)}>
            <td className="small" style={{ width: "35%" }}>{label(g)}</td>
            {!dates && <td style={{ verticalAlign: "middle" }}><div aria-hidden style={{ height: 8, borderRadius: 4, background: "var(--accent)", width: Number(g.value) ? `${Math.max(2, (Math.abs(Number(g.value)) / top) * 100)}%` : 0 }} /></td>}
            <td className="num" style={{ width: "25%" }}>{value(g.value)}</td>
          </tr>
        ))}
      </tbody></table>
      {rest}
    </div>
  );
}

const fresh = (m: Measure) => `${m.version}:${m.result?.value}:${m.result?.objects_used}:${[m.result?.over, ...(m.result?.parts ?? [])].map((p) => p?.value).join()}`;
const RANGES: [number, string][] = [[30, "30 days"], [90, "90 days"], [365, "1 year"]];

/** How the value was worked out, with every part's own number. */
const Parts = ({ r }: { r: Result }) => !r.over && !r.parts ? null : (
  <p className="small muted" data-testid="parts">
    {number(r.parts ? r.own : r.divided)}{r.parts?.map((p) => ` ${p.role === "minus" ? "−" : "+"} ${p.value === null ? "nothing" : number(p.value)} (${p.title})`)}
    {r.over && `${r.parts ? ", all" : ""} divided by ${number(r.over.value)} (${r.over.title})`}
  </p>
);

function Behind({ ws, m: about, day: first, days, onClose }: { ws: string; m: Measure; day: string | null; days: number; onClose: () => void }) {
  const [day, setDay] = useState(first);
  const state = useApi<Measure>(`/workspaces/${ws}/measures/${about.name}${day ? `?on=${day}` : ""}`, [ws, about.name, day]);
  const formatOf = useFormats(ws, state.data);
  return (
    <Modal title={about.title} onClose={onClose}>
      <div className="stack">
        <Trend ws={ws} name={about.name} title={about.title} days={days} fresh={fresh(about)} percent={about.percent} format={about.format} onPick={setDay} />
        <Async state={state}>{(m) => m.result ? (
          <div className="stack tight" data-testid="behind">
            <div className="row wrap"><h3>{day ? `As known at the end of ${dayName(day)}` : "Now"}: <Value v={m.result.value} f={m.format} plain={(v) => amount(v, m.percent)} /></h3>{day && <button className="btn sm" onClick={() => setDay(null)}>Back to now</button>}</div>
            <Parts r={m.result} />
            {m.times && <p className="small muted">Each value is {m.property} × {m.times} of one object.</p>}
            {!!m.result.groups?.length && <div style={{ maxHeight: 320, overflow: "auto" }}><Groups r={m.result} every={m.group_every} bands={m.group_bands} width={m.group_width} all percent={m.percent} format={m.format} /></div>}
            <p className="small muted">{m.result.objects_used} {m.result.objects_used === 1 ? "object" : "objects"}{m.result.objects_used > (m.result.objects?.length ?? 0) && `, showing the first ${m.result.objects?.length}`}. {day ? "Each opens as it is today." : "Open one to see the file and row each value came from."}{!day && (about.kind === "rule" || about.aggregate === "count") && !about.conditions.some((c) => c.query || c.function) && <> <Link to={exploreLink(ws, { steps: [{ object_type_id: about.object_type_id, conditions: about.conditions }] })}>Explore them</Link></>}</p>
            <div style={{ maxHeight: 320, overflow: "auto" }}><table className="data"><tbody>
              {m.result.objects?.map((o) => <tr key={o.id}><td><Link to={`/w/${ws}/objects/${o.id}`}>{o.title}</Link></td><td className="mono xs">{o.key}</td>{m.property && <td className="num"><Value v={o.value} f={m.times ? undefined : formatOf(m.object_type_id, m.property)} plain={number} /></td>}</tr>)}
            </tbody></table></div>
          </div>
        ) : <p className="small">{m.problem}.</p>}</Async>
      </div>
    </Modal>
  );
}

export const OPS: [string, string][] = [["eq", "is"], ["ne", "is not"], ["gt", "is more than"], ["gte", "is at least"], ["lt", "is less than"], ["lte", "is at most"], ["is_set", "has a value"], ["is_empty", "is empty"], ["near", "is within"], ["inside", "is inside"], ["touches", "touches"], ["like", "looks like"], ["not_like", "does not look like"]];
const AGG: [string, string][] = [["count", "Count them"], ["sum", "Add up"], ["avg", "Average of"], ["min", "Smallest"], ["max", "Largest"], ["median", "Middle value (median) of"], ["percentile", "Percentile of"], ["count_distinct", "Different values of"]];
/** `inputs`: what is filled in for a saved query or a function. One that is left empty keeps the value that the query starts with. */
interface Row { subject: string; part?: string; op: string; value: string; today: boolean; inputs?: Inputs }
const EVERY: [string, string][] = [["hour", "Hour"], ["day", "Day"], ["week", "Week"], ["month", "Month"], ["quarter", "Quarter"], ["year", "Year"], ["", "Value as it is"]];
const MONTHS = Array.from({ length: 12 }, (_, i) => new Date(2026, i, 1).toLocaleDateString(undefined, { month: "long" }));
const QUERY = "query:", CODE = "function:";
/** Something else lists the objects, so there is nothing to compare. */
const byList = (subject: string) => subject.startsWith(QUERY) || subject.startsWith(CODE);

type About = Pick<ObjectType, "id" | "name"> & { properties: { name: string; type?: string | null }[]; links?: { name: string }[]; implementations?: { object_type_id: string }[] };

function Define({ ws, folders, loose, types, links, metrics, onDone, onClose }: { ws: string; folders: Folders; loose: boolean; types: About[]; links: LinkType[]; metrics: Measure[]; onDone: () => void; onClose: () => void }) {
  const [f, setF] = useState({ kind: "metric" as "metric" | "rule", title: "", typeId: types[0]?.id ?? "", aggregate: "count", place: "90", property: "", times: "", groupBy: "", every: "", starts: "1", bands: "", width: "", thenBy: "", over: "", percent: true, severity: "medium" });
  const [rows, setRows] = useState<Row[]>([]);
  const [terms, setTerms] = useState<{ role: "plus" | "minus"; name: string }[]>([]);
  const saved = useApi<{ items: SavedQuery[] }>(`/workspaces/${ws}/sql/saved`, [ws]);
  const queries = (saved.data?.items ?? []).filter((q) => !q.problem);
  const { run, busy } = useAction();
  const type = types.find((t) => t.id === f.typeId);
  const props = type?.properties ?? [];
  const written = useApi<{ items: CodeFunction[] }>(`/workspaces/${ws}/functions`, [ws]);
  const nameOf = (id: string) => types.find((t) => t.id === id)?.name ?? "object";
  // Those that list what this is about. An interface has several types, and one of them is enough.
  const may = (type?.implementations?.map((i) => nameOf(i.object_type_id)) ?? [type?.name ?? ""]).map((n) => `list of ${n} record`.toLowerCase());
  const listers = (written.data?.items ?? []).filter((x) => canAsk(x) && x.inputs.every((i) => isPlain(i) || i.blank && !isList(i)) && may.includes((x.gives ?? "").toLowerCase()));
  const asksOf = (subject: string) => queries.find((q) => QUERY + q.id === subject)?.inputs.map((i) => ({ ...i, blank: i.default !== null })) ?? plainInputs(listers.find((x) => CODE + x.name === subject));
  const touching = type?.links?.map((l) => ({ id: l.name, label: l.name })) ?? links.filter((l) => l.status !== "rejected" && (l.source_type_id === f.typeId || l.target_type_id === f.typeId))
    .map((l) => ({ id: l.id, label: `${nameOf(l.source_type_id === f.typeId ? l.target_type_id : l.source_type_id)} (${l.name})` }));
  const change = (i: number, c: Partial<Row>) => setRows(rows.map((r, j) => (j === i ? { ...r, ...c } : r)));
  const filled = rows.filter((r) => r.subject);
  const isRule = f.kind === "rule";
  const dated = /^(list of )?date/.test(props.find((p) => p.name === f.groupBy)?.type ?? "");
  const timed = /datetime$/.test(props.find((p) => p.name === f.groupBy)?.type ?? "");
  const yearly = f.every === "quarter" || f.every === "year";
  const numeric = /^(list of )?(integer|decimal)/.test(props.find((p) => p.name === f.groupBy)?.type ?? "");
  const bands = numeric ? f.bands.split(/[\s,;]+/).filter(Boolean).map(Number) : [];
  const width = numeric && Number(f.width) > 0 && Number.isFinite(Number(f.width)) ? Number(f.width) : null;
  const place = f.aggregate === "median" ? 50 : f.aggregate === "percentile" ? Number(f.place) : null;
  const wrong = bands.some((n, i) => !Number.isFinite(n) || (i > 0 && n <= bands[i - 1])) || bands.length > 12;
  const placed = place === null || (Number.isInteger(place) && place >= 1 && place <= 99);
  const ofDate = f.aggregate !== "sum" && f.aggregate !== "count_distinct" && f.aggregate !== "count" && /^date/.test(props.find((p) => p.name === f.property)?.type ?? "");  // the result is a day
  const multiplies = !ofDate && ["sum", "avg", "min", "max", "median", "percentile"].includes(f.aggregate);
  // Told by the kind of the property, as one without records has no result to tell it by.
  const isDated = (m: Measure) => !!m.aggregate && ["min", "max", "avg", "percentile"].includes(m.aggregate) && /^date/.test(types.find((t) => t.id === m.object_type_id)?.properties.find((p) => p.name === m.property)?.type ?? "");
  const bases = ofDate ? [] : metrics.filter((m) => !isDated(m) && !m.over && !m.problem && (!f.groupBy || m.object_type_id === f.typeId));
  const name = f.title.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^[^a-z]+|_+$/g, "").slice(0, 60);
  const open = filled.some((r) => asksOf(r.subject).some((i) => (r.inputs?.[i.name]?.value ? isOpen(r.inputs[i.name]) : !i.blank)));
  const ready = !open && name.length >= 2 && f.title.length >= 3 && f.typeId && (isRule ? filled.length > 0 : !wrong && (!numeric || !f.width.trim() || !!width) && placed && (f.aggregate === "count" || f.property));
  const [folder, setFolder] = useState<string | null>(null);
  const save = () => run(() => put(`/workspaces/${ws}/measures${folder ? `?folder_id=${folder}` : ""}`, {
    kind: f.kind, name, title: f.title, object_type_id: f.typeId, severity: f.severity,
    ...(isRule ? {} : { aggregate: place === null ? f.aggregate : "percentile", percentile: place, group_bands: bands, group_width: width, property: f.aggregate === "count" ? null : f.property, times: multiplies ? f.times || null : null, group_by: f.groupBy || null, group_every: f.every || null, year_starts: yearly && f.starts !== "1" ? Number(f.starts) : null, then_by: f.thenBy || null, plus: terms.filter((t) => bases.length && t.name && t.role === "plus").map((t) => t.name), minus: terms.filter((t) => bases.length && t.name && t.role === "minus").map((t) => t.name), over: (bases.length && f.over) || null, percent: !!bases.length && !!f.over && f.percent }),
    conditions: filled.map((r) => byList(r.subject) ? {
      ...(r.subject.startsWith(CODE) ? { function: r.subject.slice(CODE.length) } : { query: r.subject.slice(QUERY.length) }), op: r.op,
      inputs: Object.fromEntries(Object.entries(r.inputs ?? {}).filter(([, v]) => !isOpen(v)).map(([n, v]) => [n, typed(v)])),
    } : ({
      ...(r.subject.startsWith("link:") ? { link_type_id: r.subject.slice(5) } : { property: r.subject, ...(r.part ? { part: r.part } : {}) }), op: r.op,
      ...(r.op.startsWith("is_") ? {} : r.today ? { days_from_today: Number(r.value) || 0 } : { value: r.value }),
    })),
  }), "Saved").then((r) => { if (r) { onDone(); onClose(); } });
  return (
    <Modal title="New metric or rule" onClose={onClose} footer={<><button className="btn" onClick={onClose}>Cancel</button><button className="btn primary" disabled={busy || !ready || (!loose && !folder)} onClick={save}>Save</button></>}>
      <ChooseFolder folders={folders} value={folder} loose={loose} onChange={setFolder} />
      <Field label="What do you want?"><select className="input" value={f.kind} onChange={(e) => setF({ ...f, kind: e.target.value as "metric" | "rule" })}><option value="metric">A number to watch</option><option value="rule">A list of things that need attention</option></select></Field>
      <Field label="Title"><input className="input" placeholder={isRule ? "Overdue invoices" : "Total open amount"} value={f.title} onChange={(e) => setF({ ...f, title: e.target.value })} /></Field>
      <Field label="About which objects?"><select className="input" value={f.typeId} onChange={(e) => { setF({ ...f, typeId: e.target.value, property: "", times: "", groupBy: "", every: "", bands: "", width: "", thenBy: "", over: "" }); setRows([]); setTerms([]); }}>{types.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}</select></Field>
      {!isRule && <div className="row wrap">
        <Field label="Calculation"><select className="input" value={f.aggregate} onChange={(e) => setF({ ...f, aggregate: e.target.value })}>{AGG.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></Field>
        {f.aggregate !== "count" && <Field label="Of this property"><select className="input" value={f.property} onChange={(e) => setF({ ...f, property: e.target.value })}><option value="">Choose…</option>{props.map((p) => <option key={p.name}>{p.name}</option>)}</select></Field>}
        {f.aggregate === "percentile" && <Field label="So many of 100 are at or below"><input className="input" style={{ width: 90 }} inputMode="numeric" value={f.place} onChange={(e) => setF({ ...f, place: e.target.value })} /></Field>}
        {multiplies && <Field label="Times (optional)"><select className="input" value={f.times} onChange={(e) => setF({ ...f, times: e.target.value })}><option value="">Nothing</option>{props.map((p) => <option key={p.name}>{p.name}</option>)}</select></Field>}
        <Field label="Split by (optional)"><select className="input" value={f.groupBy} onChange={(e) => { setF({ ...f, groupBy: e.target.value, every: /^(list of )?date/.test(props.find((p) => p.name === e.target.value)?.type ?? "") ? "month" : "", bands: "", width: "", thenBy: "", over: "" }); setTerms([]); }}><option value="">Do not split</option>{props.filter((p) => !isGroups(p.type)).map((p) => <option key={p.name}>{p.name}</option>)}</select></Field>
        {dated && <Field label="For each"><select className="input" value={f.every} onChange={(e) => setF({ ...f, every: e.target.value })}>{EVERY.filter(([v]) => v !== "hour" || timed).map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></Field>}
        {numeric && <Field label="In bands that start at (optional)"><input className="input" placeholder="0, 30, 60, 90" value={f.bands} onChange={(e) => setF({ ...f, bands: e.target.value, width: "" })} />{wrong && <span className="xs muted">Up to 12 numbers, from low to high, with commas in between</span>}</Field>}
        {numeric && <Field label="Or in steps of (optional)"><input className="input" style={{ width: 90 }} inputMode="decimal" placeholder="50" value={f.width} onChange={(e) => setF({ ...f, width: e.target.value, bands: "" })} />{f.width.trim() !== "" && !width && <span className="xs muted">A number above 0</span>}</Field>}
        {yearly && <Field label="The year starts in"><select className="input" value={f.starts} onChange={(e) => setF({ ...f, starts: e.target.value })}>{MONTHS.map((m, i) => <option key={m} value={i + 1}>{m}</option>)}</select></Field>}
        {f.groupBy && <Field label="Then by (optional)"><select className="input" value={f.thenBy} onChange={(e) => setF({ ...f, thenBy: e.target.value })}><option value="">Nothing</option>{props.filter((p) => p.name !== f.groupBy && !isGroups(p.type)).map((p) => <option key={p.name}>{p.name}</option>)}</select></Field>}
      </div>}
      {!isRule && bases.length > 0 && <div className="field stack tight"><span>Add or take away other metrics (optional)</span>
        {terms.map((t, i) => (
          <div key={i} className="row wrap">
            <select className="input" style={{ width: 120 }} aria-label="Add or take away" value={t.role} onChange={(e) => setTerms(terms.map((x, j) => (j === i ? { ...x, role: e.target.value as "plus" | "minus" } : x)))}><option value="plus">Add</option><option value="minus">Take away</option></select>
            <select className="input" style={{ width: 220 }} aria-label="Metric" value={t.name} onChange={(e) => setTerms(terms.map((x, j) => (j === i ? { ...x, name: e.target.value } : x)))}><option value="">Choose…</option>{bases.filter((m) => m.name === t.name || !terms.some((x) => x.name === m.name)).map((m) => <option key={m.name} value={m.name}>{m.title}</option>)}</select>
            <button type="button" className="btn sm ghost icon" aria-label="Remove this metric" onClick={() => setTerms(terms.filter((_, j) => j !== i))}><Trash2 size={13} /></button>
          </div>
        ))}
        {terms.length < Math.min(5, bases.length) && <button type="button" className="btn sm" style={{ alignSelf: "flex-start" }} onClick={() => setTerms([...terms, { role: "minus", name: "" }])}><Plus size={13} /> Add a metric</button>}
      </div>}
      {!isRule && bases.length > 0 && <div className="row wrap">
        <Field label={terms.length ? "Then divide by a metric (optional)" : "Divide by another metric (optional)"}><select className="input" value={f.over} onChange={(e) => setF({ ...f, over: e.target.value })}><option value="">Do not divide</option>{bases.map((m) => <option key={m.name} value={m.name}>{m.title}</option>)}</select></Field>
        {f.over && <label className="check small"><input type="checkbox" checked={f.percent} onChange={(e) => setF({ ...f, percent: e.target.checked })} /> Show as a percentage</label>}
      </div>}
      {isRule && <Field label="How serious is it?"><select className="input" value={f.severity} onChange={(e) => setF({ ...f, severity: e.target.value })}><option value="low">Low</option><option value="medium">Medium</option><option value="high">High</option></select></Field>}
      <div className="field stack tight"><span>{isRule ? "When all of these are true" : "Only include objects where (optional)"}</span>
        {rows.map((r, i) => (
          <div key={i} className="row wrap">
            <select className="input" style={{ width: 170 }} aria-label="Condition on" value={r.subject} onChange={(e) => {
              const to = e.target.value, asks = asksOf(to);
              change(i, { subject: to, part: "", inputs: Object.fromEntries(asks.map((x) => [x.name, { type: x.type, value: "" }])), ...(byList(to) ? { op: "in", today: false } : to.startsWith("link:") ? { op: "is_empty", today: false } : byList(r.subject) ? { op: "eq" } : {}) });
            }}>
              <option value="">Choose…</option>
              <optgroup label="Property">{props.map((p) => <option key={p.name} value={p.name}>{p.name}</option>)}</optgroup>
              {touching.length > 0 && <optgroup label="Number of links">{touching.map((l) => <option key={l.id} value={`link:${l.id}`}>{l.label}</option>)}</optgroup>}
              {queries.length > 0 && <optgroup label="Listed by a saved query">{queries.map((q) => <option key={q.id} value={QUERY + q.id}>{q.name}</option>)}</optgroup>}
              {listers.length > 0 && <optgroup label="Listed by a function">{listers.map((x) => <option key={x.name} value={CODE + x.name}>{x.name}</option>)}</optgroup>}
            </select>
            <PartOf kind={props.find((p) => p.name === r.subject)?.type} value={r.part ?? ""} onChange={(part) => change(i, { part })} />
            <select className="input" style={{ width: 130 }} aria-label="Comparison" value={r.op} onChange={(e) => change(i, { op: e.target.value, ...(PLACEHOLDER[e.target.value] && r.today ? { today: false, value: "" } : {}) })}>{byList(r.subject) ? <><option value="in">lists it</option><option value="not_in">does not list it</option></> : OPS.filter(([v]) => !r.subject.startsWith("link:") || !PLACEHOLDER[v]).map(([v, l]) => <option key={v} value={v}>{r.subject.startsWith("link:") && v === "is_empty" ? "is none" : r.subject.startsWith("link:") && v === "is_set" ? "is one or more" : l}</option>)}</select>
            {!r.op.startsWith("is_") && !byList(r.subject) && <>
              <input className="input" style={{ width: PLACEHOLDER[r.op] ? 210 : 90 }} placeholder={PLACEHOLDER[r.op]} aria-label={r.today ? "Days from today" : "Value"} inputMode={r.today ? "numeric" : undefined} value={r.value} onChange={(e) => change(i, { value: e.target.value })} />
              {!r.subject.startsWith("link:") && !PLACEHOLDER[r.op] && <label className="check xs"><input type="checkbox" checked={r.today} onChange={(e) => change(i, { today: e.target.checked, value: e.target.checked ? "0" : "" })} /> days from today</label>}
              {r.op.endsWith("like") && <span className="xs muted">{SHAPE}</span>}
            </>}
            <button type="button" className="btn sm ghost icon" aria-label="Remove this condition" onClick={() => setRows(rows.filter((_, j) => j !== i))}><Trash2 size={13} /></button>
            {asksOf(r.subject).length > 0 && <InputFields names={asksOf(r.subject).map((x) => x.name)} inputs={r.inputs ?? {}} saved={asksOf(r.subject)} mark={r.subject.startsWith(CODE) ? "" : ":"} onChange={(inputs) => change(i, { inputs })} />}
          </div>
        ))}
        {rows.some((r) => r.subject.startsWith(QUERY)) && <span className="small muted">The query has to list objects by their _id. It answers only for today, so there is no past to show.</span>}
        {rows.some((r) => r.subject.startsWith(CODE)) && <span className="small muted">The function is asked again each time, for today only, so there is no past to show.</span>}
        <button type="button" className="btn sm" style={{ alignSelf: "flex-start" }} onClick={() => setRows([...rows, { subject: "", op: "eq", value: "", today: false }])}><Plus size={13} /> Add a condition</button>
      </div>
    </Modal>
  );
}

export function Measures() {
  const { ws = "" } = useParams();
  const { workspaces } = useSession();
  const own = workspaces.find((w) => w.id === ws), role = own?.role ?? "viewer";
  const canEdit = role !== "viewer";
  const folders = useFolders(ws, own?.limited), adds = canEdit || folders.items.some((f) => f.may_change); // the team of a folder defines them in it
  const state = useApi<{ items: Measure[] }>(`/workspaces/${ws}/measures`, [ws]);
  const ideas = useApi<{ items: Suggestion[] }>(canEdit ? `/workspaces/${ws}/measures/suggestions` : null, [ws, canEdit]);
  const onto = useApi<{ object_types: ObjectType[]; interfaces: Interface[]; link_types: LinkType[] }>(`/workspaces/${ws}/ontology`, [ws]);
  const [defining, setDefining] = useState(false);
  const [behind, setBehind] = useState<{ m: Measure; day: string | null } | null>(null);
  const [days, setDays] = useState(30);
  const { run, busy } = useAction();
  const reload = () => { state.reload(); folders.reload(); ideas.reload(); onto.reload(); };
  useOnEvents(reload, 3000);
  const types = (onto.data?.object_types ?? []).filter((t) => t.status !== "rejected");
  const about: About[] = [...types.map((t) => ({ ...t, properties: [...t.properties, ...t.formulas.filter((f) => !f.problem)] })), ...(onto.data?.interfaces ?? []).filter((i) => !i.problem)];
  const place = (m: Measure) => m.folder_id !== undefined && <Place name={m.title} at={m.folder_id} folders={folders} canEdit={canEdit} fixed={!!draftOf(ws)}
    onMove={(to) => run(() => post(`/workspaces/${ws}/folders/measures`, { name: m.name, folder_id: to }), `${m.title} moved`).then(reload)} />;
  const remove = (m: Measure) => m.may_change && <button className="btn sm ghost icon" aria-label={`Delete ${m.title}`} disabled={busy} onClick={() => run(() => del(`/workspaces/${ws}/measures/${m.name}`), "Deleted").then((r) => { if (r) reload(); })}><Trash2 size={13} /></button>;
  return (
    <>
      <PageHead title="Metrics and rules" sub="Numbers to watch and lists that need attention. Each one leads back to its objects, and from there to the source rows. People, the ask box and AI agents all get the same number."
        actions={adds && types.length > 0 && <>{canEdit && <DraftButton ws={ws} />}<button className="btn primary" onClick={() => setDefining(true)}><Plus /> New metric or rule</button></>} />
      <Async state={state}>{(d) => {
        const metrics = d.items.filter((m) => m.kind === "metric"), rules = d.items.filter((m) => m.kind === "rule");
        return (
          <div className="stack loose">
            {d.items.length === 0 && <div className="panel"><Empty title="No metrics or rules yet"><p>{types.length ? "Pick one of the ideas below, or define your own." : "Upload files first. DataGram then suggests metrics from your columns."}</p></Empty></div>}
            {d.items.length > 0 && <label className="row small"><span>Show the past</span><select className="input" style={{ width: 120 }} value={days} onChange={(e) => setDays(Number(e.target.value))}>{RANGES.map(([n, l]) => <option key={n} value={n}>{l}</option>)}</select></label>}
            {metrics.length > 0 && <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(300px, 1fr))", gap: 16 }}>
              {metrics.map((m) => (
                <section key={m.id} className="panel" aria-label={m.title} data-testid="metric">
                  <div className="panel-head"><h3>{m.title}</h3>{remove(m)}</div>
                  <div className="panel-body stack tight">
                    {m.result ? <>
                      <div style={{ fontSize: 28, fontWeight: 600 }}><Value v={m.result.value} f={m.format} plain={(v) => amount(v, m.percent)} /></div>
                      <Parts r={m.result} />
                      {m.times && <p className="small muted">Each value is {m.property} × {m.times}</p>}
                      <Trend ws={ws} name={m.name} title={m.title} days={days} fresh={fresh(m)} percent={m.percent} format={m.format} onPick={(day) => setBehind({ m, day })} />
                      <div className="row wrap small"><button className="btn sm" onClick={() => setBehind({ m, day: null })}>From {m.result.objects_used} {m.result.objects_used === 1 ? "object" : "objects"}</button><TypeChip name={m.object_type} /></div>
                      {[...(m.result.parts ?? []), ...(m.result.over ? [m.result.over] : [])].filter(leftOut).map((p) => <p key={p.name} className="xs muted">Left out of {p.title}: {leftOut(p)}</p>)}
                      {leftOut(m.result) && <p className="xs muted">Left out: {leftOut(m.result)}</p>}
                      {m.result.warning && <p className="small" style={{ color: "var(--warn)" }}>{m.result.warning}.</p>}
                      {!!m.result.groups?.length && <Groups r={m.result} every={m.group_every} bands={m.group_bands} width={m.group_width} percent={m.percent} format={m.format} />}
                    </> : <p className="small" style={{ color: "var(--warn)" }}>{m.problem}.</p>}
                    <div className="small">{place(m)}</div>
                  </div>
                </section>
              ))}
            </div>}
            {rules.length > 0 && <div className="panel"><div className="panel-head"><h2>Rules</h2></div>
              <div className="table-wrap"><table className="data" data-testid="rules">
                <thead><tr><th>Rule</th><th>About</th><th>Seriousness</th><th>Needs attention</th><th /></tr></thead>
                <tbody>{rules.map((m) => (
                  <tr key={m.id}><td style={{ fontWeight: 500 }}>{m.title}</td><td><TypeChip name={m.object_type} /></td><td><Badge tone={TONE[m.severity]}>{m.severity}</Badge></td>
                    <td>{m.result ? (m.result.value ? <button className="btn sm" onClick={() => setBehind({ m, day: null })}>{number(m.result.value)} to look at</button> : <span className="row"><Badge tone="ok">None</Badge><button className="btn sm ghost" aria-label={`See the past of ${m.title}`} onClick={() => setBehind({ m, day: null })}>See the past</button></span>) : <span className="small">{m.problem}.</span>}</td>
                    <td className="small"><span className="row wrap">{place(m)}{remove(m)}</span></td></tr>
                ))}</tbody>
              </table></div></div>}
            {role === "owner" && <AutomationsPanel ws={ws} rules={rules} interfaces={onto.data?.interfaces ?? []} />}
            {ideas.data && ideas.data.items.length > 0 && <div className="panel">
              <div className="panel-head"><div><h2 className="row"><Sparkles size={15} aria-hidden /> Ideas from your data</h2><p className="small muted">Worked out from your columns and links. No AI model is called and nothing is saved until you add it.</p></div></div>
              <div className="table-wrap"><table className="data" data-testid="ideas"><thead><tr><th>Idea</th><th>Today</th><th>Why</th><th /></tr></thead><tbody>
                {ideas.data.items.map((s) => (
                  <tr key={s.definition.name}><td style={{ fontWeight: 500 }}>{s.definition.title}</td><td>{s.definition.group_by ? `${s.result.groups?.length ?? 0} groups` : number(s.result.value)}</td><td className="small muted">{s.why}</td>
                    <td><button className="btn sm" aria-label={`Add ${s.definition.title}`} disabled={busy} onClick={() => run(() => put(`/workspaces/${ws}/measures`, s.definition), "Added").then((r) => { if (r) reload(); })}><Plus size={13} /> Add</button></td></tr>
                ))}
              </tbody></table></div></div>}
          </div>
        );
      }}</Async>
      {defining && <Define ws={ws} folders={folders} loose={canEdit} types={about} links={onto.data?.link_types ?? []} metrics={(state.data?.items ?? []).filter((m) => m.kind === "metric")} onDone={reload} onClose={() => setDefining(false)} />}
      {behind && <Behind ws={ws} m={behind.m} day={behind.day} days={days} onClose={() => setBehind(null)} />}
    </>
  );
}
