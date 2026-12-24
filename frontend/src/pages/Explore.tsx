import { Fragment, useEffect, useState, type FormEvent } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import { ArrowDown, ArrowRight, ArrowUp, Download, Plus, Save, X } from "lucide-react";
import { post, put } from "../api";
import type { ActionType } from "../components/actions";
import type { Interface } from "../components/interfaces";
import { MAX_MANY, RunOnMany, runsOnMany } from "../components/many";
import { PageHead } from "../components/Shell";
import { Async, Empty, Field, Modal, TypeChip, useAction, useApi, useToast } from "../components/ui";
import { num, show } from "../format";
import { useOnEvents, useSession } from "../state";
import { OPS, leftOut, number, type Condition } from "./Measures";
import type { ObjectType } from "./Ontology";

export interface Step { object_type_id: string; link?: string | null; conditions: Condition[] }
export interface Exploration { steps: Step[]; columns?: string[] | null; charts?: string[] | null; sort?: string | null; descending?: boolean; page?: number }
interface Bar { label: unknown; to?: unknown; count: number; only: { op: string; value: unknown }[] }
interface Chart { property: string; kind: "text" | "number" | "date"; bars: Bar[]; more: number; without: number; sum?: unknown; avg?: unknown; min?: unknown; max?: unknown; warning?: string }
interface Found {
  type: { id: string; name: string }; total: number; left_out: Record<string, number>; steps: { type: string; total: number }[];
  properties: { name: string; type: string | null; formula: boolean }[]; columns: string[]; columns_left_out: number; charts: Chart[];
  links: { link: string; name: string; type_id: string; type: string; count: number | null }[]; objects: { id: string; title: string; type_id: string; values: unknown[] }[];
}

const SIZE = 25, MAX_STEPS = 4, MAX_CONDITIONS = 20, MAX_COLUMNS = 20, MAX_CHARTS = 8;
/** What is explored stays after the # of the address, so a link can be shared and the values never reach a server log. */
export const exploreLink = (ws: string, x: Exploration) => `/w/${ws}/explore#${encodeURIComponent(JSON.stringify(x))}`;

function fromHash(hash: string): Exploration | null {
  try {
    const x = JSON.parse(decodeURIComponent(hash.slice(1))) as Exploration;
    return Array.isArray(x.steps) && x.steps.length > 0 && x.steps.every((s) => typeof s.object_type_id === "string" && Array.isArray(s.conditions)) ? x : null;
  } catch { return null; }
}

const said = (c: Condition) => {
  const op = OPS.find(([v]) => v === c.op)?.[1] ?? c.op.replace("_", " ");
  const value = c.days_from_today != null ? (c.days_from_today === 0 ? "today" : `today ${c.days_from_today > 0 ? "+" : "−"} ${Math.abs(c.days_from_today)} days`) : Array.isArray(c.value) ? c.value.map(show).join(", ") : c.value == null ? "" : number(c.value);
  return `${c.property ?? "links"} ${op} ${value}`.trim();
};

function ChartCard({ c, total, onPick, onDrop }: { c: Chart; total: number; onPick: (only: Condition[]) => void; onDrop: () => void }) {
  const top = Math.max(...c.bars.map((b) => b.count), 1);
  const label = (b: Bar) => (b.to !== undefined ? `${number(b.label)} to ${number(b.to)}` : c.kind === "number" ? number(b.label) : show(b.label));
  return (
    <section className="panel" aria-label={c.property} data-testid="chart">
      <div className="panel-head"><h3>{c.property}</h3><button className="btn sm ghost icon" aria-label={`Remove the chart of ${c.property}`} onClick={onDrop}><X size={13} /></button></div>
      <div className="panel-body stack tight">
        {c.kind === "number" && <dl className="explore-sums">{([["Total", c.sum], ["Average", c.avg], ["Smallest", c.min], ["Largest", c.max]] as const).map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{number(v)}</dd></div>)}</dl>}
        {c.warning && <p className="xs" style={{ color: "var(--warn)" }}>{c.warning}.</p>}
        <div>{c.bars.map((b) => (
          <button key={String(b.label)} type="button" className="explore-bar" disabled={b.count === 0} title={`Show only these ${b.count}`} aria-label={`${label(b)}: ${b.count}. Show only these`} onClick={() => onPick(b.only.map((o) => ({ property: c.property, ...o })))}>
            <span className="truncate">{label(b)}</span>
            <span aria-hidden className="track"><i style={{ width: `${(b.count / top) * 100}%`, minWidth: b.count ? 2 : 0 }} /></span>
            <span className="n">{num(b.count)}</span>
          </button>
        ))}</div>
        {(c.more > 0 || c.without > 0) && <p className="xs muted row wrap">
          {c.more > 0 && <span>{num(c.more)} more {c.kind === "date" ? "years" : "values"}</span>}
          {c.without > 0 && <button type="button" className="btn sm ghost" onClick={() => onPick([{ property: c.property, op: "is_empty" }])}>{c.without === total ? "All" : num(c.without)} without a value</button>}
        </p>}
      </div>
    </section>
  );
}

function AddFilter({ properties, onAdd }: { properties: Found["properties"]; onAdd: (c: Condition) => void }) {
  const [c, setC] = useState({ property: "", op: "eq", value: "" });
  const bare = c.op.startsWith("is_"), typed = c.value.trim();
  const isNumber = ["integer", "decimal", "number", "currency"].includes(properties.find((p) => p.name === c.property)?.type ?? "");
  const add = (e: FormEvent) => {
    e.preventDefault();
    onAdd({ property: c.property, op: c.op, ...(bare ? {} : { value: isNumber && /^-?\d{1,15}(\.\d+)?$/.test(typed) ? Number(typed) : typed }) });
    setC({ ...c, value: "" });
  };
  return (
    <form className="row wrap" onSubmit={add} aria-label="Add a filter">
      <select className="input" style={{ width: 170 }} aria-label="Property" value={c.property} onChange={(e) => setC({ ...c, property: e.target.value })}><option value="">Filter by…</option>{properties.map((p) => <option key={p.name}>{p.name}</option>)}</select>
      {c.property && <>
        <select className="input" style={{ width: 130 }} aria-label="Comparison" value={c.op} onChange={(e) => setC({ ...c, op: e.target.value })}>{OPS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select>
        {!bare && <input className="input" style={{ width: 140 }} aria-label="Value" autoFocus value={c.value} onChange={(e) => setC({ ...c, value: e.target.value })} />}
        <button className="btn sm" disabled={!bare && !c.value.trim()}><Plus size={13} /> Add</button>
      </>}
    </form>
  );
}

function SaveIt({ ws, step, onClose }: { ws: string; step: Step; onClose: () => void }) {
  const [f, setF] = useState({ title: "", kind: "metric" });
  const { run, busy } = useAction();
  const nav = useNavigate();
  const name = f.title.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^[^a-z]+|_+$/g, "").slice(0, 60);
  const save = () => run(() => put<{ proposed?: boolean }>(`/workspaces/${ws}/measures`, { kind: f.kind, name, title: f.title.trim(), object_type_id: step.object_type_id, conditions: step.conditions }), "Saved")
    .then((r) => { if (r) { onClose(); if (!r.proposed) nav(`/w/${ws}/measures`); } });
  return (
    <Modal title="Save these" onClose={onClose} footer={<><button className="btn" onClick={onClose}>Cancel</button><button className="btn primary" disabled={busy || name.length < 2 || f.title.trim().length < 3} onClick={save}>Save</button></>}>
      <Field label="Title"><input className="input" autoFocus placeholder="Large open invoices" value={f.title} onChange={(e) => setF({ ...f, title: e.target.value })} /></Field>
      <Field label="As"><select className="input" value={f.kind} onChange={(e) => setF({ ...f, kind: e.target.value })}><option value="metric">A number to watch: how many there are</option>{step.conditions.length > 0 && <option value="rule">A list of things that need attention</option>}</select></Field>
      {step.conditions.length > 0 && <p className="small">With these filters: {step.conditions.map(said).join(", ")}.</p>}
      <p className="small muted">The filters are saved, not today's objects. New objects that fit are added by themselves. A dashboard can show it as a number or a list. A saved one with the same title is replaced.</p>
    </Modal>
  );
}

export function Explore() {
  const { ws = "" } = useParams();
  const { workspaces } = useSession();
  const role = workspaces.find((w) => w.id === ws)?.role ?? "viewer", canEdit = role !== "viewer";
  const { hash } = useLocation();
  const nav = useNavigate();
  const { run, busy } = useAction();
  const toast = useToast();
  const [saving, setSaving] = useState<Step | null>(null);
  const onto = useApi<{ object_types: ObjectType[]; interfaces: Interface[] }>(`/workspaces/${ws}/ontology`, [ws]);
  const types = (onto.data?.object_types ?? []).filter((t) => t.status !== "rejected");
  const biggest = [...types].sort((a, b) => b.object_count - a.object_count)[0];
  const x: Exploration | null = fromHash(hash) ?? (biggest ? { steps: [{ object_type_id: biggest.id, conditions: [] }] } : null);
  const body = x && JSON.stringify({ ...x, size: SIZE });
  const state = useApi<Found>(body ? `/workspaces/${ws}/explore` : null, [ws], body ?? undefined);
  useOnEvents(state.reload, 5000);
  // While the answer to a new question loads, the old one stays on the page. Its charts, links and columns must not be put into the new question.
  const [answered, setAnswered] = useState<string | null>(null);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => { if (state.data) setAnswered(body); }, [state.data]);
  const old = answered !== body;
  const move = (c: Partial<Exploration>) => x && nav(exploreLink(ws, { ...x, page: 0, ...c }));
  const go = (c: Partial<Exploration>) => !old && move(c);
  // Columns, charts and the order belong to one type.
  const start = (steps: Step[]) => ({ steps, columns: null, charts: null, sort: null, descending: false });
  const last = x?.steps[x.steps.length - 1];
  const add = (cs: Condition[]) => {
    if (!x || !last) return;
    const conditions = [...last.conditions, ...cs.filter((c) => !last.conditions.some((o) => JSON.stringify(o) === JSON.stringify(c)))];
    if (conditions.length > MAX_CONDITIONS) toast(`That would be more than ${MAX_CONDITIONS} filters. Remove one first.`, true);
    else move({ steps: [...x.steps.slice(0, -1), { ...last, conditions }] });
  };
  const offered = useApi<{ items: ActionType[] }>(canEdit ? `/workspaces/${ws}/action-types` : null, [ws]);
  const actions = (offered.data?.items ?? []).filter((a) => runsOnMany(a, last?.object_type_id ?? "", role));
  const [acting, setActing] = useState<{ action: ActionType; explored: Exploration } | null>(null);
  const nameOf = (id: string) => types.find((t) => t.id === id)?.name ?? onto.data?.interfaces.find((i) => i.id === id)?.name ?? "Objects";
  const download = () => run(async () => {
    const text = await post<string>(`/workspaces/${ws}/explore/export.csv`, { ...x, size: SIZE });
    const url = URL.createObjectURL(new Blob(["\ufeff", String(text)], { type: "text/csv" }));  // the mark tells Excel that it is UTF-8
    const a = Object.assign(document.createElement("a"), { href: url, download: `${nameOf(last?.object_type_id ?? "")}.csv` });
    a.click();
    URL.revokeObjectURL(url);
    return true;
  });
  return (
    <>
      <PageHead title="Explore" sub="Choose a kind of object, click a bar to narrow it down, and go on to what is linked. The address keeps your place, so you can share it. Everyone sees only what they may see."
        actions={state.data && x && last && <>
          {actions.length > 0 && state.data.total > 0 && <select className="input" style={{ width: 190 }} aria-label="Run an action on all of them" value="" disabled={old || state.data.total > MAX_MANY} title={state.data.total > MAX_MANY ? `One action can change ${MAX_MANY} objects at a time. Add a filter first.` : undefined}
            onChange={(e) => { const action = actions.find((a) => a.id === e.target.value); if (action) setActing({ action, explored: { steps: x.steps } }); }}><option value="">Run an action…</option>{actions.map((a) => <option key={a.id} value={a.id}>{a.title}</option>)}</select>}
          <button className="btn" disabled={busy || !state.data.total} onClick={download}><Download /> Export CSV</button>
          {canEdit && x.steps.length === 1 && <button className="btn primary" disabled={old} onClick={() => setSaving(last)}><Save /> Save</button>}
        </>} />
      {!onto.data && !x && <Async state={onto}>{() => null}</Async>}
      {onto.data && !x && <div className="panel"><Empty title="Nothing to explore yet"><p>Upload files first.</p></Empty></div>}
      {x && last && <div className="stack loose">
        <section className="panel" aria-label="What is shown"><div className="panel-body stack tight">
          {x.steps.map((s, i) => (
            <div key={i} className="row wrap" data-testid="step">
              {i === 0 ? <select className="input" style={{ width: 200 }} aria-label="Kind of object" value={s.object_type_id} onChange={(e) => move(start([{ object_type_id: e.target.value, conditions: [] }]))}>
                {types.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
                {!!onto.data?.interfaces.filter((f) => !f.problem).length && <optgroup label="Interfaces">{onto.data.interfaces.filter((f) => !f.problem).map((f) => <option key={f.id} value={f.id}>{f.name}</option>)}</optgroup>}
              </select> : <span className="row"><ArrowRight size={14} aria-hidden /> linked <TypeChip name={nameOf(s.object_type_id)} /></span>}
              {s.conditions.map((c, j) => <button key={j} type="button" className="btn sm" title="Remove this filter" aria-label={`Remove the filter ${said(c)}`} onClick={() => move({ steps: x.steps.map((o, k) => (k === i ? { ...o, conditions: o.conditions.filter((_, n) => n !== j) } : o)) })}>{said(c)} <X size={12} /></button>)}
              {state.data?.steps[i] && !state.loading && <span className="small muted">{num(state.data.steps[i].total)} {state.data.steps[i].total === 1 ? "object" : "objects"}</span>}
              {i < x.steps.length - 1 && <button type="button" className="btn sm ghost" onClick={() => move(start(x.steps.slice(0, i + 1)))}>Back to here</button>}
            </div>
          ))}
          {state.data?.type.id === last.object_type_id && last.conditions.length < MAX_CONDITIONS && <AddFilter key={last.object_type_id} properties={state.data.properties} onAdd={(c) => add([c])} />}
        </div></section>
        <Async state={state}>{(d) => (
          <div className="stack loose" aria-busy={state.loading} style={old ? { opacity: 0.6 } : undefined}>
            {d.links.length > 0 && x.steps.length < MAX_STEPS && <div className="row wrap"><span className="small muted">Go to what is linked</span>
              {d.links.map((l) => <button key={l.link} type="button" className="btn sm" disabled={l.count === 0} onClick={() => go(start([...x.steps, { object_type_id: l.type_id, link: l.link, conditions: [] }]))}>{l.type}{d.links.filter((o) => o.type_id === l.type_id).length > 1 && ` (${l.name})`}{l.count !== null && ` ${num(l.count)}`} <ArrowRight size={12} /></button>)}</div>}
            {d.total === 0 ? <div className="panel"><Empty title="Nothing fits"><p>Remove a filter to see more.{leftOut(d) && ` Left out: ${leftOut(d)}.`}</p></Empty></div> : <>
              <div className="tiles">{d.charts.map((c) => <ChartCard key={c.property} c={c} total={d.total} onPick={(cs) => !old && add(cs)} onDrop={() => go({ charts: d.charts.map((o) => o.property).filter((p) => p !== c.property), page: x.page })} />)}</div>
              {d.charts.length < MAX_CHARTS && <select className="input" style={{ width: 200 }} aria-label="Add a chart" value="" onChange={(e) => go({ charts: [...d.charts.map((c) => c.property), e.target.value], page: x.page })}><option value="">Add a chart of…</option>{d.properties.filter((p) => !d.charts.some((c) => c.property === p.name)).map((p) => <option key={p.name}>{p.name}</option>)}</select>}
              <section className="panel" aria-label="Objects">
                <div className="panel-head"><h2>{num(d.total)} {d.total === 1 ? "object" : "objects"}</h2>
                  {d.columns.length < MAX_COLUMNS && <select className="input" style={{ width: 170 }} aria-label="Add a column" value="" onChange={(e) => go({ columns: [...d.columns, e.target.value], page: x.page })}><option value="">Add a column…</option>{d.properties.filter((p) => !d.columns.includes(p.name)).map((p) => <option key={p.name}>{p.name}</option>)}</select>}</div>
                <div className="table-wrap"><table className="data" data-testid="objects">
                  <thead><tr><th>Name</th>{d.columns.map((c, i) => <th key={c} className={d.objects.some((o) => typeof o.values[i] === "number") ? "num" : ""} aria-sort={x.sort === c ? (x.descending ? "descending" : "ascending") : undefined}><span className="explore-head">
                    <button type="button" className="btn sm ghost" title={`Order by ${c}`} onClick={() => go({ sort: c, descending: x.sort === c && !x.descending })}>{c}{x.sort === c && (x.descending ? <ArrowDown size={12} /> : <ArrowUp size={12} />)}</button>
                    <button type="button" className="btn sm ghost icon" aria-label={`Remove the column ${c}`} onClick={() => go({ columns: d.columns.filter((o) => o !== c), page: x.page })}><X size={11} /></button></span></th>)}</tr></thead>
                  <tbody>{d.objects.map((o) => <tr key={o.id}><td style={{ fontWeight: 500, minWidth: 110 }}><Link to={`/w/${ws}/objects/${o.id}`}>{o.title}</Link></td>{o.values.map((v, i) => <Fragment key={d.columns[i]}><td className={typeof v === "number" ? "num" : ""}>{typeof v === "number" ? number(v) : show(v)}</td></Fragment>)}</tr>)}</tbody>
                </table></div>
                {(d.total > SIZE || leftOut(d) || d.columns_left_out > 0) && <div className="panel-body row wrap small">
                  {d.total > SIZE && <><button className="btn sm" disabled={!x.page} onClick={() => go({ page: (x.page ?? 0) - 1 })}>Previous</button><span>{num((x.page ?? 0) * SIZE + 1)} to {num(Math.min(d.total, ((x.page ?? 0) + 1) * SIZE))} of {num(d.total)}</span><button className="btn sm" disabled={((x.page ?? 0) + 1) * SIZE >= d.total} onClick={() => go({ page: (x.page ?? 0) + 1 })}>Next</button></>}
                  {leftOut(d) && <span className="muted">Left out: {leftOut(d)}.</span>}
                  {d.columns_left_out > 0 && <span className="muted">{d.columns_left_out} {d.columns_left_out === 1 ? "column is" : "columns are"} hidden from you or no longer there.</span>}
                </div>}
              </section>
            </>}
          </div>
        )}</Async>
      </div>}
      {acting && <RunOnMany ws={ws} action={acting.action} explored={acting.explored} onDone={state.reload} onClose={() => setActing(null)} />}
      {saving && <SaveIt ws={ws} step={saving} onClose={() => setSaving(null)} />}
    </>
  );
}
