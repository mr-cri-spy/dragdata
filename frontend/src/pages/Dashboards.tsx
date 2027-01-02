import { Fragment, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { ArrowLeft, ArrowRight, Pencil, Plus, Sparkles, Trash2, X } from "lucide-react";
import { del, draftOf, get, post, put } from "../api";
import { DraftButton } from "../components/drafts";
import { useFolders, type Folders } from "../components/folders";
import { RunAction, type ActionType } from "../components/actions";
import { Answered, canAsk, isList, isPlain, plainInputs, type Answer as Said, type CodeFunction } from "../components/code";
import type { Interface } from "../components/interfaces";
import { InputFields, isOpen, typed, type Inputs, type Kind as AsKind, type SavedQuery, type Scalar as Value } from "../components/savedsql";
import { PageHead } from "../components/Shell";
import { Trend } from "../components/trend";
import { Async, Badge, Empty, Field, Modal, Tabs, useAction, useApi } from "../components/ui";
import { num, show } from "../format";
import { useOnEvents, useSession } from "../state";
import { Value as Shows, useFormats, type Format } from "../values";
import { AnswerTable, type Answer } from "./Sql";
import { Groups, amount, leftOut, number, type Measure, type Result } from "./Measures";
import type { LinkType, ObjectType } from "./Ontology";

type Kind = "number" | "chart" | "list" | "note" | "record" | "query" | "function";
interface Tile { kind: Kind; title: string; width: 1 | 2 | 3; measure: string | null; trend: boolean; object_type_id: string | null; columns: string[]; sort: string | null; descending: boolean; rows: number; action: string | null; text: string; page?: number; follows?: string | null; link?: string | null; then?: string | null; opens?: number | null; query?: string | null; function?: string | null; inputs?: Record<string, Value>; takes?: string | null }
interface About { name: string; title: string; kind: "metric" | "rule"; percent: boolean; group_by: string | null; group_every?: string | null; group_bands?: number[]; group_width?: number | null; severity: "low" | "medium" | "high"; object_type_id: string; format?: Format }
interface Shown extends Omit<Tile, "columns"> {
  columns: string[]; problem: string | null; about?: About | null; result?: Result; not_filtered_by?: string[]; of_type?: string; asked?: string; answer?: Answer; said?: Said & { total: number };
  columns_left_out?: number; waits_for?: string; total?: number; objects?: { id: string; title: string; type_id: string; values: unknown[] }[];
}
interface Dashboard { id: string; name: string; version: number; tiles: Shown[]; filters: { property: string; values: unknown[] }[]; pages: string[]; page: number; to_choose: string[]; chosen: Picked[]; for_limited: boolean; left_out: number }
interface Picked { id: string; title: string; type_id: string; type: string }
type Scalar = string | number | boolean | null;
interface Only { property: string; value: Scalar }

const BLANK: Tile = { kind: "number", title: "", width: 1, measure: null, trend: false, object_type_id: null, columns: [], sort: null, descending: false, rows: 10, action: null, text: "" };
/** Which of the values it is. Two that differ can look the same, such as a day from a CSV file and one from Excel. */
const placeOf = (values: unknown[], v: unknown) => { const same = values.findIndex((x) => x === v); return same >= 0 ? same : values.findIndex((x) => show(x) === show(v)); };
const stored = (t: Tile | Shown): Tile => ({ kind: t.kind, title: t.title, width: t.width, measure: t.measure, trend: t.trend, object_type_id: t.object_type_id, columns: t.columns, sort: t.sort, descending: t.descending, rows: t.rows, action: t.action, text: t.text, page: t.page ?? 0, follows: t.follows ?? null, link: t.link ?? null, then: t.then ?? null, opens: t.opens ?? null, query: t.query ?? null, function: t.function ?? null, inputs: t.inputs ?? {}, takes: t.takes ?? null });
const said = (v: Scalar) => (v === null ? "no value" : show(v));

function TileView({ ws, t, formatOf, d, only, day, actions, onPick, onChoose, onAct }: { ws: string; t: Shown; formatOf: ReturnType<typeof useFormats>; d: Dashboard; only: Only[]; day: string; actions: ActionType[]; onPick: (o: Only) => void; onChoose: (type: string, id: string, opens: number | null) => void; onAct: (a: ActionType, oid: string) => void }) {
  const plain = (v: unknown) => (typeof v === "number" ? num(v) : show(v));
  const f = (column: string) => formatOf(t.object_type_id ?? t.about?.object_type_id, column);
  const title = t.title || t.about?.title || (t.kind === "note" ? "" : t.kind === "record" ? t.objects?.[0]?.title ?? "Chosen record" : t.kind === "query" ? t.asked ?? "Saved query" : t.kind === "function" ? t.asked ?? t.function ?? "Function" : t.of_type ?? "Objects");
  const action = actions.find((a) => a.name === t.action);
  const unfiltered = t.not_filtered_by ?? [];
  const pickable = t.kind === "list" && t.objects?.some((o) => d.to_choose.includes(o.type_id) && o.type_id !== t.follows);
  const one = t.kind === "record" ? t.objects?.[0] : undefined;
  return (
    <section className={`panel w${t.width}`} aria-label={title || "Note"} data-testid="tile">
      {title && <div className="panel-head"><h3>{title}</h3>{t.about?.kind === "rule" && t.kind === "list" && (t.total ?? 0) > 0 && <Badge tone={t.about.severity === "high" ? "bad" : t.about.severity === "medium" ? "warn" : ""}>{num(t.total)}</Badge>}</div>}
      <div className="panel-body stack tight">
        {t.problem && <p className="small" style={{ color: "var(--warn)" }}>{t.problem}.</p>}
        {t.kind === "note" && <p style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{t.text}</p>}
        {t.waits_for && <p className="small muted">Choose one from a list of {t.waits_for} to fill this in.</p>}
        {one && <>
          <dl className="kv">{t.columns.map((c, i) => <Fragment key={c}><dt>{c}</dt><dd><Shows v={one.values[i]} f={f(c)} plain={plain} /></dd></Fragment>)}</dl>
          <span className="row wrap">{action?.applies_to.includes(one.type_id) && <button className="btn sm primary" onClick={() => onAct(action, one.id)}>{action.title}</button>}<Link className="small" to={`/w/${ws}/objects/${one.id}`}>Everything about it</Link></span>
        </>}
        {t.kind === "record" && t.objects?.length === 0 && <p className="small muted">Nothing is known about it{day ? " on that day" : " yet"}.</p>}
        {t.result && t.kind === "number" && <>
          <div style={{ fontSize: 28, fontWeight: 600 }}><Shows v={t.result.value} f={t.about?.format} plain={(v) => amount(v, t.about?.percent)} /></div>
          {t.trend && !t.follows && only.length === 0 && !day && t.measure && <Trend ws={ws} name={t.measure} title={title} days={90} fresh={String(t.result.value)} percent={t.about?.percent} format={t.about?.format} onPick={() => undefined} />}
          <p className="xs muted">From {num(t.result.objects_used)} {t.result.objects_used === 1 ? "object" : "objects"}{leftOut(t.result) && `. Left out: ${leftOut(t.result)}`}</p>
        </>}
        {t.answer && (t.answer.rows.length === 1 && t.answer.columns.length === 1 && typeof t.answer.rows[0][0] === "number" ? <div style={{ fontSize: 28, fontWeight: 600 }}>{number(t.answer.rows[0][0])}</div>
          : t.answer.rows.length === 0 ? <p className="small muted">Nothing here.</p> : <AnswerTable ws={ws} answer={t.answer} />)}
        {t.said && <Answered ws={ws} answer={t.said} total={t.said.total} />}
        {t.answer?.more && <p className="xs muted">Showing the first {num(t.answer.rows.length)}.</p>}
        {t.answer?.notes.map((n) => <p key={n} className="xs muted">{n}.</p>)}
        {t.result && t.kind === "chart" && (t.result.groups?.length ? <Groups r={t.result} every={t.about?.group_every} bands={t.about?.group_bands} width={t.about?.group_width} percent={t.about?.percent} format={t.about?.format} onPick={(g) => t.about?.group_by && onPick({ property: t.about.group_by, value: g })} /> : <p className="small muted">Nothing to show.</p>)}
        {t.result?.warning && <p className="small" style={{ color: "var(--warn)" }}>{t.result.warning}.</p>}
        {t.kind === "list" && t.objects && (t.objects.length === 0 ? <p className="small muted">Nothing here.</p> : (
          <div className="table-wrap"><table className="data">
            <thead><tr><th>Name</th>{t.columns.map((c, i) => <th key={c} className={t.objects?.some((o) => typeof o.values[i] === "number") ? "num" : ""}>{c}</th>)}{pickable && <th />}{action && <th />}</tr></thead>
            <tbody>{t.objects.map((o) => (
              <tr key={o.id} aria-current={d.chosen.some((x) => x.id === o.id) || undefined}>
                <td style={{ fontWeight: 500 }}><Link to={`/w/${ws}/objects/${o.id}`}>{o.title}</Link></td>
                {o.values.map((v, i) => <td key={t.columns[i]} className={typeof v === "number" ? "num" : ""}><Shows v={v} f={f(t.columns[i])} plain={plain} /></td>)}
                {pickable && <td>{d.to_choose.includes(o.type_id) && <button className="btn sm" aria-pressed={d.chosen.some((x) => x.id === o.id)} aria-label={`Choose ${o.title}`} onClick={() => onChoose(o.type_id, o.id, t.opens ?? null)}>{d.chosen.some((x) => x.id === o.id) ? "Chosen" : "Choose"}</button>}</td>}
                {action && <td>{action.applies_to.includes(o.type_id) && <button className="btn sm" onClick={() => onAct(action, o.id)}>{action.title}</button>}</td>}
              </tr>
            ))}</tbody>
          </table></div>
        ))}
        {t.kind === "list" && (t.total ?? 0) > (t.objects?.length ?? 0) && <p className="xs muted">Showing {num(t.objects?.length)} of {num(t.total)}.</p>}
        {!!t.columns_left_out && <p className="xs muted">{t.columns_left_out} {t.columns_left_out === 1 ? "column is" : "columns are"} hidden from you or no longer there.</p>}
        {unfiltered.length > 0 && <p className="xs" style={{ color: "var(--warn)" }}>Not filtered by {unfiltered.join(", ")}{t.kind === "query" ? ": a saved query has inputs instead" : t.kind === "function" ? ": a function has inputs instead" : ": these objects do not have it"}.</p>}
      </div>
    </section>
  );
}

/** A type that this one is linked to. `only`: by no other link. `then` and `over`: two links away. `down`: it refers to this one, not the other way round. */
interface Lead { type_id: string; type: string; link: string; link_id: string; only: boolean; then: string | null; over: string; down: boolean }
interface Choices { queries: SavedQuery[]; functions: CodeFunction[]; measures: Measure[]; types: { id: string; name: string; count: number; shared: boolean; properties: { name: string }[]; formulas: string[]; leads: Lead[] }[]; actions: ActionType[] }

/** What the objects of one type are linked to, except their own type, directly and then over one other type. */
function leadsOf(types: ObjectType[], links: LinkType[], id: string): Lead[] {
  const next = (from: string) => links.filter((l) => l.status !== "rejected" && l.source_type_id !== l.target_type_id && [l.source_type_id, l.target_type_id].includes(from)).flatMap((l) => {
    const down = l.target_type_id === from, other = types.find((t) => t.status !== "rejected" && t.id === (down ? l.source_type_id : l.target_type_id));
    return other ? [{ type_id: other.id, type: other.name, link: l.name, link_id: l.id, down }] : [];
  });
  const near = next(id);
  return [...near.map((f) => ({ ...f, only: near.filter((x) => x.type_id === f.type_id).length === 1, then: null, over: "" })),
    ...near.flatMap((a) => next(a.type_id).filter((b) => b.type_id !== id).map((b, _, all) => ({ ...b, type: all.filter((x) => x.type_id === b.type_id).length > 1 ? `${b.type} (${b.link})` : b.type, link: a.link, link_id: a.link_id, then: b.link_id, only: false, over: near.filter((x) => x.type_id === a.type_id).length > 1 ? `${a.type} (${a.link})` : a.type, down: a.down && b.down })))];
}

/** Up to `n` columns that say something: those most of these objects have a value in, and up to two formulas. */
async function columnsOf(ws: string, t: Choices["types"][number], n: number): Promise<string[]> {
  const { items } = await get<{ items: { id: string; title: string; properties: Record<string, unknown> }[] }>(`/workspaces/${ws}/objects?type_id=${t.id}&include_stubs=false&size=50`);
  // A formula is worked out on the object itself, where one that is hidden from this person is left out.
  const some = t.formulas.length ? await Promise.all(items.slice(0, 3).map((o) => get<{ calculated: { name: string; value?: unknown }[] }>(`/workspaces/${ws}/objects/${o.id}`))) : [];
  const formulas = t.formulas.filter((f) => some.some((o) => o.calculated.some((c) => c.name === f && c.value != null))).slice(0, 2), has = (p: string) => items.filter((o) => o.properties[p] != null && o.properties[p] !== "").length;
  const said = t.properties.map((p) => p.name).filter((p) => !t.formulas.includes(p) && has(p) > 0 && items.some((o) => String(o.properties[p] ?? "") !== o.title));
  const most = [...said].sort((a, b) => has(b) - has(a)).slice(0, n - formulas.length);
  return [...said.filter((p) => most.includes(p)), ...formulas];
}

/** A small application about one type: a list to choose from, and a page about the chosen one with what is linked to it. */
async function application(ws: string, type: Choices["types"][number], from: Choices): Promise<Pick<Draft, "name" | "tiles" | "pages">> {
  const near = type.leads.filter((l) => !l.then || (l.down && !type.leads.some((x) => !x.then && x.type_id === l.type_id)))
    .flatMap((l) => { const t = from.types.find((x) => x.id === l.type_id); return t && t.count > 0 ? [{ l, t }] : []; }).slice(0, 5);
  // Seen from the linked objects the way is the other way round.
  const way = (l: Lead) => ({ page: 1, follows: type.id, link: l.then ?? (l.only ? null : l.link_id), then: l.then ? l.link_id : null });
  const numbers = near.flatMap(({ l }) => from.measures.filter((m) => m.kind === "metric" && !m.group_by && !m.problem && m.object_type_id === l.type_id && !m.over && !m.plus?.length && !m.minus?.length).slice(0, 2).map((m): Tile => ({ ...BLANK, measure: m.name, ...way(l) })));
  const [mine, all, ...theirs] = await Promise.all([columnsOf(ws, type, 4), columnsOf(ws, type, 8), ...near.map((x) => columnsOf(ws, x.t, 4))]);
  return { name: `${type.name} desk`, pages: [`All of ${type.name}`.slice(0, 40), `One ${type.name}`.slice(0, 40)], tiles: [
    { ...BLANK, kind: "list", object_type_id: type.id, title: type.name, columns: mine, rows: 25, width: 3, opens: 1 },
    { ...BLANK, kind: "record", object_type_id: type.id, columns: all, width: 3, page: 1 },
    ...numbers.slice(0, 6),
    ...near.map(({ l }, i): Tile => ({ ...BLANK, kind: "list", object_type_id: l.type_id, title: (l.then ? `${l.type}, over ${l.over}` : l.only ? l.type : `${l.type}, ${l.link}`).slice(0, 120), columns: theirs[i], width: 3, ...way(l) })),
  ] };
}

/** A tile has one chosen record and no lists to fill in, so a function that needs more cannot stand on it. */
const onTile = (f: CodeFunction) => canAsk(f) && f.inputs.every((i) => isPlain(i) || i.object_type_id || i.blank && !isList(i)) && f.inputs.filter((i) => i.object_type_id && !i.blank).length < 2;

function EditTile({ tile, pages, from, onKeep, onClose }: { tile: Tile; pages: string[]; from: Choices; onKeep: (t: Tile) => void; onClose: () => void }) {
  const [t, setT] = useState(tile);
  const set = (c: Partial<Tile>) => setT({ ...t, ...c });
  const usable = from.measures.filter((m) => (t.kind === "chart" ? m.group_by : t.kind === "number" ? !m.group_by : true));
  const measure = from.measures.find((m) => m.name === t.measure);
  const type = from.types.find((x) => x.id === (measure?.object_type_id ?? t.object_type_id));
  const props = type?.properties.map((p) => p.name) ?? [];
  const acts = from.actions.filter((a) => type && (a.applies_to.includes(type.id) || a.object_type_id === type.id));
  const leads = type?.leads ?? [];
  const query = from.queries.find((s) => s.id === t.query);
  const [filled, setFilled] = useState<Inputs>(() => Object.fromEntries((query?.inputs ?? plainInputs(from.functions.find((f) => f.name === tile.function))).map((i) => { const v = tile.inputs?.[i.name]; return [i.name, { type: i.type, value: v == null ? "" : typeof v === "boolean" ? (v ? "yes" : "no") : String(v) }]; })));
  const code = from.functions.find((f) => f.name === t.function);
  const clear = (all: { name: string; type: AsKind }[]) => setFilled(Object.fromEntries(all.map((i) => [i.name, { type: i.type, value: "" }])));
  const choose = (s?: SavedQuery) => { clear(s?.inputs ?? []); set({ query: s?.id ?? null, inputs: {}, takes: null, follows: null }); };
  // The input that needs a record gets the chosen one, as nothing else can fill it in.
  const ask = (f?: CodeFunction) => { const r = f?.inputs.find((i) => i.object_type_id && !i.blank); clear(f ? plainInputs(f) : []); set({ function: f?.name ?? null, inputs: {}, takes: r?.name ?? null, follows: r?.object_type_id ?? null }); };
  const inputs = t.kind === "function" ? (code ? plainInputs(code) : []) : (query?.inputs ?? []).map((i) => ({ ...i, blank: i.default !== null }));
  const asks = inputs.filter((i) => i.name !== t.takes), takers = code?.inputs.filter((i) => i.object_type_id) ?? [];
  const keep = () => onKeep(t.kind === "query" || t.kind === "function" ? { ...t, inputs: Object.fromEntries(asks.filter((i) => !isOpen(filled[i.name])).map((i) => [i.name, typed(filled[i.name])])) } : t);
  const ready = t.kind === "query" || t.kind === "function" ? !!(query ?? code) && asks.every((i) => filled[i.name]?.value ? !isOpen(filled[i.name]) : i.blank) : t.kind === "note" ? t.text.trim() : t.kind === "record" ? t.object_type_id : t.measure || (t.kind === "list" && t.object_type_id);
  const about = t.measure ? `m:${t.measure}` : t.object_type_id ? `t:${t.object_type_id}` : "";
  return (
    <Modal title="Tile" onClose={onClose} footer={<><button className="btn" onClick={onClose}>Cancel</button><button className="btn primary" disabled={!ready} onClick={keep}>Done</button></>}>
      <Field label="What to show"><select className="input" value={t.kind} onChange={(e) => setT({ ...BLANK, kind: e.target.value as Kind, title: t.title, page: t.page, width: ["list", "query", "function"].includes(e.target.value) ? 3 : t.width })}>
        <option value="number">One number</option><option value="chart">Bars for each group</option><option value="list">A list of objects</option><option value="record">The record someone chose</option>{(from.queries.length > 0 || t.kind === "query") && <option value="query">The answer of a saved query</option>}{(from.functions.length > 0 || t.kind === "function") && <option value="function">The answer of a function</option>}<option value="note">A note</option></select></Field>
      {t.kind === "note" ? <Field label="Text"><textarea className="input" rows={4} style={{ height: "auto", padding: 8 }} maxLength={2000} value={t.text} onChange={(e) => set({ text: e.target.value })} /></Field> : t.kind === "query" ? <>
        <Field label="Which query"><select className="input" value={t.query ?? ""} onChange={(e) => choose(from.queries.find((s) => s.id === e.target.value))}><option value="">Choose…</option>{from.queries.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select></Field>
        {query?.description && <p className="small muted">{query.description}</p>}
        {query?.inputs.some((i) => i.type === "text") && <Field label="Fill an input with the chosen record (optional)"><select className="input" value={t.takes ? `${t.takes} ${t.follows}` : ""} onChange={(e) => { const [takes, follows] = e.target.value.split(" "); set({ takes: takes || null, follows: follows ?? null }); }}><option value="">No</option>{query.inputs.filter((i) => i.type === "text").flatMap((i) => from.types.filter((x) => !x.shared && x.count > 0).map((x) => <option key={i.name + x.id} value={`${i.name} ${x.id}`}>:{i.name} is the _id of the chosen {x.name}</option>))}</select></Field>}
        {query && asks.length > 0 && <InputFields names={asks.map((i) => i.name)} saved={query.inputs} inputs={filled} onChange={setFilled} />}
        <Field label="Rows"><select className="input" value={t.rows} onChange={(e) => set({ rows: Number(e.target.value) })}>{[5, 10, 25, 50].map((n) => <option key={n}>{n}</option>)}</select></Field>
      </> : t.kind === "function" ? <>
        <Field label="Which function"><select className="input" value={t.function ?? ""} onChange={(e) => ask(from.functions.find((f) => f.name === e.target.value))}><option value="">Choose…</option>{from.functions.map((f) => <option key={f.name} value={f.name}>{f.use}</option>)}</select></Field>
        {code?.about && <p className="small muted">{code.about}</p>}
        {takers.length > 0 && <Field label="The chosen record goes into"><select className="input" value={t.takes ?? ""} onChange={(e) => { const i = takers.find((x) => x.name === e.target.value); set({ takes: i?.name ?? null, follows: i?.object_type_id ?? null }); }}>{takers.every((i) => i.blank) && <option value="">None</option>}{takers.filter((i) => !i.blank || takers.every((x) => x.blank)).map((i) => <option key={i.name} value={i.name}>{i.name}, the chosen {from.types.find((x) => x.id === i.object_type_id)?.name}</option>)}</select></Field>}
        {code && asks.length > 0 && <InputFields names={asks.map((i) => i.name)} saved={asks} mark="" inputs={filled} onChange={setFilled} />}
        {code?.gives?.startsWith("list of ") && <Field label="Rows"><select className="input" value={t.rows} onChange={(e) => set({ rows: Number(e.target.value) })}>{[5, 10, 25, 50].map((n) => <option key={n}>{n}</option>)}</select></Field>}
      </> : (
        <Field label={t.kind === "list" ? "Which objects" : t.kind === "record" ? "Of which type" : "Metric or rule"}><select className="input" value={about} onChange={(e) => { const v = e.target.value; set({ measure: v.startsWith("m:") ? v.slice(2) : null, object_type_id: v.startsWith("t:") ? v.slice(2) : null, columns: [], sort: null, action: null, follows: null, link: null, then: null }); }}>
          <option value="">Choose…</option>
          {t.kind !== "record" && <optgroup label="Metrics and rules">{usable.map((m) => <option key={m.name} value={`m:${m.name}`}>{m.title}</option>)}</optgroup>}
          {(t.kind === "list" || t.kind === "record") && <optgroup label={t.kind === "list" ? "All objects of a type" : "Types"}>{from.types.filter((x) => t.kind === "list" || !x.shared).map((x) => <option key={x.id} value={`t:${x.id}`}>{x.name}</option>)}</optgroup>}
        </select></Field>
      )}
      {t.kind === "chart" && usable.length === 0 && <p className="small muted">No metric is split into groups yet. Make one on the Metrics and rules page with “Split by”.</p>}
      {t.kind === "number" && <label className="check small"><input type="checkbox" checked={t.trend} onChange={(e) => set({ trend: e.target.checked })} /> Show how it moved</label>}
      {t.kind !== "note" && t.kind !== "record" && t.kind !== "query" && t.kind !== "function" && leads.length > 0 && <Field label="Only those linked to a chosen record (optional)"><select className="input" value={t.follows ? leads.findIndex((l) => l.type_id === t.follows && l.then === (t.then ?? null) && (l.only || l.link_id === t.link)) : ""} onChange={(e) => { const l = leads[Number(e.target.value)]; set(e.target.value === "" ? { follows: null, link: null, then: null } : { follows: l.type_id, link: l.only ? null : l.link_id, then: l.then }); }}><option value="">No, all of them</option>{leads.map((l, i) => <option key={i} value={i}>The chosen {l.type}{l.then ? `, over ${l.over}` : l.only ? "" : `, by ${l.link}`}</option>)}</select></Field>}
      {t.kind === "list" && pages.length > 1 && <Field label="Choosing one goes to"><select className="input" value={t.opens ?? ""} onChange={(e) => set({ opens: e.target.value === "" ? null : Number(e.target.value) })}><option value="">The same page</option>{pages.map((p, i) => <option key={p} value={i}>{p}</option>)}</select></Field>}
      {(t.kind === "list" || t.kind === "record") && props.length > 0 && <>
        <fieldset className="field choices"><legend className="small">Columns (up to 8)</legend><div className="row wrap">{props.map((p) => <label key={p} className="check small"><input type="checkbox" checked={t.columns.includes(p)} disabled={!t.columns.includes(p) && t.columns.length >= 8} onChange={(e) => set({ columns: e.target.checked ? [...t.columns, p] : t.columns.filter((x) => x !== p) })} /> {p}</label>)}</div></fieldset>
        {t.kind === "list" && <div className="row wrap">
          <Field label="Sort by"><select className="input" value={t.sort ?? ""} onChange={(e) => set({ sort: e.target.value || null })}><option value="">Name</option>{props.map((p) => <option key={p}>{p}</option>)}</select></Field>
          {t.sort && <label className="check small"><input type="checkbox" checked={t.descending} onChange={(e) => set({ descending: e.target.checked })} /> Largest first</label>}
          <Field label="Rows"><select className="input" value={t.rows} onChange={(e) => set({ rows: Number(e.target.value) })}>{[5, 10, 25, 50].map((n) => <option key={n}>{n}</option>)}</select></Field>
        </div>}
        {acts.length > 0 && <Field label={t.kind === "record" ? "Action (optional)" : "Action next to each one (optional)"}><select className="input" value={t.action ?? ""} onChange={(e) => set({ action: e.target.value || null })}><option value="">None</option>{acts.map((a) => <option key={a.name} value={a.name}>{a.title}</option>)}</select></Field>}
      </>}
      <div className="row wrap">
        <Field label="Title (optional)"><input className="input" value={t.title} maxLength={120} placeholder={query?.name ?? code?.use ?? measure?.title} onChange={(e) => set({ title: e.target.value })} /></Field>
        <Field label="Width"><select className="input" value={t.width} onChange={(e) => set({ width: Number(e.target.value) as 1 | 2 | 3 })}><option value={1}>One third</option><option value={2}>Two thirds</option><option value={3}>Full</option></select></Field>
        {pages.length > 1 && <Field label="Page"><select className="input" value={t.page ?? 0} onChange={(e) => set({ page: Number(e.target.value) })}>{pages.map((p, i) => <option key={p} value={i}>{p}</option>)}</select></Field>}
      </div>
    </Modal>
  );
}

interface Draft { id: string | null; name: string; version: number | null; tiles: Tile[]; filters: string[]; pages: string[]; for_limited: boolean; folder_id: string | null }

function Editor({ ws, start, from, owner, folders, loose, onSaved, onClose }: { folders: Folders; loose: boolean; ws: string; start: Draft; owner: boolean; from: Choices; onSaved: (id: string) => void; onClose: () => void }) {
  const [d, setD] = useState(start);
  const [at, setAt] = useState<number | null>(null); // the tile that is open; the length means a new one
  const { run, busy } = useAction();
  const [page, setPage] = useState(0);
  const drafted = !!draftOf(ws); // folders are not part of a draft, and moving it would change who sees the dashboard now
  const here = d.tiles.map((t, i) => ({ t, i })).filter((x) => (x.t.page ?? 0) === page);
  const swap = (a: number, b: number) => { const tiles = [...d.tiles]; [tiles[a], tiles[b]] = [tiles[b], tiles[a]]; setD({ ...d, tiles }); };
  const addPage = () => { const pages = d.pages.length ? d.pages : ["Page 1"]; let n = pages.length + 1; while (pages.includes(`Page ${n}`)) n += 1; setD({ ...d, pages: [...pages, `Page ${n}`] }); setPage(pages.length); };
  // Its tiles go to the page before it, so that nothing is lost by a wrong click.
  const dropPage = () => { const after = (p: number) => (p >= page && p > 0 ? p - 1 : p); setD({ ...d, pages: d.pages.length === 2 ? [] : d.pages.filter((_, i) => i !== page), tiles: d.tiles.map((t) => ({ ...t, page: after(t.page ?? 0), opens: d.pages.length === 2 || t.opens === page || t.opens == null ? null : after(t.opens) })) }); setPage(after(page)); };
  const typeOf = (t: Tile) => from.types.find((x) => x.id === (from.measures.find((m) => m.name === t.measure)?.object_type_id ?? t.object_type_id));
  const props = Array.from(new Set(d.tiles.flatMap((t) => typeOf(t)?.properties.map((p) => p.name) ?? []))).sort();
  const filters = d.filters.filter((f) => props.includes(f));
  const says = (t: Tile) => t.kind === "note" ? t.text : t.kind === "query" ? t.title || from.queries.find((s) => s.id === t.query)?.name || "A saved query that is gone" : t.kind === "function" ? t.title || from.functions.find((f) => f.name === t.function)?.use || `${t.function}, which cannot be asked here`: t.kind === "record" ? t.title || `The chosen ${typeOf(t)?.name}` : t.title || from.measures.find((m) => m.name === t.measure)?.title || typeOf(t)?.name || t.measure || "Something that a label hides from you";
  const save = () => { const body = { name: d.name.trim(), tiles: d.tiles, filters, pages: d.pages.map((p) => p.trim()), version: d.version, for_limited: d.for_limited }; run(async () => {
    const into = !drafted && d.folder_id !== (d.id ? start.folder_id : null) ? `?folder_id=${d.folder_id ?? ""}` : "";
    return d.id ? put<{ id: string }>(`/workspaces/${ws}/dashboards/${d.id}${into}`, body) : post<{ id: string }>(`/workspaces/${ws}/dashboards${into}`, body);
  }, "Dashboard saved").then((r) => { if (r) onSaved(r.id); }); };
  return (
    <div className="stack">
      <div className="row between wrap">
        <Field label="Name"><input className="input" value={d.name} maxLength={80} onChange={(e) => setD({ ...d, name: e.target.value })} /></Field>
        {folders.items.length > 0 && <Field label="Folder"><select className="input" disabled={drafted} value={drafted && !d.id ? "" : d.folder_id ?? ""} onChange={(e) => setD({ ...d, folder_id: e.target.value || null })}>
          {(loose || drafted) && <option value="">None</option>}{folders.items.filter((f) => f.may_change).map((f) => <option key={f.id} value={f.id}>{f.path}{f.covered.length ? ` (${f.covered.join(", ")})` : ""}</option>)}
        </select>{drafted && <span className="xs muted">Choose it when the draft is done</span>}</Field>}
        <span className="row"><button className="btn" onClick={onClose}>Cancel</button><button className="btn primary" disabled={busy || !d.name.trim()} onClick={save}>Save dashboard</button></span>
      </div>
      {!d.id && d.tiles.length === 0 && from.types.some((t) => t.count > 0 && t.leads.length > 0) && (
        <div className="panel"><div className="panel-body stack tight">
          <strong>Start with a small application</strong>
          <p className="small muted">Choose a type. You get a list to choose from, and a page about the chosen one with what is linked to it. You can change all of it before you save.</p>
          <div className="row wrap">{from.types.filter((t) => t.count > 0 && t.leads.length > 0).slice(0, 12).map((t) => <button key={t.id} className="btn sm" disabled={busy} onClick={() => void run(async () => { const a = await application(ws, t, from); setD((now) => (now.tiles.length || now.pages.length ? now : { ...now, ...a, name: now.name || a.name })); setPage(0); })}>{t.name}</button>)}</div>
        </div></div>
      )}
      <div className="row wrap" role="group" aria-label="Pages">
        {d.pages.map((p, i) => <button key={i} className={`btn sm ${i === page ? "primary" : ""}`} aria-pressed={i === page} onClick={() => setPage(i)}>{p || "Unnamed"}</button>)}
        {d.pages.length < 6 && <button className="btn sm ghost" onClick={addPage}><Plus size={13} /> Add a page</button>}
        {d.pages.length > 0 && <label className="row small"><span>Page name</span><input className="input" style={{ width: 180 }} value={d.pages[page] ?? ""} maxLength={40} onChange={(e) => setD({ ...d, pages: d.pages.map((p, i) => (i === page ? e.target.value : p)) })} /></label>}
        {d.pages.length > 0 && <button className="btn sm icon ghost" aria-label={`Remove page ${d.pages[page]}`} title="Its tiles move to the page before it" onClick={dropPage}><Trash2 size={13} /></button>}
      </div>
      <div className="tiles">
        {here.map(({ t, i }, at) => (
          <section key={i} className={`panel w${t.width}`} aria-label={`Tile ${i + 1}`}>
            <div className="panel-body stack tight">
              <strong className="truncate">{says(t)}</strong>
              <span className="xs muted">{{ number: "One number", chart: "Bars for each group", list: "List of objects", record: "One chosen record", query: "Answer of a saved query", function: "Function", note: "Note" }[t.kind]}{t.follows && `, of the chosen ${from.types.find((x) => x.id === t.follows)?.name ?? "record"}`}</span>
              <span className="row wrap">
                <button className="btn sm icon" aria-label={`Move tile ${i + 1} earlier`} disabled={at === 0} onClick={() => swap(i, here[at - 1].i)}><ArrowLeft size={13} /></button>
                <button className="btn sm icon" aria-label={`Move tile ${i + 1} later`} disabled={at === here.length - 1} onClick={() => swap(i, here[at + 1].i)}><ArrowRight size={13} /></button>
                <button className="btn sm icon" aria-label={`Edit tile ${i + 1}`} onClick={() => setAt(i)}><Pencil size={13} /></button>
                <button className="btn sm icon" aria-label={`Remove tile ${i + 1}`} onClick={() => setD({ ...d, tiles: d.tiles.filter((_, j) => j !== i) })}><Trash2 size={13} /></button>
              </span>
            </div>
          </section>
        ))}
      </div>
      {here.length < 16 && <button className="btn" style={{ alignSelf: "flex-start" }} onClick={() => setAt(d.tiles.length)}><Plus size={14} /> Add a tile</button>}
      {props.length > 0 && <fieldset className="field choices"><legend className="small">People can filter by (up to 5)</legend><div className="row wrap">{props.map((p) => <label key={p} className="check small"><input type="checkbox" checked={filters.includes(p)} disabled={!filters.includes(p) && filters.length >= 5} onChange={(e) => setD({ ...d, filters: e.target.checked ? [...filters, p] : filters.filter((x) => x !== p) })} /> {p}</label>)}</div></fieldset>}
      {owner && <div>
        <label className="check small"><input type="checkbox" checked={d.for_limited} onChange={(e) => setD({ ...d, for_limited: e.target.checked })} /> People who see only some records can open it too</label>
        {d.for_limited && <p className="xs muted">They get their own numbers, over the records they see. A tile that uses more than those is left out for them. The names of the pages and what you write in notes and titles, they read as it is. Only owners can change this dashboard then.</p>}
      </div>}
      {at !== null && <EditTile tile={d.tiles[at] ?? { ...BLANK, page }} pages={d.pages} from={from} onClose={() => setAt(null)} onKeep={(t) => { setD({ ...d, tiles: at < d.tiles.length ? d.tiles.map((x, j) => (j === at ? t : x)) : [...d.tiles, t] }); setAt(null); }} />}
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
  const own = workspaces.find((w) => w.id === ws), limited = own?.limited ?? false, owner = own?.role === "owner";
  const editor = (own?.role ?? "viewer") !== "viewer" && !limited; // of what is in no folder, or in one without a team of its own
  const all = useApi<{ items: { id: string; name: string; folder_id: string | null; may_change: boolean }[] }>(`/workspaces/${ws}/dashboards`, [ws]);
  const id = did ?? all.data?.items[0]?.id;
  const folders = useFolders(ws, limited);
  const canEdit = editor || folders.items.some((f) => f.may_change), listed = all.data?.items.find((x) => x.id === id);
  const pathOf = (f: string | null) => { const at = folders.items.find((x) => x.id === f); return at ? `${at.path} / ` : ""; };
  let only: Only[] = [];
  try { only = JSON.parse(q.get("only") ?? "[]") as Only[]; } catch { /* a link that was cut off */ }
  const day = q.get("on") ?? "";
  let of: Record<string, string> = {};
  try { of = JSON.parse(q.get("of") ?? "{}") as Record<string, string>; } catch { /* the same */ }
  const page = Number(q.get("page")) || 0;
  const state = useApi<Dashboard>(id ? `/workspaces/${ws}/dashboards/${id}?only=${encodeURIComponent(JSON.stringify(only))}${day ? `&on=${day}` : ""}${page ? `&page=${page}` : ""}&of=${encodeURIComponent(JSON.stringify(of))}` : null, [ws, id, q.toString()]);
  const formatOf = useFormats(ws, state.data);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [acting, setActing] = useState<{ a: ActionType; oid: string } | null>(null);
  const measures = useApi<{ items: Measure[] }>(canEdit ? `/workspaces/${ws}/measures` : null, [ws]);
  const onto = useApi<{ object_types: ObjectType[]; interfaces: Interface[]; link_types: LinkType[] }>(canEdit ? `/workspaces/${ws}/ontology` : null, [ws]);
  const actions = useApi<{ role: string; items: ActionType[] }>(canEdit ? `/workspaces/${ws}/action-types` : null, [ws]);
  const queries = useApi<{ items: SavedQuery[] }>(canEdit ? `/workspaces/${ws}/sql/saved` : null, [ws]);
  const written = useApi<{ items: CodeFunction[] }>(canEdit ? `/workspaces/${ws}/functions` : null, [ws]);
  const { run, busy } = useAction();
  useOnEvents(state.reload, 3000);
  const from: Choices = {
    queries: (queries.data?.items ?? []).filter((s) => !s.problem),
    functions: (written.data?.items ?? []).filter(onTile),
    measures: measures.data?.items ?? [],
    types: [...(onto.data?.object_types ?? []).filter((t) => t.status !== "rejected").map((t) => ({ id: t.id, name: t.name, count: t.object_count, shared: false, properties: [...t.properties, ...t.formulas.filter((f) => !f.problem)], formulas: t.formulas.filter((f) => !f.problem).map((f) => f.name), leads: leadsOf(onto.data?.object_types ?? [], onto.data?.link_types ?? [], t.id) })), ...(onto.data?.interfaces ?? []).filter((i) => !i.problem).map((i) => ({ id: i.id, name: i.name, count: 0, shared: true, properties: i.properties, formulas: [], leads: [] }))],
    actions: (actions.data?.items ?? []).filter((a) => !a.problem && a.starts_from === "object" && (a.required_role === "editor" || actions.data?.role === "owner")),
  };
  const go = (o: Only[], on = day, to = page, who = of) => setQ({ ...(o.length ? { only: JSON.stringify(o) } : {}), ...(on ? { on } : {}), ...(to ? { page: String(to) } : {}), ...(Object.keys(who).length ? { of: JSON.stringify(who) } : {}) });
  const forget = (type: string) => go(only, day, page, Object.fromEntries(Object.entries(of).filter(([k]) => k !== type)));
  const pick = (o: Only) => go([...only.filter((x) => x.property !== o.property), o]);
  const drop = (p: string) => go(only.filter((x) => x.property !== p));
  const blank = (name: string, tiles: Tile[]): Draft => ({ id: null, name, version: null, tiles, filters: [], pages: [], for_limited: false, folder_id: editor ? null : folders.items.find((f) => f.may_change)?.id ?? null });
  const ready = !!measures.data && !!onto.data && !!queries.data && !!written.data;
  const ideas = starter(from.measures);
  return (
    <>
      <PageHead title={draft ? (draft.id ? "Edit dashboard" : "New dashboard") : state.data?.name ?? "Dashboards"} sub={limited ? "Numbers and lists over the records you see." : "Put your numbers, lists and notes on a page, or build a small application with several. Everyone sees their own numbers, worked out when they open it."}
        actions={!draft && <>{editor && <DraftButton ws={ws} />}
          {(all.data?.items.length ?? 0) > 1 && <select className="input" style={{ width: 200 }} aria-label="Dashboard" value={id} onChange={(e) => nav(`/w/${ws}/dashboards/${e.target.value}`)}>{all.data?.items.map((x) => <option key={x.id} value={x.id}>{pathOf(x.folder_id)}{x.name}</option>)}</select>}
          {listed?.may_change && state.data && id && (owner || !state.data.for_limited) && <button className="btn" disabled={!ready} onClick={() => { const d = state.data; if (d) setDraft({ id: d.id, name: d.name, version: d.version, tiles: d.tiles.map(stored), filters: d.filters.map((f) => f.property), pages: d.pages, for_limited: d.for_limited, folder_id: listed.folder_id }); }}><Pencil /> Edit</button>}
          {listed?.may_change && state.data && id && (owner || !state.data.for_limited) && <button className="btn icon ghost" aria-label={`Delete ${state.data.name}`} disabled={busy} onClick={() => run(() => del(`/workspaces/${ws}/dashboards/${id}`), "Dashboard deleted").then((r) => { if (r) { nav(`/w/${ws}/dashboards`); all.reload(); } })}><Trash2 /></button>}
          {canEdit && <button className="btn primary" disabled={!ready} onClick={() => setDraft(blank("", []))}><Plus /> New dashboard</button>}
        </>} />
      {draft ? <Editor ws={ws} start={draft} from={from} owner={owner} folders={folders} loose={editor} onClose={() => setDraft(null)} onSaved={(saved) => { setDraft(null); all.reload(); folders.reload(); state.reload(); nav(`/w/${ws}/dashboards/${saved}`); }} /> : (
        <Async state={all}>{(list) => list.items.length === 0 ? (
          <div className="panel"><Empty title="No dashboards yet">
            <p>{canEdit ? "A dashboard shows your metrics, the lists that need attention and your own notes on one page." : limited ? "An owner of this workspace can open one to you." : "An editor of this workspace can make one."}</p>
            {canEdit && ideas.length > 0 && <button className="btn primary" onClick={() => setDraft(blank("Our numbers", ideas))}><Sparkles size={14} /> Start from your {ideas.length} {ideas.length === 1 ? "metric" : "metrics and rules"}</button>}
            {canEdit && ready && ideas.length === 0 && <Link className="btn primary" to={`/w/${ws}/measures`}>Define a metric first</Link>}
          </Empty></div>
        ) : (
          <Async state={state}>{(d) => {
            const loose = only.filter((o) => !d.filters.some((f) => f.property === o.property));
            return (
              <div className="stack" style={{ opacity: state.loading ? 0.6 : 1 }}>
                {d.pages.length > 1 && <Tabs label="Pages" value={String(d.page)} onChange={(p) => go(only, day, Number(p))} tabs={d.pages.map((p, i) => ({ id: String(i), label: p }))} />}
                <div className="row wrap" role="group" aria-label="Filters">
                  {d.chosen.map((x) => <button key={x.type_id} className="btn sm" aria-label={`Stop showing ${x.title}`} onClick={() => forget(x.type_id)}>{x.type}: {x.title} <X size={12} /></button>)}
                  {d.filters.map((f) => {
                    const now = only.find((o) => o.property === f.property);
                    const i = now ? (now.value === null ? "none" : String(placeOf(f.values, now.value))) : "";
                    return <label key={f.property} className="row small"><span>{f.property}</span><select className="input" style={{ maxWidth: 200 }} value={i} onChange={(e) => (e.target.value === "" ? drop(f.property) : pick({ property: f.property, value: e.target.value === "none" ? null : f.values[Number(e.target.value)] as Scalar }))}><option value="">All</option>{f.values.map((v, k) => <option key={k} value={k}>{f.values.some((o, j) => j !== k && show(o) === show(v)) ? String(v) : show(v)}</option>)}<option value="none">No value</option></select></label>;
                  })}
                  {loose.map((o) => <button key={o.property} className="btn sm" aria-label={`Stop filtering by ${o.property}`} onClick={() => drop(o.property)}>{o.property}: {said(o.value)} <X size={12} /></button>)}
                  {!limited && <label className="row small"><span>As known at the end of</span><input type="date" className="input" value={day} max={new Date().toISOString().slice(0, 10)} onChange={(e) => go(only, e.target.value)} /></label>}
                  {(only.length > 0 || day) && <button className="btn sm ghost" onClick={() => go([], "")}>Clear</button>}
                </div>
                {d.tiles.every((t) => (t.page ?? 0) !== d.page) ? <div className="panel"><Empty title="This page is empty">{listed?.may_change && <p>Choose Edit to add a tile.</p>}</Empty></div> : (
                  <div className="tiles">{d.tiles.map((t, i) => (t.page ?? 0) === d.page && <TileView key={i} ws={ws} t={t} formatOf={formatOf} d={d} only={only} day={day} actions={from.actions} onPick={pick} onChoose={(type, oid, opens) => go(only, day, opens ?? d.page, { ...of, [type]: oid })} onAct={(a, oid) => setActing({ a, oid })} />)}</div>
                )}
                {d.left_out > 0 && <p className="small muted">{d.left_out === 1 ? "One tile is" : `${num(d.left_out)} tiles are`} left out here, because {d.left_out === 1 ? "it uses" : "they use"} more than the records you see.</p>}
              </div>
            );
          }}</Async>
        )}</Async>
      )}
      {acting && <RunAction ws={ws} oid={acting.oid} action={acting.a} onDone={state.reload} onClose={() => setActing(null)} />}
    </>
  );
}
