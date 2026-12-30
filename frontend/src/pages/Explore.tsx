import { Fragment, useState, type FormEvent } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import { ArrowDown, ArrowLeftRight, ArrowRight, ArrowUp, Columns2, Database, Download, FolderOpen, Plus, Save, Trash2, X } from "lucide-react";
import { del, draftOf, post, put } from "../api";
import type { ActionType } from "../components/actions";
import { PartOf, isGroups } from "../components/groups";
import type { Interface } from "../components/interfaces";
import { MAX_MANY, RunOnMany, runsOnMany } from "../components/many";
import { PlaceMap } from "../components/placemap";
import { PageHead } from "../components/Shell";
import { Async, Empty, Field, Modal, TypeChip, useAction, useApi, useToast } from "../components/ui";
import { PLACEHOLDER, SHAPE, folded, num, saveCsv, show, stamp } from "../format";
import { useOnEvents, useSession } from "../state";
import { Value, formatted, useFormats, type Format } from "../values";
import { OPS, leftOut, number, type Condition } from "./Measures";
import type { ObjectType } from "./Ontology";

export interface Step { object_type_id: string; link?: string | null; conditions: Condition[]; details?: Condition[]; back?: boolean }
type Keep = "both" | "here" | "there" | "either";
export interface Exploration { steps: Step[]; against?: Step[] | null; keep?: Keep | null; columns?: string[] | null; charts?: string[] | null; sort?: string | null; descending?: boolean; page?: number }
interface Bar { label: unknown; to?: unknown; count: number; other?: number; only: { op: string; value: unknown }[] }
interface Sums { sum?: unknown; avg?: unknown; min?: unknown; max?: unknown }
interface Chart extends Sums { property: string; kind: "text" | "number" | "date" | "place" | "area"; bars: Bar[]; more: number; without: number; warning?: string; other?: Sums & { without: number } }
interface Found {
  type: { id: string; name: string }; total: number; left_out: Record<string, number>; steps: { type: string; total: number; through?: { name: string; type: string; properties: Found["properties"] } | null }[]; against: { total: number; both: number; here: number; there: number; left_out: Record<string, number> } | null;
  properties: { name: string; type: string | null; formula: boolean }[]; columns: string[]; columns_left_out: number; charts: Chart[];
  links: { link: string; name: string; type_id: string; type: string; count: number | null; through?: string; back?: boolean }[]; objects: { id: string; title: string; type_id: string; values: unknown[] }[];
}

/** The records that CashFlow keeps as evidence are the most numerous, and the least worth starting with. */
const EVIDENCE = "SourceRecord";
const SIZE = 25, MAX_STEPS = 4, MAX_CONDITIONS = 20, MAX_COLUMNS = 20, MAX_CHARTS = 8;
/** What is explored stays after the # of the address, so a link can be shared and the values never reach a server log. */
export const exploreLink = (ws: string, x: Exploration) => `/w/${ws}/explore#${encodeURIComponent(JSON.stringify(x))}`;

function fromHash(hash: string): Exploration | null {
  try {
    const x = JSON.parse(decodeURIComponent(hash.slice(1))) as Exploration;
    return Array.isArray(x.steps) && x.steps.length > 0 && [...x.steps, ...(x.against ?? [])].every((s) => typeof s.object_type_id === "string" && Array.isArray(s.conditions)) ? x : null;
  } catch { return null; }
}

const said = (c: Condition) => {
  const op = OPS.find(([v]) => v === c.op)?.[1] ?? c.op.replace("_", " ");
  const value = c.days_from_today != null ? (c.days_from_today === 0 ? "today" : `today ${c.days_from_today > 0 ? "+" : "−"} ${Math.abs(c.days_from_today)} days`) : Array.isArray(c.value) ? c.value.map(show).join(", ") : c.value == null ? "" : number(c.value);
  return `${[c.property ?? "links", c.part].filter(Boolean).join(" ")} ${op} ${value}`.trim();
};

const Swatch = ({ other }: { other?: boolean }) => <i aria-hidden className={`explore-swatch${other ? " other" : ""}`} />;
const SumLine = ({ s, f }: { s: Sums; f?: Format }) => <dl className="explore-sums">{([["Total", s.sum], ["Average", s.avg], ["Smallest", s.min], ["Largest", s.max]] as const).map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{v == null ? "none" : <Value v={v} f={f && { ...f, colors: undefined }} plain={number} />}</dd></div>)}</dl>;

/** With `others`, the size of the set compared with, each bar shows the share of its own set, so a small set can be compared with a large one. */
function ChartCard({ c, f, total, others, onPick, onDrop }: { c: Chart; f?: Format; total: number; others?: number; onPick: (only: Condition[]) => void; onDrop: () => void }) {
  const two = c.other !== undefined && others !== undefined;
  const share = (n: number, of: number) => (two ? n / Math.max(of, 1) : n);
  const top = Math.max(...c.bars.flatMap((b) => [share(b.count, total), two ? share(b.other ?? 0, others) : 0])) || 1;
  const track = (n: number, of: number, other?: boolean) => <span aria-hidden className={`track${other ? " other" : ""}`}><i style={{ width: `${(share(n, of) / top) * 100}%`, minWidth: n ? 2 : 0 }} /></span>;
  // A range of large amounts is written short, so that both ends fit next to the bar.
  const amountOf = (v: unknown) => formatted(v, f && (Math.abs(Number(v)) >= 1000 && f.style !== "plain" ? { ...f, compact: true, decimals: undefined } : f)) ?? number(v);
  const label = (b: Bar) => (b.to !== undefined ? `${amountOf(b.label)} to ${amountOf(b.to)}` : c.kind === "number" ? amountOf(b.label) : show(b.label));
  const pick = (b: Bar) => onPick(b.only.map((o) => ({ property: c.property, ...o })));
  return (
    <section className="panel" aria-label={c.property} data-testid="chart">
      <div className="panel-head"><h3>{c.property}</h3><button className="btn sm ghost icon" aria-label={`Remove the chart of ${c.property}`} onClick={onDrop}><X size={13} /></button></div>
      <div className="panel-body stack tight">
        {c.kind === "number" && (two ? <><div className="row"><Swatch /><SumLine s={c} f={f} /></div><div className="row"><Swatch other /><SumLine s={c.other!} f={f} /></div></> : <SumLine s={c} f={f} />)}
        {c.warning && <p className="xs" style={{ color: "var(--warn)" }}>{c.warning}.</p>}
        {c.kind === "place" || c.kind === "area" ? <PlaceMap marks={c.bars.map((b) => ({ at: String(b.label), count: b.count, other: two ? b.other : undefined, pick: () => pick(b) }))} onView={(value) => onPick([{ property: c.property, op: c.kind === "area" ? "touches" : "inside", value }])} /> : <div>{c.bars.map((b) => (
          <button key={String(b.label)} type="button" className="explore-bar" disabled={b.count === 0} title={`Show only these ${b.count}`} aria-label={`${label(b)}: ${b.count}${two ? `, and ${b.other} of the others` : ""}. Show only these`} onClick={() => pick(b)}>
            <span className="truncate">{label(b)}</span>
            {two ? <span className="explore-two">{track(b.count, total)}{track(b.other ?? 0, others, true)}</span> : track(b.count, total)}
            <span className="n">{two ? <span className="explore-two"><span>{num(b.count)}</span><span>{num(b.other ?? 0)}</span></span> : num(b.count)}</span>
          </button>
        ))}</div>}
        {(c.more > 0 || c.without > 0 || (two && c.other!.without > 0)) && <p className="xs muted row wrap">
          {c.more > 0 && <span>{c.kind === "place" ? `${num(c.more)} not written as a place` : c.kind === "area" ? `${num(c.more)} not drawn` : `${num(c.more)} more ${c.kind === "date" ? "years" : "values"}`}</span>}
          {c.without > 0 && <button type="button" className="btn sm ghost" onClick={() => onPick([{ property: c.property, op: "is_empty" }])}>{c.without === total ? "All" : num(c.without)} without a value</button>}
          {two && c.other!.without > 0 && <span>{num(c.other!.without)} of the others without a value</span>}
        </p>}
      </div>
    </section>
  );
}

const numeric = (properties: Found["properties"], name: string) => ["integer", "decimal", "number", "currency"].includes(properties.find((p) => p.name === name)?.type ?? "");
/** An amount can be stored as text, "81066.00", so that no digit is lost. */
const asNumber = (d: Found, i: number, v: unknown) => typeof v === "number" || (typeof v === "string" && numeric(d.properties, d.columns[i]) && /^-?\d{1,12}(\.\d+)?$/.test(v));

function AddFilter({ properties, about, onAdd }: { properties: Found["properties"]; about?: string; onAdd: (c: Condition) => void }) {
  const [c, setC] = useState({ property: "", part: "", op: "eq", value: "" });
  const bare = c.op.startsWith("is_"), typed = c.value.trim();
  const isNumber = numeric(properties, c.property);
  const add = (e: FormEvent) => {
    e.preventDefault();
    onAdd({ property: c.property, ...(c.part ? { part: c.part } : {}), op: c.op, ...(bare ? {} : { value: isNumber && !c.op.endsWith("like") && /^-?\d{1,15}(\.\d+)?$/.test(typed) ? Number(typed) : typed }) });
    setC({ ...c, value: "" });
  };
  return (
    <form className="row wrap" onSubmit={add} aria-label={about ? `Add a filter on the ${about}` : "Add a filter"}>
      <select className="input" style={{ width: 170 }} aria-label="Property" value={c.property} onChange={(e) => setC({ ...c, property: e.target.value, part: "" })}><option value="">{about ? `Filter by its ${about}…` : "Filter by…"}</option>{properties.map((p) => <option key={p.name}>{p.name}</option>)}</select>
      {c.property && <>
        <PartOf kind={properties.find((p) => p.name === c.property)?.type} value={c.part} onChange={(part) => setC({ ...c, part })} />
        <select className="input" style={{ width: 130 }} aria-label="Comparison" value={c.op} onChange={(e) => setC({ ...c, op: e.target.value })}>{OPS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select>
        {!bare && <input className="input" style={{ width: PLACEHOLDER[c.op] ? 210 : 140 }} placeholder={PLACEHOLDER[c.op]} aria-label="Value" autoFocus value={c.value} onChange={(e) => setC({ ...c, value: e.target.value })} />}
        <button className="btn sm" disabled={!bare && !c.value.trim()}><Plus size={13} /> Add</button>
        {c.op.endsWith("like") && <span className="xs muted">{SHAPE}</span>}
      </>}
    </form>
  );
}

interface Kept { id: string; name: string; by: string | null; at: string; problem: string | null; explored: Exploration | null }

/** The steps in words, for a list and for the comparison line. */
const walked = (steps: Step[], nameOf: (id: string) => string) => steps.map((s) => nameOf(s.object_type_id) + (s.details?.length ? ` with ${s.details.map(said).join(" and ")}` : "") + (s.conditions.length ? ` where ${s.conditions.map(said).join(" and ")}` : "")).join(", then linked ");

function SavedOnes({ ws, items, canEdit, nameOf, onOpen, onChange, onClose }: { ws: string; items: Kept[]; canEdit: boolean; nameOf: (id: string) => string; onOpen: (x: Exploration) => void; onChange: () => void; onClose: () => void }) {
  const [going, setGoing] = useState<string | null>(null);  // the one whose delete waits for a second click
  const { run, busy } = useAction();
  return (
    <Modal wide title="Saved explorations" onClose={onClose}>
      <p className="small muted">Each one opens with today's objects.{canEdit && " Everyone in the workspace who may see what it uses can open it."}</p>
      <div className="stack tight" data-testid="kept">{items.map((k) => (
        <div key={k.id} className="row wrap" style={{ justifyContent: "space-between" }}>
          <div style={{ minWidth: 0, flex: "1 1 260px" }}>
            <strong>{k.name}</strong>
            <div className="xs muted">{k.explored ? walked(k.explored.steps, nameOf) + (k.explored.against ? `. Compared with ${walked(k.explored.against, nameOf)}` : "") : `${k.problem}.`}</div>
            <div className="xs muted">{k.by && `${k.by}, `}{stamp(k.at)}</div>
          </div>
          <div className="row">
            {k.explored && <button className="btn sm" aria-label={`Open ${k.name}`} onClick={() => onOpen(k.explored!)}>Open</button>}
            {canEdit && (going === k.id
              ? <><button className="btn sm danger solid" disabled={busy} onClick={() => run(() => del(`/workspaces/${ws}/explorations/${k.id}`), "Deleted").then((r) => { if (r) { setGoing(null); onChange(); } })}>Delete for everyone</button><button className="btn sm" onClick={() => setGoing(null)}>Keep</button></>
              : <button className="btn sm ghost icon" aria-label={`Delete ${k.name}`} onClick={() => setGoing(k.id)}><Trash2 size={13} /></button>)}
          </div>
        </div>
      ))}</div>
    </Modal>
  );
}

function SaveIt({ ws, step, explored, without, kept, onKept, onClose }: { ws: string; step: Step | null; explored: Exploration; without: boolean; kept: Kept[]; onKept: () => void; onClose: () => void }) {
  const [f, setF] = useState({ title: "", kind: "page" });
  const { run, busy } = useAction();
  const nav = useNavigate();
  const name = f.title.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^[^a-z]+|_+$/g, "").slice(0, 60);
  const page = f.kind === "page" || !step, title = f.title.trim().replace(/\s+/g, " ");
  const same = page && kept.some((k) => folded(k.name) === folded(title));
  const save = () => page ? run(() => put(`/workspaces/${ws}/explorations`, { name: title, explored: { ...explored, page: 0 }, replace: same }), "Saved").then((r) => { if (r) { onKept(); onClose(); } }) : run(() => put<{ proposed?: boolean }>(`/workspaces/${ws}/measures`, { kind: f.kind, name, title: f.title.trim(), object_type_id: step.object_type_id, conditions: step.conditions }), "Saved")
    .then((r) => { if (r) { onClose(); if (!r.proposed) nav(`/w/${ws}/measures`); } });
  return (
    <Modal title="Save these" onClose={onClose} footer={<><button className="btn" onClick={onClose}>Cancel</button><button className="btn primary" disabled={busy || (page ? !title : name.length < 2 || title.length < 3)} onClick={save}>{same ? "Replace" : "Save"}</button></>}>
      <Field label="Title"><input className="input" autoFocus maxLength={80} placeholder="Large open invoices" value={f.title} onChange={(e) => setF({ ...f, title: e.target.value })} /></Field>
      <Field label="As"><select className="input" value={f.kind} onChange={(e) => setF({ ...f, kind: e.target.value })}><option value="page">This page: filters, steps, charts and columns</option>{step && <option value="metric">A number to watch: how many there are</option>}{step && step.conditions.length > 0 && <option value="rule">A list of things that need attention</option>}</select></Field>
      {page && without && <p className="small">The comparison is not saved, because it is about another kind of object.</p>}
      {same && <p className="small">The one with this name is replaced for everyone.</p>}
      {step && !page && step.conditions.length > 0 && <p className="small">With these filters: {step.conditions.map(said).join(", ")}.</p>}
      <p className="small muted">The filters are saved, not today's objects. New objects that fit are added by themselves. {page ? "Your team finds it under Saved on this page. Someone who may not see a property it filters by does not get it." : "A dashboard can show it as a number or a list. A saved one with the same title is replaced."}</p>
    </Modal>
  );
}

export function Explore() {
  const { ws = "" } = useParams();
  const { workspaces } = useSession();
  const own = workspaces.find((w) => w.id === ws), role = own?.role ?? "viewer", limited = own?.limited ?? false, canEdit = role !== "viewer" && !limited;
  const { hash } = useLocation();
  const nav = useNavigate();
  const { run, busy } = useAction();
  const toast = useToast();
  const [saving, setSaving] = useState<{ step: Step | null; explored: Exploration } | null>(null);
  const [listing, setListing] = useState(false);
  const kept = useApi<{ items: Kept[] }>(limited ? null : `/workspaces/${ws}/explorations`, [ws]);
  const items = kept.data?.items ?? [];
  // Someone who sees only some records is told of the kinds they see, and of no other.
  const onto = useApi<{ object_types?: ObjectType[]; interfaces?: Interface[]; sees?: { id: string; name: string }[] }>(limited ? `/workspaces/${ws}` : `/workspaces/${ws}/ontology`, [ws, limited]);
  const types: { id: string; name: string; object_count?: number }[] = limited ? onto.data?.sees ?? [] : (onto.data?.object_types ?? []).filter((t) => t.status !== "rejected");
  const biggest = [...types].sort((a, b) => Number(a.name === EVIDENCE) - Number(b.name === EVIDENCE) || (b.object_count ?? 0) - (a.object_count ?? 0))[0];
  const x: Exploration | null = fromHash(hash) ?? (biggest ? { steps: [{ object_type_id: biggest.id, conditions: [] }] } : null);
  const last = x?.steps[x.steps.length - 1];
  // The set to compare with stays while you walk to another type. It counts only where both are of the same type.
  const comparing = !!x?.against && x.against[x.against.length - 1]?.object_type_id === last?.object_type_id;
  const asked = x && (comparing ? x : { ...x, against: null, keep: null });
  const body = asked && JSON.stringify({ ...asked, size: SIZE });
  const state = useApi<Found>(body ? `/workspaces/${ws}/explore` : null, [ws], body ?? undefined);
  useOnEvents(state.reload, 5000);
  const formatOf = useFormats(ws, state.data);
  // While the answer to a new question loads, the old one stays on the page. Its charts, links and columns must not be put into the new question.
  const old = state.answers !== (body ?? undefined);
  const move = (c: Partial<Exploration>) => x && nav(exploreLink(ws, { ...x, page: 0, ...c }));
  const go = (c: Partial<Exploration>) => !old && move(c);
  // Columns, charts and the order belong to one type.
  const start = (steps: Step[]) => ({ steps, columns: null, charts: null, sort: null, descending: false, keep: null });
  const add = (cs: Condition[]) => {
    if (!x || !last) return;
    const conditions = [...last.conditions, ...cs.filter((c) => !last.conditions.some((o) => JSON.stringify(o) === JSON.stringify(c)))];
    if (conditions.length > MAX_CONDITIONS) toast(`That would be more than ${MAX_CONDITIONS} filters. Remove one first.`, true);
    else move({ steps: [...x.steps.slice(0, -1), { ...last, conditions }] });
  };
  const offered = useApi<{ items: ActionType[] }>(canEdit && !draftOf(ws) ? `/workspaces/${ws}/action-types` : null, [ws]);
  const actions = (offered.data?.items ?? []).filter((a) => runsOnMany(a, last?.object_type_id ?? "", role));
  const [acting, setActing] = useState<{ action: ActionType; explored: Exploration } | null>(null);
  const nameOf = (id: string) => types.find((t) => t.id === id)?.name ?? onto.data?.interfaces?.find((i) => i.id === id)?.name ?? "Objects";
  const download = () => run(async () => {
    saveCsv(await post<string>(`/workspaces/${ws}/explore/export.csv`, { ...asked, size: SIZE }), nameOf(last?.object_type_id ?? ""));
    return true;
  });
  return (
    <>
      <PageHead title="Explore" sub="Choose a kind of object, click a bar to narrow it down, and go on to what is linked. The address keeps your place, so you can share it. Everyone sees only what they may see."
        actions={<>{!limited && <Link className="btn" to={`/w/${ws}/sql`}><Database /> SQL</Link>}{items.length > 0 && <button className="btn" onClick={() => setListing(true)}><FolderOpen /> Saved ({items.length})</button>}{state.data && x && last && <>
          {actions.length > 0 && state.data.total > 0 && <select className="input" style={{ width: 190 }} aria-label="Run an action on all of them" value="" disabled={old || state.data.total > MAX_MANY} title={state.data.total > MAX_MANY ? `One action can change ${MAX_MANY} objects at a time. Add a filter first.` : undefined}
            onChange={(e) => { const action = actions.find((a) => a.id === e.target.value); if (action) setActing({ action, explored: { steps: x.steps, against: asked?.against, keep: asked?.keep } }); }}><option value="">Run an action…</option>{actions.map((a) => <option key={a.id} value={a.id}>{a.title}</option>)}</select>}
          {!x.against && <button className="btn" disabled={old} title="Keep these to compare with, then change the filters" onClick={() => go({ against: x.steps })}><Columns2 /> Compare</button>}
          {!limited && <button className="btn" disabled={busy || !state.data.total} onClick={download}><Download /> Export CSV</button>}
          {canEdit && <button className="btn primary" disabled={old} onClick={() => setSaving({ step: x.steps.length === 1 && !asked?.keep ? last : null, explored: asked! })}><Save /> Save</button>}
        </>}</>} />
      {!onto.data && !x && <Async state={onto}>{() => null}</Async>}
      {onto.data && !x && <div className="panel"><Empty title="Nothing to explore yet"><p>{limited ? "A workspace owner chooses which records you see." : "Upload files first."}</p></Empty></div>}
      {x && last && <div className="stack loose">
        <section className="panel" aria-label="What is shown"><div className="panel-body stack tight">
          {x.steps.map((s, i) => (
            <div key={i} className="row wrap" data-testid="step">
              {i === 0 ? <select className="input" style={{ width: 200 }} aria-label="Kind of object" value={s.object_type_id} onChange={(e) => move(start([{ object_type_id: e.target.value, conditions: [] }]))}>
                {types.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
                {!!onto.data?.interfaces?.filter((f) => !f.problem).length && <optgroup label="Interfaces">{onto.data.interfaces.filter((f) => !f.problem).map((f) => <option key={f.id} value={f.id}>{f.name}</option>)}</optgroup>}
              </select> : <span className="row"><ArrowRight size={14} aria-hidden /> {state.data?.steps[i]?.through && s.link?.startsWith("dl_") ? state.data.steps[i].through!.name : "linked"} <TypeChip name={nameOf(s.object_type_id)} /></span>}
              {(s.details ?? []).map((c, j) => <button key={`d${j}`} type="button" className="btn sm" title="Remove this filter" aria-label={`Remove the filter ${said(c)}`} onClick={() => move({ steps: x.steps.map((o, k) => (k === i ? { ...o, details: o.details!.filter((_, n) => n !== j) } : o)) })}>{state.data?.steps[i]?.through?.type} {said(c)} <X size={12} /></button>)}
              {s.conditions.map((c, j) => <button key={j} type="button" className="btn sm" title="Remove this filter" aria-label={`Remove the filter ${said(c)}`} onClick={() => move({ steps: x.steps.map((o, k) => (k === i ? { ...o, conditions: o.conditions.filter((_, n) => n !== j) } : o)) })}>{said(c)} <X size={12} /></button>)}
              {state.data?.steps[i] && !state.loading && <span className="small muted">{num(state.data.steps[i].total)} {state.data.steps[i].total === 1 ? "object" : "objects"}</span>}
              {i < x.steps.length - 1 && <button type="button" className="btn sm ghost" onClick={() => move(start(x.steps.slice(0, i + 1)))}>Back to here</button>}
            </div>
          ))}
          {state.data?.type.id === last.object_type_id && last.conditions.length < MAX_CONDITIONS && <AddFilter key={last.object_type_id} properties={state.data.properties} onAdd={(c) => add([c])} />}
          {last.link?.startsWith("dl_") && !old && state.data?.steps[x.steps.length - 1]?.through && (last.details ?? []).length < MAX_CONDITIONS && <AddFilter key={last.link} about={state.data.steps[x.steps.length - 1].through!.type} properties={state.data.steps[x.steps.length - 1].through!.properties}
            onAdd={(c) => move({ steps: [...x.steps.slice(0, -1), { ...last, details: [...(last.details ?? []), c] }] })} />}
          {x.against && <div className="row wrap small" data-testid="against">
            <Swatch other /><span>{comparing ? "Compared with" : `Go to ${nameOf(x.against[x.against.length - 1].object_type_id)} to compare with`} {walked(x.against, nameOf)}</span>
            <button type="button" className="btn sm" onClick={() => move({ ...start(x.against!), against: x.steps })}><ArrowLeftRight size={12} /> Swap</button>
            <button type="button" className="btn sm ghost" onClick={() => move({ against: null, keep: null })}>Stop comparing</button>
          </div>}
        </div></section>
        <Async state={state}>{(d) => (
          <div className="stack loose" aria-busy={state.loading} style={old ? { opacity: 0.6 } : undefined}>
            {d.links.length > 0 && x.steps.length < MAX_STEPS && <div className="row wrap"><span className="small muted">Go to what is linked</span>
              {d.links.map((l) => <button key={`${l.link}${l.type_id}${l.back}`} type="button" className="btn sm" title={l.through && `Through ${l.through}, whose values you can then filter by`} disabled={l.count === 0} onClick={() => go(start([...x.steps, { object_type_id: l.type_id, link: l.link, conditions: [], ...(l.back ? { back: true } : {}) }]))}>{l.type}{(l.through || d.links.filter((o) => o.type_id === l.type_id).length > 1) && ` (${l.name}${l.back && l.type_id === last.object_type_id ? ", the other way" : ""})`}{l.count !== null && ` ${num(l.count)}`} <ArrowRight size={12} /></button>)}</div>}
            {d.against && <div className="stack tight">
              <div className="row wrap" role="group" aria-label="Which objects to list">{([[null, "These", d.against.both + d.against.here], ["both", "In both", d.against.both], ["here", "Only in these", d.against.here], ["there", "Only in the others", d.against.there], ["either", "In either", d.against.both + d.against.here + d.against.there]] as const).map(([k, l, n]) =>
                <button key={l} type="button" className={`btn sm${(x.keep ?? null) === k ? " primary" : ""}`} aria-pressed={(x.keep ?? null) === k} onClick={() => go({ keep: k })}>{l} {num(n)}</button>)}</div>
              <p className="small muted row wrap"><span className="row"><Swatch /> These, {num(d.against.both + d.against.here)}</span><span className="row"><Swatch other /> The others, {num(d.against.total)}</span>
                <span>{d.against.here + d.against.there === 0 ? "Both are the same now. Change the filters above to see a difference." : "Each bar is a share of its own set."}{leftOut(d.against) && ` Left out of the others: ${leftOut(d.against)}.`}</span></p>
            </div>}
            {d.total === 0 && !d.against ? <div className="panel"><Empty title="Nothing fits"><p>Remove a filter to see more.{leftOut(d) && ` Left out: ${leftOut(d)}.`}</p></Empty></div> : <>
              <div className="tiles">{d.charts.map((c) => <ChartCard key={c.property} c={c} f={formatOf(d.type.id, c.property)} total={d.against ? d.against.both + d.against.here : d.total} others={d.against?.total} onPick={(cs) => !old && add(cs)} onDrop={() => go({ charts: d.charts.map((o) => o.property).filter((p) => p !== c.property), page: x.page })} />)}</div>
              {d.charts.length < MAX_CHARTS && <select className="input" style={{ width: 200 }} aria-label="Add a chart" value="" onChange={(e) => go({ charts: [...d.charts.map((c) => c.property), e.target.value], page: x.page })}><option value="">Add a chart of…</option>{d.properties.filter((p) => !isGroups(p.type) && !d.charts.some((c) => c.property === p.name)).map((p) => <option key={p.name}>{p.name}</option>)}</select>}
              <section className="panel" aria-label="Objects">
                <div className="panel-head"><h2>{num(d.total)} {d.total === 1 ? "object" : "objects"}</h2>
                  {d.columns.length < MAX_COLUMNS && <select className="input" style={{ width: 170 }} aria-label="Add a column" value="" onChange={(e) => go({ columns: [...d.columns, e.target.value], page: x.page })}><option value="">Add a column…</option>{d.properties.filter((p) => !d.columns.includes(p.name)).map((p) => <option key={p.name}>{p.name}</option>)}</select>}</div>
                <div className="table-wrap"><table className="data" data-testid="objects">
                  <thead><tr><th>Name</th>{d.columns.map((c, i) => <th key={c} className={d.objects.some((o) => asNumber(d, i, o.values[i])) ? "num" : ""} aria-sort={x.sort === c ? (x.descending ? "descending" : "ascending") : undefined}><span className="explore-head">
                    <button type="button" className="btn sm ghost" title={`Order by ${c}`} onClick={() => go({ sort: c, descending: x.sort === c && !x.descending })}>{c}{x.sort === c && (x.descending ? <ArrowDown size={12} /> : <ArrowUp size={12} />)}</button>
                    <button type="button" className="btn sm ghost icon" aria-label={`Remove the column ${c}`} onClick={() => go({ columns: d.columns.filter((o) => o !== c), page: x.page })}><X size={11} /></button></span></th>)}</tr></thead>
                  <tbody>{d.objects.map((o) => <tr key={o.id}><td style={{ fontWeight: 500, minWidth: 110 }}><Link to={`/w/${ws}/objects/${o.id}`}>{o.title}</Link></td>{o.values.map((v, i) => <Fragment key={d.columns[i]}><td className={asNumber(d, i, v) ? "num" : ""}><Value v={v} f={formatOf(d.type.id, d.columns[i])} plain={(x) => (asNumber(d, i, x) ? number(Number(x)) : show(x))} /></td></Fragment>)}</tr>)}</tbody>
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
      {listing && <SavedOnes ws={ws} items={items} canEdit={canEdit} nameOf={nameOf} onOpen={(e) => { setListing(false); nav(exploreLink(ws, e)); }} onChange={kept.reload} onClose={() => setListing(false)} />}
      {saving && <SaveIt ws={ws} {...saving} without={!!x?.against && !comparing} kept={items} onKept={kept.reload} onClose={() => setSaving(null)} />}
    </>
  );
}
