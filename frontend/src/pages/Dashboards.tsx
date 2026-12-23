import { useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { ArrowLeft, ArrowRight, Pencil, Plus, Sparkles, Trash2, X } from "lucide-react";
import { del, post, put } from "../api";
import { RunAction, type ActionType } from "../components/actions";
import type { Interface } from "../components/interfaces";
import { PageHead } from "../components/Shell";
import { Trend } from "../components/trend";
import { Async, Badge, Empty, Field, Modal, useAction, useApi } from "../components/ui";
import { num, show } from "../format";
import { useOnEvents, useSession } from "../state";
import { Bars, amount, leftOut, type Measure, type Result } from "./Measures";
import type { ObjectType } from "./Ontology";

type Kind = "number" | "chart" | "list" | "note";
interface Tile { kind: Kind; title: string; width: 1 | 2 | 3; measure: string | null; trend: boolean; object_type_id: string | null; columns: string[]; sort: string | null; descending: boolean; rows: number; action: string | null; text: string }
interface About { name: string; title: string; kind: "metric" | "rule"; percent: boolean; group_by: string | null; severity: "low" | "medium" | "high" }
interface Shown extends Omit<Tile, "columns"> {
  columns: string[]; problem: string | null; about?: About | null; result?: Result; not_filtered_by?: string[];
  columns_left_out?: number; total?: number; objects?: { id: string; title: string; type_id: string; values: unknown[] }[];
}
interface Dashboard { id: string; name: string; version: number; tiles: Shown[]; filters: { property: string; values: unknown[] }[] }
type Scalar = string | number | boolean | null;
interface Only { property: string; value: Scalar }

const BLANK: Tile = { kind: "number", title: "", width: 1, measure: null, trend: false, object_type_id: null, columns: [], sort: null, descending: false, rows: 10, action: null, text: "" };
const stored = (t: Tile | Shown): Tile => ({ kind: t.kind, title: t.title, width: t.width, measure: t.measure, trend: t.trend, object_type_id: t.object_type_id, columns: t.columns, sort: t.sort, descending: t.descending, rows: t.rows, action: t.action, text: t.text });
const said = (v: Scalar) => (v === null ? "no value" : show(v));

function TileView({ ws, t, only, day, actions, onPick, onAct }: { ws: string; t: Shown; only: Only[]; day: string; actions: ActionType[]; onPick: (o: Only) => void; onAct: (a: ActionType, oid: string) => void }) {
  const title = t.title || t.about?.title || (t.kind === "note" ? "" : "Objects");
  const action = actions.find((a) => a.name === t.action);
  const unfiltered = t.not_filtered_by ?? [];
  return (
    <section className={`panel w${t.width}`} aria-label={title || "Note"} data-testid="tile">
      {title && <div className="panel-head"><h3>{title}</h3>{t.about?.kind === "rule" && t.kind === "list" && (t.total ?? 0) > 0 && <Badge tone={t.about.severity === "high" ? "bad" : t.about.severity === "medium" ? "warn" : ""}>{num(t.total)}</Badge>}</div>}
      <div className="panel-body stack tight">
        {t.problem && <p className="small" style={{ color: "var(--warn)" }}>{t.problem}.</p>}
        {t.kind === "note" && <p style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{t.text}</p>}
        {t.result && t.kind === "number" && <>
          <div style={{ fontSize: 28, fontWeight: 600 }}>{amount(t.result.value, t.about?.percent)}</div>
          {t.trend && only.length === 0 && !day && t.measure && <Trend ws={ws} name={t.measure} title={title} days={90} fresh={String(t.result.value)} percent={t.about?.percent} onPick={() => undefined} />}
          <p className="xs muted">From {num(t.result.objects_used)} {t.result.objects_used === 1 ? "object" : "objects"}{leftOut(t.result) && `. Left out: ${leftOut(t.result)}`}</p>
        </>}
        {t.result && t.kind === "chart" && (t.result.groups?.length ? <Bars groups={t.result.groups} hidden={t.result.groups_hidden ?? 0} percent={t.about?.percent} onPick={(g) => t.about?.group_by && onPick({ property: t.about.group_by, value: g })} /> : <p className="small muted">Nothing to show.</p>)}
        {t.result?.warning && <p className="small" style={{ color: "var(--warn)" }}>{t.result.warning}.</p>}
        {t.objects && (t.objects.length === 0 ? <p className="small muted">Nothing here.</p> : (
          <div className="table-wrap"><table className="data">
            <thead><tr><th>Name</th>{t.columns.map((c, i) => <th key={c} className={t.objects?.some((o) => typeof o.values[i] === "number") ? "num" : ""}>{c}</th>)}{action && <th />}</tr></thead>
            <tbody>{t.objects.map((o) => (
              <tr key={o.id}>
                <td style={{ fontWeight: 500 }}><Link to={`/w/${ws}/objects/${o.id}`}>{o.title}</Link></td>
                {o.values.map((v, i) => <td key={t.columns[i]} className={typeof v === "number" ? "num" : ""}>{typeof v === "number" ? num(v) : show(v)}</td>)}
                {action && <td>{action.applies_to.includes(o.type_id) && <button className="btn sm" onClick={() => onAct(action, o.id)}>{action.title}</button>}</td>}
              </tr>
            ))}</tbody>
          </table></div>
        ))}
        {(t.total ?? 0) > (t.objects?.length ?? 0) && <p className="xs muted">Showing {num(t.objects?.length)} of {num(t.total)}.</p>}
        {!!t.columns_left_out && <p className="xs muted">{t.columns_left_out} {t.columns_left_out === 1 ? "column is" : "columns are"} hidden from you or no longer there.</p>}
        {unfiltered.length > 0 && <p className="xs" style={{ color: "var(--warn)" }}>Not filtered by {unfiltered.join(", ")}: these objects do not have it.</p>}
      </div>
    </section>
  );
}

interface Choices { measures: Measure[]; types: { id: string; name: string; properties: { name: string }[] }[]; actions: ActionType[] }

function EditTile({ tile, from, onKeep, onClose }: { tile: Tile; from: Choices; onKeep: (t: Tile) => void; onClose: () => void }) {
  const [t, setT] = useState(tile);
  const set = (c: Partial<Tile>) => setT({ ...t, ...c });
  const usable = from.measures.filter((m) => (t.kind === "chart" ? m.group_by : t.kind === "number" ? !m.group_by : true));
  const measure = from.measures.find((m) => m.name === t.measure);
  const type = from.types.find((x) => x.id === (measure?.object_type_id ?? t.object_type_id));
  const props = type?.properties.map((p) => p.name) ?? [];
  const acts = from.actions.filter((a) => type && (a.applies_to.includes(type.id) || a.object_type_id === type.id));
  const ready = t.kind === "note" ? t.text.trim() : t.measure || (t.kind === "list" && t.object_type_id);
  const about = t.measure ? `m:${t.measure}` : t.object_type_id ? `t:${t.object_type_id}` : "";
  return (
    <Modal title="Tile" onClose={onClose} footer={<><button className="btn" onClick={onClose}>Cancel</button><button className="btn primary" disabled={!ready} onClick={() => onKeep(t)}>Done</button></>}>
      <Field label="What to show"><select className="input" value={t.kind} onChange={(e) => setT({ ...BLANK, kind: e.target.value as Kind, title: t.title, width: e.target.value === "list" ? 3 : t.width })}>
        <option value="number">One number</option><option value="chart">Bars for each group</option><option value="list">A list of objects</option><option value="note">A note</option></select></Field>
      {t.kind === "note" ? <Field label="Text"><textarea className="input" rows={4} style={{ height: "auto", padding: 8 }} maxLength={2000} value={t.text} onChange={(e) => set({ text: e.target.value })} /></Field> : (
        <Field label={t.kind === "list" ? "Which objects" : "Metric or rule"}><select className="input" value={about} onChange={(e) => { const v = e.target.value; set({ measure: v.startsWith("m:") ? v.slice(2) : null, object_type_id: v.startsWith("t:") ? v.slice(2) : null, columns: [], sort: null, action: null }); }}>
          <option value="">Choose…</option>
          <optgroup label="Metrics and rules">{usable.map((m) => <option key={m.name} value={`m:${m.name}`}>{m.title}</option>)}</optgroup>
          {t.kind === "list" && <optgroup label="All objects of a type">{from.types.map((x) => <option key={x.id} value={`t:${x.id}`}>{x.name}</option>)}</optgroup>}
        </select></Field>
      )}
      {t.kind === "chart" && usable.length === 0 && <p className="small muted">No metric is split into groups yet. Make one on the Metrics and rules page with “Split by”.</p>}
      {t.kind === "number" && <label className="check small"><input type="checkbox" checked={t.trend} onChange={(e) => set({ trend: e.target.checked })} /> Show how it moved</label>}
      {t.kind === "list" && props.length > 0 && <>
        <fieldset className="field choices"><legend className="small">Columns (up to 8)</legend><div className="row wrap">{props.map((p) => <label key={p} className="check small"><input type="checkbox" checked={t.columns.includes(p)} disabled={!t.columns.includes(p) && t.columns.length >= 8} onChange={(e) => set({ columns: e.target.checked ? [...t.columns, p] : t.columns.filter((x) => x !== p) })} /> {p}</label>)}</div></fieldset>
        <div className="row wrap">
          <Field label="Sort by"><select className="input" value={t.sort ?? ""} onChange={(e) => set({ sort: e.target.value || null })}><option value="">Name</option>{props.map((p) => <option key={p}>{p}</option>)}</select></Field>
          {t.sort && <label className="check small"><input type="checkbox" checked={t.descending} onChange={(e) => set({ descending: e.target.checked })} /> Largest first</label>}
          <Field label="Rows"><select className="input" value={t.rows} onChange={(e) => set({ rows: Number(e.target.value) })}>{[5, 10, 25, 50].map((n) => <option key={n}>{n}</option>)}</select></Field>
        </div>
        {acts.length > 0 && <Field label="Action next to each one (optional)"><select className="input" value={t.action ?? ""} onChange={(e) => set({ action: e.target.value || null })}><option value="">None</option>{acts.map((a) => <option key={a.name} value={a.name}>{a.title}</option>)}</select></Field>}
      </>}
      <div className="row wrap">
        <Field label="Title (optional)"><input className="input" value={t.title} maxLength={120} placeholder={measure?.title} onChange={(e) => set({ title: e.target.value })} /></Field>
        <Field label="Width"><select className="input" value={t.width} onChange={(e) => set({ width: Number(e.target.value) as 1 | 2 | 3 })}><option value={1}>One third</option><option value={2}>Two thirds</option><option value={3}>Full</option></select></Field>
      </div>
    </Modal>
  );
}

interface Draft { id: string | null; name: string; version: number | null; tiles: Tile[]; filters: string[] }

function Editor({ ws, start, from, onSaved, onClose }: { ws: string; start: Draft; from: Choices; onSaved: (id: string) => void; onClose: () => void }) {
  const [d, setD] = useState(start);
  const [at, setAt] = useState<number | null>(null); // the tile that is open; the length means a new one
  const { run, busy } = useAction();
  const move = (i: number, by: number) => { const tiles = [...d.tiles]; [tiles[i], tiles[i + by]] = [tiles[i + by], tiles[i]]; setD({ ...d, tiles }); };
  const typeOf = (t: Tile) => from.types.find((x) => x.id === (from.measures.find((m) => m.name === t.measure)?.object_type_id ?? t.object_type_id));
  const props = Array.from(new Set(d.tiles.flatMap((t) => typeOf(t)?.properties.map((p) => p.name) ?? []))).sort();
  const filters = d.filters.filter((f) => props.includes(f));
  const says = (t: Tile) => t.kind === "note" ? t.text : t.title || from.measures.find((m) => m.name === t.measure)?.title || typeOf(t)?.name || t.measure;
  const save = () => { const body = { name: d.name.trim(), tiles: d.tiles, filters, version: d.version }; run(() => (d.id ? put<{ id: string }>(`/workspaces/${ws}/dashboards/${d.id}`, body) : post<{ id: string }>(`/workspaces/${ws}/dashboards`, body)), "Dashboard saved").then((r) => { if (r) onSaved(r.id); }); };
  return (
    <div className="stack">
      <div className="row between wrap">
        <Field label="Name"><input className="input" value={d.name} maxLength={80} onChange={(e) => setD({ ...d, name: e.target.value })} /></Field>
        <span className="row"><button className="btn" onClick={onClose}>Cancel</button><button className="btn primary" disabled={busy || !d.name.trim()} onClick={save}>Save dashboard</button></span>
      </div>
      <div className="tiles">
        {d.tiles.map((t, i) => (
          <section key={i} className={`panel w${t.width}`} aria-label={`Tile ${i + 1}`}>
            <div className="panel-body stack tight">
              <strong className="truncate">{says(t)}</strong>
              <span className="xs muted">{{ number: "One number", chart: "Bars for each group", list: "List of objects", note: "Note" }[t.kind]}</span>
              <span className="row wrap">
                <button className="btn sm icon" aria-label={`Move tile ${i + 1} earlier`} disabled={i === 0} onClick={() => move(i, -1)}><ArrowLeft size={13} /></button>
                <button className="btn sm icon" aria-label={`Move tile ${i + 1} later`} disabled={i === d.tiles.length - 1} onClick={() => move(i, 1)}><ArrowRight size={13} /></button>
                <button className="btn sm icon" aria-label={`Edit tile ${i + 1}`} onClick={() => setAt(i)}><Pencil size={13} /></button>
                <button className="btn sm icon" aria-label={`Remove tile ${i + 1}`} onClick={() => setD({ ...d, tiles: d.tiles.filter((_, j) => j !== i) })}><Trash2 size={13} /></button>
              </span>
            </div>
          </section>
        ))}
      </div>
      {d.tiles.length < 16 && <button className="btn" style={{ alignSelf: "flex-start" }} onClick={() => setAt(d.tiles.length)}><Plus size={14} /> Add a tile</button>}
      {props.length > 0 && <fieldset className="field choices"><legend className="small">People can filter by (up to 5)</legend><div className="row wrap">{props.map((p) => <label key={p} className="check small"><input type="checkbox" checked={filters.includes(p)} disabled={!filters.includes(p) && filters.length >= 5} onChange={(e) => setD({ ...d, filters: e.target.checked ? [...filters, p] : filters.filter((x) => x !== p) })} /> {p}</label>)}</div></fieldset>}
      {at !== null && <EditTile tile={d.tiles[at] ?? BLANK} from={from} onClose={() => setAt(null)} onKeep={(t) => { setD({ ...d, tiles: at < d.tiles.length ? d.tiles.map((x, j) => (j === at ? t : x)) : [...d.tiles, t] }); setAt(null); }} />}
    </div>
  );
}

/** A first dashboard from what the workspace already measures. */
function starter(measures: Measure[]): Tile[] {
  const works = measures.filter((m) => !m.problem);
  return [
    ...works.filter((m) => m.kind === "metric" && !m.group_by).slice(0, 6).map((m): Tile => ({ ...BLANK, measure: m.name })),
    ...works.filter((m) => m.group_by).slice(0, 4).map((m): Tile => ({ ...BLANK, kind: "chart", measure: m.name })),
    ...works.filter((m) => m.kind === "rule").slice(0, 3).map((m): Tile => ({ ...BLANK, kind: "list", measure: m.name, width: 3 })),
  ];
}

export function Dashboards() {
  const { ws = "", did } = useParams();
  const nav = useNavigate();
  const [q, setQ] = useSearchParams();
  const { workspaces } = useSession();
  const canEdit = (workspaces.find((w) => w.id === ws)?.role ?? "viewer") !== "viewer";
  const all = useApi<{ items: { id: string; name: string }[] }>(`/workspaces/${ws}/dashboards`, [ws]);
  const id = did ?? all.data?.items[0]?.id;
  let only: Only[] = [];
  try { only = JSON.parse(q.get("only") ?? "[]") as Only[]; } catch { /* a link that was cut off */ }
  const day = q.get("on") ?? "";
  const state = useApi<Dashboard>(id ? `/workspaces/${ws}/dashboards/${id}?only=${encodeURIComponent(JSON.stringify(only))}${day ? `&on=${day}` : ""}` : null, [ws, id, q.toString()]);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [acting, setActing] = useState<{ a: ActionType; oid: string } | null>(null);
  const measures = useApi<{ items: Measure[] }>(canEdit ? `/workspaces/${ws}/measures` : null, [ws]);
  const onto = useApi<{ object_types: ObjectType[]; interfaces: Interface[] }>(canEdit ? `/workspaces/${ws}/ontology` : null, [ws]);
  const actions = useApi<{ role: string; items: ActionType[] }>(canEdit ? `/workspaces/${ws}/action-types` : null, [ws]);
  const { run, busy } = useAction();
  useOnEvents(state.reload, 3000);
  const from: Choices = {
    measures: measures.data?.items ?? [],
    types: [...(onto.data?.object_types ?? []).filter((t) => t.status !== "rejected").map((t) => ({ id: t.id, name: t.name, properties: [...t.properties, ...t.formulas.filter((f) => !f.problem)] })), ...(onto.data?.interfaces ?? []).filter((i) => !i.problem)],
    actions: (actions.data?.items ?? []).filter((a) => !a.problem && (a.required_role === "editor" || actions.data?.role === "owner")),
  };
  const go = (o: Only[], on = day) => setQ({ ...(o.length ? { only: JSON.stringify(o) } : {}), ...(on ? { on } : {}) });
  const pick = (o: Only) => go([...only.filter((x) => x.property !== o.property), o]);
  const drop = (p: string) => go(only.filter((x) => x.property !== p));
  const blank = (name: string, tiles: Tile[]): Draft => ({ id: null, name, version: null, tiles, filters: [] });
  const ready = !!measures.data && !!onto.data;
  const ideas = starter(from.measures);
  return (
    <>
      <PageHead title={draft ? (draft.id ? "Edit dashboard" : "New dashboard") : state.data?.name ?? "Dashboards"} sub="Put your numbers, lists and notes on one page. Everyone sees their own numbers, worked out when they open it."
        actions={!draft && <>
          {(all.data?.items.length ?? 0) > 1 && <select className="input" style={{ width: 200 }} aria-label="Dashboard" value={id} onChange={(e) => nav(`/w/${ws}/dashboards/${e.target.value}`)}>{all.data?.items.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</select>}
          {canEdit && state.data && id && <button className="btn" disabled={!ready} onClick={() => { const d = state.data; if (d) setDraft({ id: d.id, name: d.name, version: d.version, tiles: d.tiles.map(stored), filters: d.filters.map((f) => f.property) }); }}><Pencil /> Edit</button>}
          {canEdit && state.data && id && <button className="btn icon ghost" aria-label={`Delete ${state.data.name}`} disabled={busy} onClick={() => run(() => del(`/workspaces/${ws}/dashboards/${id}`), "Dashboard deleted").then((r) => { if (r) { nav(`/w/${ws}/dashboards`); all.reload(); } })}><Trash2 /></button>}
          {canEdit && <button className="btn primary" disabled={!ready} onClick={() => setDraft(blank("", []))}><Plus /> New dashboard</button>}
        </>} />
      {draft ? <Editor ws={ws} start={draft} from={from} onClose={() => setDraft(null)} onSaved={(saved) => { setDraft(null); all.reload(); state.reload(); nav(`/w/${ws}/dashboards/${saved}`); }} /> : (
        <Async state={all}>{(list) => list.items.length === 0 ? (
          <div className="panel"><Empty title="No dashboards yet">
            <p>{canEdit ? "A dashboard shows your metrics, the lists that need attention and your own notes on one page." : "An editor of this workspace can make one."}</p>
            {canEdit && ideas.length > 0 && <button className="btn primary" onClick={() => setDraft(blank("Our numbers", ideas))}><Sparkles size={14} /> Start from your {ideas.length} {ideas.length === 1 ? "metric" : "metrics and rules"}</button>}
            {canEdit && ready && ideas.length === 0 && <Link className="btn primary" to={`/w/${ws}/measures`}>Define a metric first</Link>}
          </Empty></div>
        ) : (
          <Async state={state}>{(d) => {
            const loose = only.filter((o) => !d.filters.some((f) => f.property === o.property));
            return (
              <div className="stack" style={{ opacity: state.loading ? 0.6 : 1 }}>
                <div className="row wrap" role="group" aria-label="Filters">
                  {d.filters.map((f) => {
                    const now = only.find((o) => o.property === f.property);
                    const i = now ? (now.value === null ? "none" : String(f.values.findIndex((v) => show(v) === show(now.value)))) : "";
                    return <label key={f.property} className="row small"><span>{f.property}</span><select className="input" style={{ maxWidth: 200 }} value={i} onChange={(e) => (e.target.value === "" ? drop(f.property) : pick({ property: f.property, value: e.target.value === "none" ? null : f.values[Number(e.target.value)] as Scalar }))}><option value="">All</option>{f.values.map((v, k) => <option key={k} value={k}>{show(v)}</option>)}<option value="none">No value</option></select></label>;
                  })}
                  {loose.map((o) => <button key={o.property} className="btn sm" aria-label={`Stop filtering by ${o.property}`} onClick={() => drop(o.property)}>{o.property}: {said(o.value)} <X size={12} /></button>)}
                  <label className="row small"><span>As known at the end of</span><input type="date" className="input" value={day} max={new Date().toISOString().slice(0, 10)} onChange={(e) => go(only, e.target.value)} /></label>
                  {(only.length > 0 || day) && <button className="btn sm ghost" onClick={() => go([], "")}>Clear</button>}
                </div>
                {d.tiles.length === 0 ? <div className="panel"><Empty title="This dashboard is empty"><p>Choose Edit to add a tile.</p></Empty></div> : (
                  <div className="tiles">{d.tiles.map((t, i) => <TileView key={i} ws={ws} t={t} only={only} day={day} actions={from.actions} onPick={pick} onAct={(a, oid) => setActing({ a, oid })} />)}</div>
                )}
              </div>
            );
          }}</Async>
        )}</Async>
      )}
      {acting && <RunAction ws={ws} oid={acting.oid} action={acting.a} onDone={state.reload} onClose={() => setActing(null)} />}
    </>
  );
}
