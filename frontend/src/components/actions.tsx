import { Fragment, useEffect, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { Check, Plus, Trash2, Undo2, X } from "lucide-react";
import { del, draftOf, get, post, put, qs, type NodeView } from "../api";
import { Async, Badge, Empty, Field, Modal, TypeChip, useAction, useApi, useToast, type Loaded } from "./ui";
import { show, stamp } from "../format";
import { waysFrom } from "../ways";
import type { Interface } from "./interfaces";
import type { SavedQuery } from "./savedsql";
import { condBody, condReady, ConditionFields, condWords, NONE, OPS, right, type Case, type Cond, type Condition, type Readable } from "./conditions";
import { PickFitting, useForm } from "./forms";
import { entriesOf, fileOf, filesOf, UploadFile, UploadFiles, WaitingFile } from "./attached";
import { asksIn, ChooseFolder, Place, useFolders, type Folders } from "./folders";

type ParamType = "text" | "number" | "date" | "boolean" | "choice" | "object" | "file";
export interface Parameter { name: string; label: string; type: ParamType; several?: boolean; help?: string; section?: string; required: boolean; choices: string[]; object_type_id: string | null;
  start?: { value?: unknown; property?: string; special?: "today" | "submitted_by" }; asked_if?: Condition[]; only?: Condition[] }
interface CheckDef extends Case { message: string; either?: Case[] }
interface Edit { op: "set_property" | "add_link" | "remove_link" | "set_linked" | "create_object" | "delete_object" | "by_function"; key?: string | null; if_exists?: "change" | null; values?: { property: string; parameter?: string | null; lookup?: string | null; value?: unknown; special?: "today" | "submitted_by" | null }[]; link_type_id?: string; object_type_id?: string; only_if?: { property: string; op: string; value?: unknown } | null; property?: string; parameter?: string | null; lookup?: string | null; value?: unknown; special?: "today" | "submitted_by" | null; name?: string; each?: { function: string } | null }
export interface ActionType {
  id: string; name: string; title: string; description: string; object_type_id: string; object_type: string | null; version: number;
  applies_to: string[]; applies_to_names: string[]; left_out: string[]; problem: string | null;
  also_changes: { type: string | null; property: string; link: string | null; then: { type: string | null; link: string | null } | null }[]; creates: { type: string | null; link: string | null; properties: string[]; or_changes: string | null }[];
  starts_from: "object" | "nothing"; deletes: boolean; unlinks: { link: string; type: string | null; parameter: string }[];
  lookups?: { name: string; label: string; query?: string; chosen?: string; property?: string; type: string }[];
  by_function?: { name: string; about: string } | null;  // a function in code decides everything that changes
  notify?: { to?: "submitted_by" | "editors" | "owners" | null; members?: string[]; property?: string; message: string }[];
  parameters: Parameter[]; checks: CheckDef[]; edits: Edit[]; required_role: "editor" | "owner"; requires_approval: boolean;
  folder_id?: string | null; may_change?: boolean; may_ask?: boolean;  // in the list of them: an owner changes it, and the team of its folder asks an owner
}
export interface ActionRun {
  id: string; action_name: string; object_id: string; object_title: string | null; parameters: Record<string, unknown>; status: "waiting" | "applied" | "rejected" | "undone" | "withdrawn";
  submitted_by: string; via: "app" | "agent" | "rule"; note: string; created_at: string; decided_at: string | null;
  effects: { op: string; object_id?: string; title?: string; type?: string }[]; together: string | null; names: Record<string, string>;
}
interface LinkInfo { id: string; name: string; source_type_id: string; target_type_id: string; status: string }
interface TypeInfo { id: string; name: string; status: string; key_property: string | null; properties: { name: string }[] }

export function PickObject({ ws, typeId, exclude, onPick, label }: { ws: string; typeId?: string; exclude: string; onPick: (n: NodeView) => void; label: string }) {
  const [q, setQ] = useState("");
  const [res, setRes] = useState<NodeView[] | null>(null);
  const { run } = useAction();
  const search = () => run(() => get<{ items: NodeView[] }>(`/workspaces/${ws}/objects${qs({ q, type_id: typeId, size: 20 })}`))
    .then((r) => { if (r) setRes(r.items.filter((x) => x.id !== exclude)); });
  return (
    <div className="stack tight">
      <div className="row">
        <input className="input grow" placeholder={label} value={q} onChange={(e) => setQ(e.target.value)} aria-label={label}
          onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); search(); } }} />
        <button type="button" className="btn" onClick={search}>Search</button>
      </div>
      {res && (res.length === 0 ? <p className="small muted">No matching objects.</p> : (
        <div className="stack tight" style={{ maxHeight: 240, overflow: "auto" }}>
          {res.map((n) => (
            <button type="button" key={n.id} className="btn" style={{ justifyContent: "space-between" }} onClick={() => onPick(n)}>
              <span className="truncate">{n.title}</span><TypeChip name={n.type} />
            </button>
          ))}
        </div>
      ))}
    </div>
  );
}

export const human = (s: string) => { const t = s.replace(/([a-z])([A-Z])/g, (_, a: string, b: string) => `${a} ${b.toLowerCase()}`).replace(/_/g, " "); return t.charAt(0).toUpperCase() + t.slice(1); };

const several = (v: unknown): unknown[] => (Array.isArray(v) ? v : v === undefined || v === null || v === "" ? [] : [v]);

/** An input that takes a list. It is undefined while nothing is in it, so a required one still counts as missing. */
function SeveralValues({ p, value, set }: { p: Parameter; value: unknown; set: (v: unknown) => void }) {
  const has = several(value).map(String);
  const put = (next: string[]) => set(next.some((x) => x.trim()) ? next : undefined);
  if (p.type === "choice") return <div className="row wrap">{p.choices.map((c) => <label key={c} className="check"><input type="checkbox" checked={has.includes(c)} onChange={(e) => put(p.choices.filter((x) => (x === c ? e.target.checked : has.includes(x))))} /> {c}</label>)}</div>;
  if (p.type === "date") return <div className="row wrap">{[...has, ""].map((d, i) => <input key={i} className="input" style={{ width: 160 }} type="date" aria-label={i < has.length ? `Date ${i + 1}` : "Another date"} value={d} onChange={(e) => put(e.target.value ? [...has.slice(0, i), e.target.value, ...has.slice(i + 1)] : has.filter((_, j) => j !== i))} />)}</div>;
  return <><textarea className="input" rows={3} value={has.join("\n")} onChange={(e) => put(e.target.value.split("\n"))} /><span className="small muted">One on each line</span></>;
}

/** One input of an action, other than a linked object or a file. */
export function ValueInput({ p, value, set }: { p: Parameter; value: unknown; set: (v: unknown) => void }) {
  if (p.several) return <SeveralValues p={p} value={value} set={set} />;
  const text = value === undefined ? "" : String(value);
  return p.type === "choice" || p.type === "boolean" ? (
    <select className="input" value={text} onChange={(e) => set(p.type === "boolean" && e.target.value ? e.target.value === "true" : e.target.value)}>
      <option value="">Choose…</option>
      {p.type === "boolean" ? <><option value="true">Yes</option><option value="false">No</option></> : p.choices.map((c) => <option key={c}>{c}</option>)}
    </select>
  ) : <input className="input" type={p.type === "date" ? "date" : "text"} inputMode={p.type === "number" ? "decimal" : undefined} value={text} onChange={(e) => set(e.target.value)} />;
}

/** The same with its label. Several boxes belong to a group, as one label can only be about one of them. */
export function InputField({ label, ...x }: { label: string; p: Parameter; value: unknown; set: (v: unknown) => void }) {
  const boxes = x.p.several && (x.p.type === "choice" || x.p.type === "date");
  return boxes ? <div className="field" role="group" aria-label={label}><span>{label}</span><ValueInput {...x} /></div> : <Field label={label}><ValueInput {...x} /></Field>;
}

/** The inputs that are asked for, under their headings and with what is said next to each. A heading counts for the inputs after it too, also when its own is not asked for. */
export function Asked({ action, asked, children }: { action: ActionType; asked: Parameter[]; children: (p: Parameter) => ReactNode }) {
  let under = "", shown = "";
  return <>{action.parameters.map((p) => {
    under = p.section || under;
    const now = asked.find((x) => x.name === p.name);
    if (!now) return null;
    const heading = under !== shown; shown = under;
    return <div key={p.name} className="stack tight">
      {heading && <h3 style={{ margin: "8px 0 0" }}>{under}</h3>}
      {children(now)}
      {p.help && <span className="small muted">{p.help}</span>}
    </div>;
  })}</>;
}

const TYPE = "_type";  // the input that says which type of an interface a new record is

/** The form a person fills in to run an action, built from its parameters. Without `oid` for one that starts from nothing. */
export function RunAction({ ws, oid, action, onDone, onClose }: { ws: string; oid?: string; action: ActionType; onDone: () => void; onClose: () => void }) {
  const [values, setValues] = useState<Record<string, unknown>>({});
  const [picked, setPicked] = useState<Record<string, string>>({});
  const [uploading, setUploading] = useState<Record<string, boolean>>({});
  const [note, setNote] = useState("");
  const [key] = useState(() => `web-${crypto.randomUUID()}`);
  const { run, busy } = useAction();
  const set = (name: string, v: unknown) => setValues((prev) => ({ ...prev, [name]: v === "" ? undefined : v }));
  const which = action.starts_from === "nothing" && action.object_type_id.startsWith("if_");
  const form = useForm(ws, action, oid, values);
  const sent: Record<string, unknown> = { ...(values[TYPE] ? { [TYPE]: values[TYPE] } : {}), ...form.sent };
  const missing = [...(which && !values[TYPE] ? [TYPE] : []), ...form.missing, ...(form.ready ? [] : ["form"])];
  // The run is tied to the linked records shown here: it waits for the list, and the server refuses it if the list changed.
  const others = action.also_changes.length > 0;
  const given = action.parameters.filter((p) => (!p.required || p.asked_if?.length) && sent[p.name] !== undefined).map((p) => `&given=${p.name}`).join("");
  const plan = useApi<LinkedPlan>(others ? `/workspaces/${ws}/action-types/${action.name}/linked${qs({ object_id: oid })}${given}` : null);
  // The same for a value that is looked up: it is shown first, and the server refuses it if it changed.
  const shares = action.edits.some((e) => e.each);  // a function gives each linked record its own value
  const looks = !!action.lookups?.length || shares || !!action.by_function;
  const [asked, setAsked] = useState<string>();
  const wanted = JSON.stringify({ object_id: oid, parameters: sent });
  useEffect(() => { const t = setTimeout(() => setAsked(wanted), 400); return () => clearTimeout(t); }, [wanted]);
  const found = useApi<WorkedOut>(looks && asked && missing.length === 0 ? `/workspaces/${ws}/action-types/${action.name}/worked-out` : null, [], asked);
  // And for a record that may be there already: whether it is changed or created is shown first.
  const either = action.creates.some((c) => c.or_changes);
  const fits = useApi<Fits>(either && asked && missing.length === 0 ? `/workspaces/${ws}/action-types/${action.name}/fits` : null, [], asked);
  const unsure = asked !== wanted || fits.loading || fits.answers !== wanted;
  const stale = asked !== wanted || found.loading || found.answers !== wanted;
  const waiting = (others && (plan.loading || !!plan.error || !plan.data)) || (looks && (stale || !!found.error || !!found.data?.refused)) || (either && (unsure || !!fits.error || !!fits.data?.refused));
  const submit = () => run(() => post(`/workspaces/${ws}/action-types/${action.name}/runs`, { object_id: oid, parameters: sent, note, idempotency_key: key, linked: others ? plan.data?.items.map((x) => x.records.map((r) => r.id)) : undefined,
    worked_out: looks ? { ...Object.fromEntries((found.data?.items ?? []).filter((x) => x.written).map((x) => [x.name, x.value])), ...found.data?.shares, ...(found.data?.code ? { [PLAN]: found.data.code } : {}) } : undefined,
    fits: either ? fits.data?.items.map((x) => x.record?.id ?? null) : undefined }),
    action.requires_approval ? "Sent for approval" : "Done").then((r) => { if (r) { onDone(); onClose(); } else { if (others) plan.reload(); if (looks) found.reload(); if (either) fits.reload(); } });
  return (
    <Modal title={action.title} onClose={onClose} footer={<>
      <button className="btn" onClick={onClose}>Cancel</button>
      <button className="btn primary" disabled={busy || missing.length > 0 || waiting || Object.values(uploading).some(Boolean)} onClick={submit}>{action.requires_approval ? "Send for approval" : "Run"}</button>
    </>}>
      {action.description && <p className="small muted">{action.description}</p>}
      {which && <Field label="Which type?"><select className="input" value={String(values[TYPE] ?? "")} onChange={(e) => set(TYPE, e.target.value)}><option value="">Choose…</option>{action.applies_to_names.map((n) => <option key={n}>{n}</option>)}</select></Field>}
      {form.error && <p className="small" style={{ color: "var(--bad)" }}>{form.error}</p>}
      <Asked action={action} asked={form.asked}>{(p) => {
        const label = (p.label || human(p.name)) + (p.required ? "" : " (optional)");
        const value = sent[p.name], ids = several(value).map(String);
        const pick = (n: NodeView) => { set(p.name, p.several ? [...ids.filter((x) => x !== n.id), n.id] : n.id); setPicked({ ...picked, [n.id]: n.title }); };
        const drop = (id: string) => set(p.name, p.several && ids.length > 1 ? ids.filter((x) => x !== id) : undefined);
        if (p.type === "file") {
          const given = { ws, value, set: (v: unknown) => set(p.name, v), hold: (on: boolean) => setUploading((prev) => ({ ...prev, [p.name]: on })) };
          return p.several ? <div className="field" key={p.name} role="group" aria-label={label}><span>{label}</span><UploadFiles {...given} /></div> : <Field key={p.name} label={label}><UploadFile {...given} /></Field>;
        }
        if (p.type === "object") return (
          <div className="field" key={p.name}><span>{label}</span>
            {ids.map((id) => <span key={id} className="row" data-testid="picked">{picked[id]}<button type="button" className="btn sm" aria-label={p.several ? `Remove ${picked[id]}` : undefined} onClick={() => drop(id)}>{p.several ? "Remove" : "Change"}</button></span>)}
            {!p.several && ids.length > 0 ? null
              : p.only?.length ? <PickFitting ws={ws} oid={oid} action={action.name} p={p} parameters={form.deciding} label={`Find ${label.toLowerCase()}`} onPick={pick} />
              : <PickObject ws={ws} typeId={p.object_type_id ?? undefined} exclude={oid ?? ""} label={`Find ${label.toLowerCase()}`} onPick={pick} />}
          </div>
        );
        return <InputField key={p.name} label={label} p={p} value={value} set={(v) => set(p.name, v)} />;
      }}</Asked>
      {looks && missing.length === 0 && <div className="stack tight" data-testid="worked-out" aria-live="polite">
        {found.error && !found.loading && asked === wanted ? <p className="small" style={{ color: "var(--bad)" }}>{found.error}</p>
          : stale || !found.data ? <p className="small muted">Working out {action.lookups?.map((k) => k.label || human(k.name)).join(", ") || (action.by_function ? "what it changes" : "what each linked record gets")}…</p> : <>
            {found.data.items.map((x) => <p key={x.name} className="small">{human(x.label)}: <b>{x.value === null ? "nothing found" : show(x.value)}</b></p>)}
            {found.data.refused && <p className="small" style={{ color: "var(--bad)" }}>{found.data.refused}</p>}</>}
      </div>}
      {looks && !stale && missing.length === 0 && !found.error && found.data?.changes && <Planned ws={ws} changes={found.data.changes} />}
      {others && <AlsoChanges state={plan} edits={action.edits} shares={missing.length > 0 || stale || found.error || found.data?.refused ? null : found.data?.shares ?? {}} />}
      {either && missing.length === 0 && ((fits.error && !fits.loading && asked === wanted) || (!unsure && fits.data?.refused)) && <p className="small" style={{ color: "var(--bad)" }}>{fits.error || fits.data?.refused}</p>}
      {action.creates.map((c, i) => c.or_changes && (missing.length > 0 || unsure || !fits.data?.items[i]) ? <p key={i} className="small" data-testid="creates"><b>Creates a new {which ? String(values[TYPE] ?? "record") : c.type}</b>{oid && ", linked to this one"}, <b>or changes the one</b> that has this number already.</p>
        : c.or_changes && fits.data?.items[i].record ? <WillChange key={i} ws={ws} x={fits.data.items[i]} />
        : <p key={i} className="small" data-testid="creates"><b>Creates a new {which ? String(values[TYPE] ?? "record") : c.type}</b>{oid && ", linked to this one"}.</p>)}
      {action.unlinks.map((u, i) => <p key={i} className="small"><b>Removes the link</b> “{u.link}” to the one you choose. It stays removed when a file states it again.</p>)}
      {action.deletes && <DeleteNote />}
      <Field label="Note for the record (optional)"><input className="input" maxLength={500} value={note} onChange={(e) => setNote(e.target.value)} /></Field>
      {action.requires_approval && <p className="small muted">Nothing changes until someone approves this in the review queue.</p>}
    </Modal>
  );
}

export const DeleteNote = () => <p className="small" data-testid="deletes"><b>Deletes this record.</b> It and its links are hidden everywhere, and loading a file does not bring it back. You can undo this from its history or under Recent changes on the Ontology page.</p>;

interface Fits { items: { type: string; record: { id: string; title: string; now: { property: string; value: unknown }[] } | null }[]; refused: string | null }
/** The record that is there already, which the action changes instead of creating one. */
const WillChange = ({ ws, x }: { ws: string; x: Fits["items"][number] }) => <p className="small" data-testid="creates"><b>Changes the {x.type} <Link to={`/w/${ws}/objects/${x.record!.id}`}>{x.record!.title}</Link></b>, which is there already.{x.record!.now.length > 0 && ` Now: ${x.record!.now.map((v) => `${human(v.property).toLowerCase()} ${show(v.value)}`).join(", ")}.`}</p>;

type Shares = Record<string, Record<string, unknown>>;  // "linked:0" for the first linked change, with the value of each record
interface WorkedOut { items: { name: string; label: string; value: unknown; written: boolean }[]; refused: string | null; shares?: Shares; changes?: Change[]; code?: string }
const PLAN = "code:";  // what the list of changes is called among the values that were worked out
interface Named { id: string; title: string }
export type Change = ({ op: "create" | "change"; type: string; key?: unknown; values: { property: string; value: unknown; was?: unknown }[] } & Named) | ({ op: "delete"; type: string } & Named) | { op: "link" | "unlink"; link: string; source: Named; target: Named };

/** Everything that a function decided to change, before it happens. */
export function Planned({ ws, changes }: { ws: string; changes: Change[] }) {
  const name = (r: Named) => (r.id.startsWith("new:") ? r.title : <Link to={`/w/${ws}/objects/${r.id}`}>{r.title}</Link>);
  const kept = changes.flatMap((c) => (c.op === "create" || c.op === "change" ? [c] : []));
  const rest = changes.filter((c) => c.op !== "create" && c.op !== "change");
  return (
    <div className="stack tight small" data-testid="planned"><b>{changes.length === 1 ? "This is what changes" : `These ${changes.length} things change`}</b>
      {kept.length > 0 && <div className="table-wrap" style={{ maxHeight: 300, overflow: "auto" }}><table className="data"><thead><tr><th>Record</th><th>Property</th><th>Now</th><th>Then</th></tr></thead>
        <tbody>{kept.map((c) => (c.values.length ? c.values : [null]).map((v, i) => <tr key={`${c.id}-${v?.property ?? ""}`}><td>{i === 0 && <>{name(c)}{c.op === "create" ? c.key != null && <> <Badge tone="info">new</Badge></> : <div className="xs muted">{c.type}</div>}</>}</td><td>{v ? human(v.property) : "–"}</td><td className="muted">{c.op === "create" ? "" : show(v?.was)}</td><td style={{ fontWeight: 500 }}>{v ? show(v.value) : ""}</td></tr>))}</tbody></table></div>}
      {rest.length > 0 && <ul style={{ maxHeight: 200, overflow: "auto", margin: 0, paddingLeft: 18 }}>{rest.map((c, i) => <li key={i}>{"source" in c ? <>{c.op === "link" ? "Links" : "Removes the link from"} {name(c.source)} to {name(c.target)} as “{c.link}”</> : <><b>Deletes</b> the {c.type} {name(c)}</>}</li>)}</ul>}
    </div>
  );
}
interface LinkedPlan { items: { property: string; type: string; records: { id: string; title: string }[] }[] }

/** Every linked record the action would change if it ran now. `shares` is null while what each one gets is not known. */
function AlsoChanges({ state, edits, shares }: { state: Loaded<LinkedPlan>; edits: Edit[]; shares: Shares | null }) {
  const own = edits.filter((e) => e.op === "set_linked").map((e) => !!e.each);
  return (
    <Async state={state}>{(d) => (
      <div className="stack tight" data-testid="also-changes">{d.items.map((x, i) => own[i] ? <OwnValues key={i} x={x} values={shares && (shares[`linked:${i}`] ?? {})} /> : (
        <div key={i} className="small">
          <b>{x.records.length === 0 ? `No linked ${x.type} needs its ${human(x.property).toLowerCase()} changed.` : `Also changes ${human(x.property).toLowerCase()} on ${x.records.length} linked ${x.type} ${x.records.length === 1 ? "record" : "records"}:`}</b>
          {x.records.length > 0 && <div className="muted" style={{ maxHeight: 120, overflow: "auto" }}>{x.records.map((r) => r.title).join(", ")}</div>}
        </div>
      ))}</div>
    )}</Async>
  );
}

function OwnValues({ x, values }: { x: LinkedPlan["items"][number]; values: Record<string, unknown> | null }) {
  const get = x.records.filter((r) => values && r.id in values);
  if (!values) return <p className="small muted">What each linked {x.type} gets as its {human(x.property).toLowerCase()} is shown here once it is worked out.</p>;
  if (get.length === 0) return <p className="small"><b>No linked {x.type} gets another {human(x.property).toLowerCase()}.</b></p>;
  return (
    <div className="stack tight small" data-testid="shares"><b>Also changes {human(x.property).toLowerCase()} on {get.length} of {x.records.length} linked {x.type} {x.records.length === 1 ? "record" : "records"}</b>
      <div className="table-wrap" style={{ maxHeight: 220, overflow: "auto" }}><table className="data"><thead><tr><th>{x.type}</th><th>New {human(x.property).toLowerCase()}</th></tr></thead>
        <tbody>{get.map((r) => <tr key={r.id}><td>{r.title}</td><td>{show(values[r.id])}</td></tr>)}</tbody></table></div>
    </div>
  );
}

const RUN_TONE = { waiting: "warn", applied: "ok", rejected: "bad", undone: "", withdrawn: "" } as const;
const RUN_NAME: Record<string, string> = { set_property: "Edited a property", add_link: "Added a link", merge_objects: "Merged objects", remove_link: "Removed a link", delete_object: "Deleted" };

export function RunHistory({ ws, oid, canEdit, onChanged, tick }: { ws: string; oid?: string; canEdit: boolean; onChanged?: () => void; tick?: unknown }) {
  const state = useApi<{ items: ActionRun[] }>(`/workspaces/${ws}/action-runs${qs({ object_id: oid })}`, [ws, oid, tick]);
  const { run, busy } = useAction();
  const toast = useToast();
  const undoAll = (together: string) => run(() => post<{ objects: number }>(`/workspaces/${ws}/action-runs/undo`, { together })).then((r) => { if (r) { toast(`Undone on ${r.objects} ${r.objects === 1 ? "object" : "objects"}`); state.reload(); onChanged?.(); } });
  return (
    <Async state={state}>
      {(d) => d.items.length === 0 ? <Empty title="No actions yet"><p>Every edit, approval and action shows up here, and most can be undone.</p></Empty> : (
        <div className="table-wrap"><table className="data" data-testid="action-runs">
          <thead><tr><th>Action</th>{!oid && <th>Object</th>}<th>Values</th><th>By</th><th>Status</th><th>When</th><th /></tr></thead>
          <tbody>
            {d.items.map((r) => (
              <tr key={r.id}>
                <td>{RUN_NAME[r.action_name] ?? human(r.action_name)}{oid && r.object_id !== oid && <div className="xs muted">run on <Link to={`/w/${ws}/objects/${r.object_id}`}>{r.object_title ?? r.object_id}</Link></div>}
                  {r.status === "applied" && r.effects.filter((e) => e.op === "create_object" && e.object_id !== oid && e.object_id !== r.object_id).map((e) => <div key={e.object_id} className="xs muted">created <Link to={`/w/${ws}/objects/${e.object_id}`}>{e.title}</Link></div>)}</td>
                {!oid && <td>{r.object_id ? <Link to={`/w/${ws}/objects/${r.object_id}`}>{r.object_title ?? r.object_id}</Link> : <span className="muted">a new record</span>}</td>}
                <td className="small">{Object.entries(r.parameters).map(([k, v]) => `${k === TYPE ? "Type" : human(k)}: ${several(v).some((x) => r.names[String(x)]) ? several(v).map((x) => r.names[String(x)] ?? "a record that is gone").join(", ") : show(v)}`).join(", ") || "–"}</td>
                <td className="small">{r.submitted_by}{r.via === "agent" && <> <Badge tone="info">AI agent</Badge></>}{r.via === "rule" && <> <Badge>automatic</Badge></>}</td>
                <td><Badge tone={RUN_TONE[r.status]}>{r.status}</Badge></td>
                <td className="nowrap xs muted">{stamp(r.created_at)}</td>
                <td>{canEdit && r.status === "applied" && <button className="btn sm" disabled={busy} onClick={() => run(() => post(`/workspaces/${ws}/action-runs/${r.id}/undo`), "Undone").then((ok) => { if (ok) { state.reload(); onChanged?.(); } })}><Undo2 size={13} /> Undo</button>}
                  {canEdit && r.status === "applied" && r.together && (oid || d.items.find((o) => o.together === r.together && o.status === "applied") === r) && <button className="btn sm" style={{ marginLeft: 6 }} disabled={busy} title="Undo this action on every object it was run on together" onClick={() => undoAll(r.together!)}>Undo all of them</button>}</td>
              </tr>
            ))}
          </tbody>
        </table></div>
      )}
    </Async>
  );
}

/** What a waiting request would do, in words, with Approve and Reject. */
export function ApproveCard({ r, ws, canEdit, onDone }: {
  r: { id: string; kind: string; status: string; payload: Record<string, unknown>; names?: Record<string, string>; objects?: (NodeView & { properties: Record<string, unknown> })[] };
  ws: string; canEdit: boolean; onDone: () => void;
}) {
  const { run, busy } = useAction();
  const p = r.payload as { run_id?: string; change?: string; property?: string; value?: unknown; link_name?: string; object_id?: string; related_object_id?: string; rationale?: string; proposed_by?: string; parameters?: Record<string, unknown>; edits?: Edit[]; linked?: string[][]; creates?: string[]; fits?: (string | null)[]; submitted_by?: string; via?: string; note?: string; runs?: string[]; worked_out?: Record<string, unknown>; labels?: Record<string, string>; changes?: Change[] };
  const all = p.runs ? [...(r.objects ?? [])].sort((a, b) => a.title.localeCompare(b.title, undefined, { numeric: true })) : null;  // one action on several objects
  const obj = all ? undefined : r.objects?.find((o) => o.id === p.object_id);
  const advice = p.change === "ontology" || p.change === "other";
  const now = (name?: string) => { const v = name ? obj?.properties?.[name] : undefined; return filesOf(v).length ? entriesOf(v).map((x) => fileOf(x)?.name ?? String(x)).join(", ") : show(v); };
  const row = (k: string, prop: string, next: ReactNode) => <tr key={k}><td>{human(prop)}</td><td className="muted">{now(prop)}</td><td style={{ fontWeight: 500 }}>{next}</td></tr>;
  const link = (id: string | undefined, text: string) => id ? <Link to={`/w/${ws}/objects/${id}`}>{text}</Link> : text;
  const chosen = (e: Edit) => several(p.parameters?.[e.parameter!]).map(String).map((id, i) => <Fragment key={id}>{i > 0 && ", "}{link(id, r.names?.[id] ?? "a record that is gone")}</Fragment>);
  const files = (e: Pick<Edit, "parameter">) => (e.parameter && p.run_id && r.status === "open" ? filesOf(p.parameters?.[e.parameter]) : []);  // they wait with the request
  const after = (e: Pick<Edit, "parameter" | "lookup" | "special" | "value">): ReactNode => files(e).length ? <span className="row wrap">{files(e).map((f) => <WaitingFile key={f.id} ws={ws} run={p.run_id!} {...f} />)}</span> : e.lookup ? show(p.worked_out?.[e.lookup]) : e.parameter ? show(p.parameters?.[e.parameter]) : e.special === "today" ? "Date of approval" : e.special === "submitted_by" ? String(p.submitted_by) : show(e.value);
  const given = (e: Pick<Edit, "parameter" | "lookup">) => e.lookup ? p.worked_out?.[e.lookup] != null : !e.parameter || p.parameters?.[e.parameter] !== undefined;
  const own = (i: number) => (p.worked_out?.[`linked:${i}`] ?? {}) as Record<string, unknown>;  // what a function gives each linked record
  const looked = Object.entries(p.worked_out ?? {}).filter(([k]) => !k.startsWith("linked:") && k !== PLAN);
  const sets = (p.edits ?? []).filter((e) => e.op === "set_property" && given(e));
  const others = (p.edits ?? []).filter((e) => e.op === "set_linked").flatMap((e, i) => given(e) ? (p.linked?.[i] ?? []).filter((id) => !e.each || id in own(i)).map((id) => ({ e, next: e.each ? show(own(i)[id]) : after(e), o: r.objects?.find((x) => x.id === id), key: `${i}-${id}` })) : []);
  const rows = p.change === "set_property" ? [row("p", p.property ?? "", show(p.value))]
    : sets.map((e, i) => row(String(i), e.property ?? "", files(e).length && Array.isArray(p.parameters?.[e.parameter!]) && entriesOf(obj?.properties?.[e.property!]).length ? <>{after(e)}<span className="small muted">Beside those that are there</span></> : after(e)));
  const links = (p.edits ?? []).filter((e) => e.op === "add_link" && e.parameter && p.parameters?.[e.parameter]);
  const cuts = (p.edits ?? []).filter((e) => e.op === "remove_link" && e.parameter && p.parameters?.[e.parameter]);
  const deletes = (p.edits ?? []).some((e) => e.op === "delete_object");
  const made = (p.edits ?? []).filter((e) => e.op === "create_object");
  const decide = (decision: "approve" | "reject", ok: string) => run(() => post(`/workspaces/${ws}/reviews/${r.id}/resolve`, { decision }), ok).then((x) => { if (x) onDone(); });
  return (
    <div className="stack" data-testid="approve-card">
      <p className="small">
        <Badge tone={r.kind === "agent_proposal" || p.via === "agent" ? "info" : ""}>{r.kind === "agent_proposal" || p.via === "agent" ? "AI agent" : p.via === "rule" ? "Automatic" : "Person"}</Badge>{" "}
        {p.proposed_by ?? p.submitted_by} {advice ? "suggests a change you would make yourself" : !p.object_id && !p.runs && made.length ? (p.fits?.[0] ? "asks to change a record" : "asks for a new record") : deletes ? "asks to delete" : "asks to change"}{obj && <> {link(obj.id, obj.title)}</>}{p.runs && ` ${p.runs.length} objects. All of them are ${deletes ? "deleted" : "changed"} or none is`}.
      </p>
      {(p.rationale || p.note) && <p className="small muted">Reason: {p.rationale || p.note}</p>}
      {all && <div className="table-wrap" style={{ maxHeight: 300, overflow: "auto" }} data-testid="many-changes"><table className="data"><thead><tr><th>Name</th>{sets.map((e) => <th key={e.property}>{human(e.property ?? "")}</th>)}</tr></thead>
        <tbody>{all.map((o) => <tr key={o.id}><td>{link(o.id, o.title)}</td>{sets.map((e) => <td key={e.property}><span className="muted">{show(o.properties?.[e.property ?? ""])}</span> → <b>{after(e)}</b></td>)}</tr>)}</tbody></table></div>}
      {!all && rows.length > 0 && <table className="data"><thead><tr><th>Property</th><th>Now</th><th>After approval</th></tr></thead><tbody>{rows}</tbody></table>}
      {p.changes && <><Planned ws={ws} changes={p.changes} /><p className="small muted">A function worked this out. It is worked out again on approval, and refused if anything is no longer the same.</p></>}
      {others.length > 0 && <div className="stack tight" data-testid="linked-changes">
        <p className="small"><b>Also changes {others.length} linked {others.length === 1 ? "record" : "records"}</b></p>
        <div className="table-wrap" style={{ maxHeight: 300, overflow: "auto" }}><table className="data"><thead><tr><th>Record</th><th>Property</th><th>Now</th><th>After approval</th></tr></thead>
          <tbody>{others.map(({ e, o, key, next }) => <tr key={key}><td>{o ? link(o.id, o.title) : "A record that is gone"}</td><td>{human(e.property ?? "")}</td><td className="muted">{show(o?.properties?.[e.property ?? ""])}</td><td style={{ fontWeight: 500 }}>{next}</td></tr>)}</tbody></table></div>
        {(p.edits ?? []).some((e) => e.each) && <p className="small muted">A function worked out what each one gets. It is worked out again on approval, and refused if it is no longer the same.</p>}
      </div>}
      {made.map((e, i) => {
        const id = p.fits?.[i], old = id ? r.objects?.find((o) => o.id === id) : undefined;  // there already: changed, not created
        return (
          <div key={i} className="stack tight" data-testid="new-record">
            <p className="small">{id ? <><b>Changes the {p.creates?.[i] ?? "record"}</b> {link(id, old?.title ?? "a record that is gone")}, which is there already{obj && <>, and links it to {obj.title} if it is not</>}</>
              : <><b>Creates a new {p.creates?.[i] ?? "record"}</b>{obj && <> linked to {obj.title}</>}</>}</p>
            <table className="data"><thead><tr><th>Property</th>{id && <th>Now</th>}<th>{id ? "After approval" : "Value"}</th></tr></thead><tbody>
              {!id && <tr><td>Number</td><td>{e.key && p.parameters?.[e.key] !== undefined ? show(p.parameters[e.key]) : "Given on approval"}</td></tr>}
              {(e.values ?? []).filter(given).map((v) => <tr key={v.property}><td>{human(v.property)}</td>{id && <td className="muted">{show(old?.properties?.[v.property])}</td>}<td style={{ fontWeight: 500 }}>{after(v)}</td></tr>)}
            </tbody></table>
          </div>
        );
      })}
      {looked.length > 0 && <p className="small muted" data-testid="worked-out">Looked up: {looked.map(([k, v]) => `${human(p.labels?.[k] ?? k)} ${v === null ? "nothing found" : show(v)}`).join(", ")}. It is looked up again on approval, and refused if it is no longer the same.</p>}
      {p.change === "merge_objects" && <p className="small">Merge {link(p.related_object_id, "this object")} into {obj?.title}. The evidence and links move across.</p>}
      {p.change === "add_link" && <p className="small">Link {obj?.title} to {link(p.related_object_id, "this object")} as “{p.link_name ?? "related to"}”.</p>}
      {cuts.map((e, i) => <p key={i} className="small">Remove the link between {obj?.title} and {chosen(e)}. It stays removed when a file states it again.</p>)}
      {deletes && <p className="small"><b>Deletes {p.runs ? "each of them" : obj?.title ?? "it"}</b>, with the links. Loading a file does not bring it back, but an undo does.</p>}
      {links.map((e, i) => <p key={i} className="small">Link {obj?.title ?? "it"} to {chosen(e)} as “{e.name}”.</p>)}
      {canEdit && r.status === "open" && (
        <div className="row">
          <button className="btn primary" disabled={busy} onClick={() => decide("approve", advice ? "Marked as accepted" : "Approved and applied. You can undo it from the object's history.")}><Check size={14} /> {advice ? "Accept suggestion" : "Approve and apply"}</button>
          <button className="btn" disabled={busy} onClick={() => decide("reject", "Rejected")}><X size={14} /> Reject</button>
        </div>
      )}
    </div>
  );
}

// ----------------------------------------------------------------- definitions
const propName = (s: string, known: string[]) => (known.includes(s) || /^[A-Za-z][A-Za-z0-9_]{0,79}$/.test(s) ? s : slug(s));
const slug = (s: string) => s.replace(/([a-z])([A-Z])/g, "$1_$2").toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^[^a-z]+|_+$/g, "").slice(0, 50);
type Home = "object" | "new" | "key" | "used";  // on the object, on the record it creates, as the number of that record, or nowhere: only used below
interface InputRow { target: string; type: ParamType | "unlink" | "record"; link?: string; of?: string; required: boolean; choices: string; on: Home;
  several?: boolean; more?: boolean; help?: string; section?: string; start?: string; starts?: string; when?: Cond; fit?: Cond }  // what it starts with, when it is asked for, and which records fit
interface FixedRow { on: Home; property: string; source: string; value: string }
/** `source` can be "fn:name" for a function that gives a list. Then `gets` says what fills in each of its inputs, `values` holds typed ones, and `order` is the property the records are sorted by. */
interface LinkedRow { link: string; then: string; property: string; source: string; value: string; when: string; op: string; than: string; gets?: Record<string, string>; values?: Record<string, string>; order?: string }
interface CodeInfo { on_records?: boolean; name: string; use: string; about: string; gives: string | null; inputs: { name: string; kind: string; blank: boolean }[] }
/** Who is told once the action is applied: a role, or `member` for one person. */
interface NoteRow { to: "submitted_by" | "editors" | "owners" | "member" | "property"; member: string; property: string; message: string }
const TELLS = { submitted_by: "Who asked for it", editors: "Owners and editors", owners: "Owners", member: "One member", property: "Whoever the record names" } as const;
/** A value that a saved query works out, or with `query` "formula" the `formula`, or with "chosen:input" the `property` of the record chosen there. `from` says for each input of the query where it comes from, and `fixed` holds typed values. */
interface LookRow { id: string; label: string; query: string; property: string; type: "number" | "text" | "date"; from: Record<string, string>; fixed: Record<string, string>; formula?: string }
/** The names that a formula uses, outside its texts and without its functions. */
const namesIn = (formula: string) => new Set([...formula.replace(/"[^"]*"|'[^']*'/g, " ").matchAll(/\[([^\]]+)\]|([A-Za-z_]\w*)(?!\w*\s*\()/g)].map((m) => m[1]?.trim() ?? m[2]));
const written = (name: string) => /^[A-Za-z_]\w*$/.test(name) && !/^(and|or|not|yes|no|true|false|empty)$/i.test(name) ? name : `[${name}]`;
interface CheckRow { any: Cond[][]; message: string }  // it passes when one of them holds, and that is when all of its conditions do

function DefineAction({ ws, types, links, interfaces, folders, owner, onDone, onClose }: { folders: Folders; owner: boolean; ws: string; types: TypeInfo[]; links: LinkInfo[]; interfaces: Interface[]; onDone: () => void; onClose: () => void }) {
  const [folder, setFolder] = useState<string | null>(null);
  const [title, setTitle] = useState("");
  const [typeId, setTypeId] = useState(types[0]?.id ?? "");
  const [inputs, setInputs] = useState<InputRow[]>([{ target: "", type: "text", required: true, choices: "", on: "object" }]);
  const [alone, setAlone] = useState(false);  // starts from nothing: it creates one of the chosen type
  const [deletes, setDeletes] = useState(false);
  const [decider, setDecider] = useState("");  // the function in code that decides everything that changes
  const [gets, setGets] = useState<Record<string, string>>({});  // what fills in each of its inputs
  const [typed, setTyped] = useState<Record<string, string>>({});
  const [made, setMade] = useState("");  // the type of record to create: an id, "new", or none
  const [newType, setNewType] = useState("");
  const [either, setEither] = useState(false);  // changes the record instead, if one has the number already
  const [madeLink, setMadeLink] = useState("");
  const [fixed, setFixed] = useState<FixedRow[]>([]);
  const [checks, setChecks] = useState<CheckRow[]>([]);
  const [linked, setLinked] = useState<LinkedRow[]>([]);
  const [looks, setLooks] = useState<LookRow[]>([]);
  const [notes, setNotes] = useState<NoteRow[]>([]);
  const members = useApi<{ items: { id: string; email: string; name: string }[] }>(`/workspaces/${ws}/members`, [ws]);
  const queries = useApi<{ items: SavedQuery[] }>(`/workspaces/${ws}/sql/saved`, [ws]);
  const code = useApi<{ items: CodeInfo[] }>(`/workspaces/${ws}/functions`, [ws]);
  const teams = useFolders(ws).items.map((f): [string, string] => [f.id, f.path]);
  const sharing = (code.data?.items ?? []).filter((f) => f.gives?.startsWith("list of "));  // those that can fill in linked records
  const sharer = (r: LinkedRow) => sharing.find((f) => r.source === `fn:${f.name}`);
  const finders = (code.data?.items ?? []).filter((f) => f.on_records && ["number", "text", "date"].includes(f.gives ?? ""));  // those that read records and give one value
  const finder = (k: LookRow) => finders.find((f) => k.query === `fn:${f.name}`);
  const deciders = (code.data?.items ?? []).filter((f) => f.gives === "changes");
  const decides = deciders.find((f) => f.name === decider);
  const usable = (queries.data?.items ?? []).filter((q) => !q.problem);
  const [approval, setApproval] = useState(true);
  const [ownerOnly, setOwnerOnly] = useState(false);
  const { run, busy } = useAction();
  const type = types.find((t) => t.id === typeId);
  const shape = interfaces.find((i) => i.id === typeId);
  const readable = ((type ?? shape)?.properties ?? []).map((p) => p.name);
  const props = readable.filter((n) => n !== type?.key_property);
  // Where the address of the person to tell can be, also a property that this action is the first to fill in.
  const named = [...new Set([...readable, ...(shape || alone ? [] : [...inputs.filter((r) => r.on === "object" && !["object", "unlink", "record"].includes(r.type)).map((r) => r.target), ...fixed.filter((r) => r.on === "object").map((r) => r.property)].filter((t) => t.trim()).map((t) => propName(t.trim(), props)))])];
  // The ways to follow a link from this type. For an interface these are its shared links, and what is offered to
  // change is what the records at the end have in common.
  const ways = shape ? shape.links.map((l) => {
    const ends = [...new Map(shape.implementations.flatMap((x) => waysFrom({ id: x.object_type_id }, types, links)
      .filter((w) => w.value === `${x.links[l.name]?.link_type_id}:${x.links[l.name]?.direction}`)).map((w) => [w.other.id, w.other])).values()];
    const other: TypeInfo = { id: "", status: "", key_property: null, name: ends.map((t) => t.name).join(" or "),
      properties: (ends[0]?.properties ?? []).filter((p) => ends.every((t) => t.key_property !== p.name && t.properties.some((q) => q.name === p.name))) };
    return { value: l.name, other, label: `${l.name} (${other.name})` };
  }) : waysFrom(type, types, links);
  const reached = (r: LinkedRow) => {  // the type its first link leads to, and the one it changes
    const near = ways.find((w) => w.value === r.link)?.other;
    return { near, far: r.then ? waysFrom(near, types, links).find((w) => w.value === r.then)?.other : near };
  };
  const makes = types.find((t) => t.id === made);
  const madeName = makes?.name ?? (newType.trim() || "new record");
  const madeLinks = makes ? ways.filter((w) => w.other.id === makes.id) : [];
  const reset = (r: InputRow): InputRow => (r.on === "used" ? r : { ...r, on: "object" });  // what is only used stays so
  const chooseMade = (id: string) => {
    setMade(id); setMadeLink(ways.find((w) => w.other.id === id)?.value ?? "");
    // Rows meant for a record that is no longer created go back to the object.
    if (!id) { setInputs(inputs.map(reset)); setFixed(fixed.map((r) => ({ ...r, on: "object" }))); }
  };
  const home = (on: Home, set: (h: Home) => void, withKey: boolean) => alone ? !withKey ? null : (
    <select className="input" style={{ width: 190 }} aria-label="Where it is saved" value={on === "key" ? "key" : "object"} onChange={(e) => set(e.target.value as Home)}>
      <option value="object">As this property</option><option value="key">As its number or key</option>
    </select>
  ) : !made || decides ? null : (
    <select className="input" style={{ width: 190 }} aria-label="Where it is saved" value={on} onChange={(e) => set(e.target.value as Home)}>
      <option value="object">On the {type?.name ?? "object"}</option><option value="new">On the {madeName}</option>
      {withKey && <option value="key">As the {madeName}'s number</option>}
    </select>
  );
  const patchRow = <T,>(rows: T[], set: (r: T[]) => void, i: number, change: Partial<T>) => set(rows.map((r, j) => (j === i ? { ...r, ...change } : r)));
  /** Other conditions for one alternative of a check, or none to take it away. */
  const alternative = (i: number, j: number, all: Cond[]) => patchRow(checks, setChecks, i, { any: checks[i].any.map((x, k) => (k === j ? all : x)).filter((x) => x.length) });
  const remove = <T,>(rows: T[], set: (r: T[]) => void, i: number) => <button type="button" className="btn sm ghost icon" aria-label="Remove this row" onClick={() => set(rows.filter((_, j) => j !== i))}><Trash2 size={13} /></button>;
  const lookName = (id: string) => slug(looks.find((k) => k.id === id)?.label ?? "");
  const dropLook = (id: string) => {  // and what used it
    setLooks(looks.filter((k) => k.id !== id)); setChecks(checks.map((r) => ({ ...r, any: r.any.map((all) => all.filter((c) => c.subject !== `look:${id}`)).filter((all) => all.length) })).filter((r) => r.any.length));
    setFixed(fixed.filter((f) => f.source !== `look:${id}`)); setLinked(linked.filter((l) => l.source !== `look:${id}` && !Object.values(l.gets ?? {}).includes(`look:${id}`)));
  };
  // The inputs that hold a record of a known type, whose properties can then be read.
  const ofType = (r: InputRow) => r.type === "unlink" ? ways.find((w) => w.value === (r.link || ways[0]?.value))?.other.id : r.type === "object" || r.type === "record" ? r.of : undefined;
  const single = (r: InputRow) => !r.several && r.type !== "file";  // one value, as a formula, a query or a function takes it
  const holders = inputs.filter((r) => slug(r.target) && ofType(r) && single(r));
  const held = (query: string) => types.find((t) => t.id === ofType(holders.find((r) => query === `chosen:${slug(r.target)}`) ?? { type: "text" } as InputRow));
  // What the formula of row `i` can use, by name. An input is often called like the property it fills in: that one is then "new amount".
  const usableIn = (i: number): { name: string; from: Record<string, string> }[] => {
    const theirs = own.map((p) => ({ name: p, from: { property: p } }));
    const taken = new Set(own.map((p) => p.toLowerCase()));
    const free = (n: string) => { let name = n; while (taken.has(name.toLowerCase())) name = `new ${name}`; taken.add(name.toLowerCase()); return name; };
    return [...above(inputs.length, true).map((x) => ({ name: free(x.label.trim()), from: { parameter: x.name } })), ...looks.slice(0, i).filter((k) => slug(k.label)).map((k) => ({ name: free(k.label.trim()), from: { lookup: slug(k.label) } })), ...theirs];
  };
  const looksReady = looks.every((k) => k.query.startsWith("fn:") ? !!slug(k.label) && !!finder(k)?.inputs.every((i) => (i.blank && !k.from[i.name]) || (k.from[i.name] && (k.from[i.name] !== "value" || !!k.fixed[i.name]))) : k.query === "formula" ? !!slug(k.label) && !!k.formula?.trim() : slug(k.label) && k.query.startsWith("chosen:") ? !!held(k.query)?.properties.some((p) => p.name === k.property) : slug(k.label) && usable.find((q) => q.id === k.query)?.inputs.every((i) => k.from[i.name] ? k.from[i.name] !== "value" || (!!k.fixed[i.name] && (i.type !== "number" || Number.isFinite(Number(k.fixed[i.name])))) : i.default !== null));
  const sharesReady = linked.every((r) => !r.source.startsWith("fn:") || !!sharer(r)?.inputs.every((i) => r.gets?.[i.name] && (r.gets[i.name] !== "value" || !!r.values?.[i.name])));
  const decidesReady = !decider || !!decides?.inputs.every((i) => (i.blank && !gets[i.name]) || (gets[i.name] && (gets[i.name] !== "value" || !!typed[i.name])));
  const filled = (inputs: CodeInfo["inputs"], gets: Record<string, string> = {}, values: Record<string, string> = {}) => inputs.map((i) => {
    const from = gets[i.name] ?? "", v = values[i.name] ?? "";
    return !from ? null : from === "object_id" ? { name: i.name, special: "object_id" } : { name: i.name, ...(from.startsWith("theirs:") ? { linked: from.slice(7) } : from.startsWith("input:") ? { parameter: from.slice(6) } : from.startsWith("prop:") ? { property: from.slice(5) }
      : from.startsWith("look:") ? { lookup: lookName(from.slice(5)) } : from === "today" ? { special: "today" } : { value: i.kind === "number" ? Number(v) : i.kind === "yes or no" ? v === "yes" : v }) };
  }).filter((x) => x !== null);
  const eachBody = (r: LinkedRow, f: CodeInfo) => ({ function: f.name, ...(r.order ? { sort_by: r.order } : {}), inputs: filled(f.inputs, r.gets, r.values) });
  // The inputs above row `i` that a condition can read, or all of them.
  const above = (i = inputs.length, alone = false): Readable[] => inputs.slice(0, i).filter((x) => slug(x.target) && !["object", "unlink", "record", "file"].includes(x.type) && (!alone || single(x))).map((x) => ({ name: slug(x.target), label: x.target,
    ...(x.type === "boolean" ? { choices: [["true", "Yes"], ["false", "No"]] as [string, string][] } : x.type === "choice" ? { choices: x.choices.split(",").map((c) => c.trim()).filter(Boolean).map((c) => [c, c] as [string, string]) } : {}) }));
  const own = alone ? [] : readable;
  const linksOne = (r: InputRow) => r.type === "object" || r.type === "unlink";
  const canBeSeveral = (r: InputRow) => linksOne(r) || (r.on !== "key" && ["text", "number", "date", "choice", "file"].includes(r.type) && !decides);
  const extras = (r: InputRow) => {
    const s = r.start ?? "", v = r.starts ?? "";
    return {
      ...(r.help?.trim() ? { help: r.help.trim() } : {}), ...(r.section?.trim() ? { section: r.section.trim() } : {}),
      ...(s === "value" && v !== "" ? { start: { value: r.type === "boolean" ? v === "true" : v } } : s.startsWith("prop:") ? { start: { property: s.slice(5) } } : s === "today" || s === "submitted_by" ? { start: { special: s } } : {}),
      ...(r.when && condReady(r.when) ? { asked_if: [condBody(r.when, lookName)] } : {}),
      ...(r.fit && ofType(r) && condReady(r.fit) ? { only: [{ property: r.fit.subject.slice(5), op: r.fit.op, ...right(r.fit) }] } : {}),
    };
  };
  const lookOptions = looks.filter((k) => k.label.trim()).map((k) => <option key={k.id} value={`look:${k.id}`}>{k.label.trim()}</option>);
  const lookBody = (k: LookRow, i: number) => finder(k) ? { name: slug(k.label), label: k.label.trim(), type: finder(k)!.gives, function: finder(k)!.name, inputs: filled(finder(k)!.inputs, k.from, k.fixed) } : k.query === "formula" ? { name: slug(k.label), label: k.label.trim(), type: k.type, formula: k.formula!.trim(),
    inputs: [...usableIn(i).filter((x) => namesIn(k.formula!).has(x.name)).map((x) => ({ name: x.name, ...x.from }))] } : k.query.startsWith("chosen:") ? { name: slug(k.label), label: k.label.trim(), chosen: k.query.slice(7), property: k.property, type: k.type } : ({ name: slug(k.label), label: k.label.trim(), query: k.query, type: k.type,
    inputs: (usable.find((q) => q.id === k.query)?.inputs ?? []).filter((i) => k.from[i.name]).map((i) => {
      const from = k.from[i.name], v = k.fixed[i.name];
      return { name: i.name, ...(from === "value" ? { value: i.type === "number" ? Number(v) : i.type === "yesno" ? v === "yes" : v }
        : from.startsWith("input:") ? { parameter: from.slice(6) } : from.startsWith("prop:") ? { property: from.slice(5) } : { special: from }) };
    }) });
  // What fills in each input of a function that works on records.
  const fill = (inputsOf: CodeInfo["inputs"], from: Record<string, string>, setFrom: (x: Record<string, string>) => void, fixedBy: Record<string, string>, setFixed: (x: Record<string, string>) => void, options = lookOptions) =>
            inputsOf.map((n) => {
          const record = n.kind.endsWith(" record"), wanted = n.kind.toLowerCase();
          return (
            <div key={n.name} className="row wrap">
              <span className="small" style={{ width: 190 }}><span className="mono">{n.name}</span> <span className="muted">{n.kind}{n.blank ? " or blank" : ""}</span></span>
              <select className="input" style={{ width: 250 }} aria-label={`What fills in ${n.name}`} value={from[n.name] ?? ""} onChange={(e) => setFrom({ ...from, [n.name]: e.target.value })}>
                <option value="">Filled in with…</option>
                {record ? <>{`${type?.name} record`.toLowerCase() === wanted && <option value="object_id">The {type?.name} it is run on</option>}
                  {inputs.filter((x) => x.target.trim() && x.type === "record" && single(x) && `${types.find((t) => t.id === x.of)?.name} record`.toLowerCase() === wanted).map((x) => <option key={x.target} value={`input:${slug(x.target)}`}>The {x.target} chosen</option>)}</>
                  : <>{inputs.filter((x) => x.target.trim() && x.type !== "record" && single(x)).map((x) => <option key={x.target} value={`input:${slug(x.target)}`}>The {x.target} filled in</option>)}
                    {readable.map((p) => <option key={p} value={`prop:${p}`}>Its {p}</option>)}{options}{(n.kind === "date" || n.kind === "text") && <option value="today">Today's date</option>}<option value="value">This value</option></>}
              </select>
              {from[n.name] === "value" && (n.kind === "yes or no" ? <select className="input" style={{ width: 120 }} aria-label={`Value for ${n.name}`} value={fixedBy[n.name] ?? ""} onChange={(e) => setFixed({ ...fixedBy, [n.name]: e.target.value })}><option value="">Choose…</option><option value="yes">Yes</option><option value="no">No</option></select>
                : <input className="input" style={{ width: 140 }} type={n.kind === "date" ? "date" : n.kind === "number" ? "number" : "text"} step="any" aria-label={`Value for ${n.name}`} value={fixedBy[n.name] ?? ""} onChange={(e) => setFixed({ ...fixedBy, [n.name]: e.target.value })} />)}
            </div>
          );
        });
  const save = () => {
    const given = inputs.filter((r) => r.target.trim());
    const from = (r: FixedRow) => (r.source === "value" ? { value: r.value } : r.source.startsWith("look:") ? { lookup: lookName(r.source.slice(5)) } : { special: r.source });
    const theirs = (makes?.properties ?? []).map((p) => p.name);
    const [linkId, direction] = madeLink.split(":");
    const linksIt = (r: InputRow) => r.type === "object" || r.type === "unlink" || r.type === "record";
    const key = given.filter((r) => r.on === "key" && !linksIt(r)).map((r) => slug(r.target))[0] ?? null;
    const change = either && key ? { if_exists: "change" } : {};
    const body = {
      name: slug(title), title, object_type_id: typeId, ...(alone ? { starts_from: "nothing" } : {}), requires_approval: approval, required_role: ownerOnly ? "owner" : "editor",
      parameters: given.map((r) => ({ name: slug(r.target), label: r.target, type: r.type === "unlink" || r.type === "record" ? "object" : r.type, ...(r.several && canBeSeveral(r) ? { several: true } : {}), required: r.required, ...(ofType(r) ? { object_type_id: ofType(r) } : {}), choices: r.type === "choice" ? r.choices.split(",").map((c) => c.trim()).filter(Boolean) : [], ...extras(r) })),
      ...(looks.length ? { lookups: looks.map(lookBody) } : {}),
      ...(notes.length ? { notify: notes.map((n) => ({ ...(n.to === "member" ? { members: [n.member] } : n.to === "property" ? { property: n.property } : { to: n.to }), message: n.message.trim() })) } : {}),
      edits: decides ? [{ op: "by_function", function: decides.name, inputs: filled(decides.inputs, gets, typed) }] : [
        ...(alone ? [{ op: "create_object", object_type_id: typeId, key, ...change, values: [
          ...given.filter((r) => r.on !== "key" && r.on !== "used" && !linksIt(r)).map((r) => ({ property: propName(r.target.trim(), props), parameter: slug(r.target) })),
          ...fixed.filter((r) => r.property).map((r) => ({ property: propName(r.property.trim(), props), ...from(r) }))] }] : []),
        ...given.filter((r) => r.type === "object" || r.type === "unlink" || (r.on === "object" && r.type !== "record" && !alone)).map((r) => r.type === "object" ? { op: "add_link", name: r.target, parameter: slug(r.target) }
          : r.type === "unlink" ? { op: "remove_link", link_type_id: (r.link || ways[0]?.value || "").split(":")[0], direction: (r.link || ways[0]?.value || "").split(":")[1], parameter: slug(r.target) } : { op: "set_property", property: propName(r.target.trim(), props), parameter: slug(r.target) }),
        ...fixed.filter((r) => r.property && r.on === "object" && !alone).map((r) => ({ op: "set_property", property: propName(r.property.trim(), props), ...from(r) })),
        ...(made && type ? [{ op: "create_object", ...(makes ? { object_type_id: makes.id } : { new_type: newType.trim() }), ...(madeLink ? { link_type_id: linkId, direction } : {}),
          key, ...change, values: [...given.filter((r) => r.on === "new" && !linksIt(r)).map((r) => ({ property: propName(r.target.trim(), theirs), parameter: slug(r.target) })),
            ...fixed.filter((r) => r.property && r.on === "new").map((r) => ({ property: propName(r.property.trim(), theirs), ...from(r) }))] }] : []),
        ...linked.filter((r) => r.link && r.property).map((r) => ({ op: "set_linked", link_type_id: r.link.split(":")[0], direction: r.link.split(":")[1], property: r.property,
          ...(r.then ? { then: { link_type_id: r.then.split(":")[0], direction: r.then.split(":")[1] } } : {}),
          ...(sharer(r) ? { each: eachBody(r, sharer(r)!) } : r.source === "value" ? { value: r.value } : r.source.startsWith("input:") ? { parameter: r.source.slice(6) } : r.source.startsWith("look:") ? { lookup: lookName(r.source.slice(5)) } : { special: r.source }),
          ...(r.when ? { only_if: { property: r.when, op: r.op, ...(r.op.startsWith("is_") ? {} : { value: r.than }) } } : {}) })),
        ...(deletes ? [{ op: "delete_object" }] : []),
      ],
      checks: checks.map((r) => ({ ...r, any: r.any.map((all) => all.filter((c) => c.subject)).filter((all) => all.length) })).filter((r) => r.any.length).map((r) => {
        const [own, ...either] = r.any.map((all): Case => { const [c, ...also] = all.map((x) => condBody(x, lookName)); return { ...c, ...(also.length ? { also } : {}) }; });
        const label = (id: string) => looks.find((k) => k.id === id)?.label ?? "";
        return { ...own, ...(either.length ? { either } : {}), message: r.message || `Only allowed when ${r.any.map((all) => all.map((c) => condWords(c, label, teams)).join(" and ")).join(", or ")}`.slice(0, 300) };
      }),
    };
    run(() => put(`/workspaces/${ws}/action-types${folder ? `?folder_id=${folder}` : ""}`, body), "Action saved").then((r) => { if (r) { onDone(); onClose(); } });
  };
  return (
    <Modal title="New action" onClose={onClose} footer={<><button className="btn" onClick={onClose}>Cancel</button><button className="btn primary" disabled={busy || (!owner && !folder) || slug(title).length < 2 || !typeId || (made === "new" && newType.trim().length < 3) || !looksReady || !sharesReady || !decidesReady || notes.some((n) => n.message.trim().length < 3 || (n.to === "member" && !n.member) || (n.to === "property" && !named.includes(n.property))) || inputs.some((r) => r.type === "record" && !r.of)} onClick={save}>Save action</button></>}>
      {!owner && <p className="small muted">You are in the team of a folder, so you can ask for an action in it. An owner approves it before anybody can use it.</p>}
      <ChooseFolder folders={folders} value={folder} loose={owner} may={owner ? undefined : asksIn} onChange={setFolder} />
      <Field label="What does it do?"><input className="input" placeholder="Raise the credit limit" value={title} onChange={(e) => setTitle(e.target.value)} /></Field>
      <Field label="What does it start from?"><select className="input" value={alone ? "nothing" : "object"} onChange={(e) => {
        const on = e.target.value === "nothing"; setAlone(on); setDecider(""); setDeletes(false); setChecks([]); setLinked([]); setLooks([]); chooseMade("");
        setFixed(fixed.filter((f) => !f.source.startsWith("look:")).map((r) => ({ ...r, on: "object" }))); setInputs(inputs.filter((r) => !on || r.type !== "unlink").map(reset));
      }}><option value="object">A record that is there</option><option value="nothing">Nothing: it creates a new record</option></select></Field>
      <Field label={alone ? "Which type of record does it create?" : "Which objects does it change?"}><select className="input" value={typeId} onChange={(e) => { setTypeId(e.target.value); setDecider(""); setChecks([]); setLinked([]); setLooks([]); setFixed(fixed.filter((f) => !f.source.startsWith("look:"))); chooseMade(""); }}>
        {types.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
        {interfaces.length > 0 && <optgroup label="Several types at once">{interfaces.map((i) => <option key={i.id} value={i.id} disabled={!!i.problem}>{i.name}</option>)}</optgroup>}
      </select></Field>
      {shape && <p className="small muted">Works on {shape.implementations.map((x) => types.find((t) => t.id === x.object_type_id)?.name).filter(Boolean).join(", ")}. Use the shared names: {props.join(", ")}. {alone ? "The person chooses the type." : "Each type's own property is changed."}</p>}
      <datalist id="action-props">{props.map((p) => <option key={p} value={p} />)}</datalist>
      <datalist id="new-props">{makes?.properties.filter((p) => p.name !== makes.key_property).map((p) => <option key={p.name} value={p.name} />)}</datalist>
      {type && !alone && deciders.length > 0 && <Field label="Who decides what changes?"><select className="input" value={decider} onChange={(e) => {
        const f = deciders.find((x) => x.name === e.target.value); setDecider(f?.name ?? ""); setTyped({});
        // The record it starts from goes where the function asks for one of its type.
        const first = f?.inputs.find((i) => i.kind.toLowerCase() === `${type.name} record`.toLowerCase());
        setGets(first ? { [first.name]: "object_id" } : {});
        if (f) { setDeletes(false); chooseMade(""); setFixed([]); setLinked([]); setInputs(inputs.filter((r) => r.type !== "object" && r.type !== "unlink" && r.type !== "file").map(reset)); }
      }}><option value="">This form</option><optgroup label="A function in code">{deciders.map((f) => <option key={f.name} value={f.name}>{f.use}</option>)}</optgroup></select></Field>}
      {decides && <p className="small muted">{decides.about} It can change, create, link and delete records of any type. Whoever runs the action sees all of it first.</p>}
      {!alone && !decides && <label className="check"><input type="checkbox" checked={deletes} onChange={(e) => { setDeletes(e.target.checked); if (e.target.checked) { chooseMade(""); setInputs(inputs.filter((r) => r.type !== "object" && r.type !== "unlink").map(reset)); } }} /> Delete the record at the end. Its history stays, and it can be undone</label>}
      {type && !alone && !deletes && !decides && <div className="field stack tight"><span>Create a record too?</span>
        <div className="row wrap">
          <select className="input" style={{ width: 230 }} aria-label="Record to create" value={made} onChange={(e) => chooseMade(e.target.value)}>
            <option value="">No</option><option value="new">Yes, a new kind of record…</option>
            {types.filter((t) => t.key_property && t.status !== "rejected").map((t) => <option key={t.id} value={t.id}>Yes: {t.name}</option>)}
          </select>
          {made === "new" && <input className="input" style={{ width: 200 }} placeholder="Follow up" aria-label="Name of the new kind of record" value={newType} onChange={(e) => setNewType(e.target.value)} />}
          {madeLinks.length > 1 && <select className="input" style={{ width: 260 }} aria-label="How it is linked" value={madeLink} onChange={(e) => setMadeLink(e.target.value)}>{madeLinks.map((w) => <option key={w.value} value={w.value}>{w.label}</option>)}</select>}
        </div>
        {made && <span className="small muted">Each run creates one {madeName}, linked to the {type.name}. Say below where each value is saved.</span>}
      </div>}
      <div className="field stack tight"><span>Values the person fills in</span>
        {inputs.map((r, i) => (
          <div key={i} className="row wrap">
            <input className="input" style={{ width: 170 }} list={r.on === "new" ? "new-props" : "action-props"} placeholder={r.type === "object" ? "Link name" : r.type === "unlink" || r.type === "record" ? "Name of this input" : r.on === "key" ? "Number" : "Property"} aria-label="Property to fill in" value={r.target} onChange={(e) => patchRow(inputs, setInputs, i, { target: e.target.value })} />
            <select className="input" style={{ width: 145 }} aria-label="Kind of value" value={r.type} onChange={(e) => patchRow(inputs, setInputs, i, { type: e.target.value as InputRow["type"], several: false, start: "", starts: "", on: r.on === "key" ? "new" : r.on === "used" && e.target.value === "file" ? "object" : r.on })}>
              <option value="text">Text</option><option value="number">Number</option><option value="date">Date</option><option value="boolean">Yes or no</option><option value="choice">Choice</option>{!decides && <option value="file">A file</option>}{!deletes && !decides && <option value="object">Link to add</option>}<option value="record">Record to read</option>{!deletes && !decides && !alone && ways.length > 0 && <option value="unlink">Link to remove</option>}
            </select>
            {r.type === "unlink" && <select className="input" style={{ width: 230 }} aria-label="Which link to remove" value={r.link || ways[0]?.value} onChange={(e) => patchRow(inputs, setInputs, i, { link: e.target.value })}>{ways.map((w) => <option key={w.value} value={w.value}>{w.label}</option>)}</select>}
            {(r.type === "object" || r.type === "record") && <select className="input" style={{ width: 170 }} aria-label="Which type of record" value={r.of ?? ""} onChange={(e) => patchRow(inputs, setInputs, i, { of: e.target.value })}><option value="">{r.type === "object" ? "Any type" : "Which type…"}</option>{types.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}</select>}
            {r.type === "choice" && <input className="input" style={{ width: 180 }} placeholder="Low, Medium, High" aria-label="Choices, separated by commas" value={r.choices} onChange={(e) => patchRow(inputs, setInputs, i, { choices: e.target.value })} />}
            {!["object", "unlink", "record"].includes(r.type) && r.on !== "used" && home(r.on, (on) => patchRow(inputs, setInputs, i, { on }), (r.type === "text" || r.type === "number") && !r.several)}
            {canBeSeveral(r) && <label className="check" title={linksOne(r) ? "The person can choose more than one record" : r.type === "file" ? "The property holds several files, and these go beside them" : "The property holds a list"}><input type="checkbox" checked={!!r.several} onChange={(e) => patchRow(inputs, setInputs, i, { several: e.target.checked })} /> Several</label>}
            <label className="check"><input type="checkbox" checked={r.required} onChange={(e) => patchRow(inputs, setInputs, i, { required: e.target.checked })} /> Required</label>
            <button type="button" className="btn sm ghost" aria-expanded={!!r.more} onClick={() => patchRow(inputs, setInputs, i, { more: !r.more })}>{r.more ? "Less" : "More…"}</button>
            {remove(inputs, setInputs, i)}
            {r.more && <div className="stack tight" style={{ flexBasis: "100%", paddingLeft: 16 }} data-testid="input-more">
              <div className="row wrap"><span className="small" style={{ width: 110 }}>Heading above it</span><input className="input" style={{ width: 200 }} maxLength={80} placeholder="Payment" aria-label="Heading above it" value={r.section ?? ""} onChange={(e) => patchRow(inputs, setInputs, i, { section: e.target.value })} /><span className="small muted">For this one and those after it</span></div>
              <div className="row wrap"><span className="small" style={{ width: 110 }}>Help next to it</span><input className="input" style={{ width: 360 }} maxLength={300} placeholder="As printed on the contract" aria-label="Help next to it" value={r.help ?? ""} onChange={(e) => patchRow(inputs, setInputs, i, { help: e.target.value })} /></div>
              {!decides && !["object", "unlink", "record", "file"].includes(r.type) && <label className="check"><input type="checkbox" checked={r.on === "used"} onChange={(e) => patchRow(inputs, setInputs, i, { on: e.target.checked ? "used" : "object" })} /> Only used below, in a formula or a check. It is not saved</label>}
              {!["object", "unlink", "record", "file"].includes(r.type) && <div className="row wrap"><span className="small" style={{ width: 110 }}>Starts with</span>
                <select className="input" style={{ width: 200 }} aria-label="What it starts with" value={r.start ?? ""} onChange={(e) => patchRow(inputs, setInputs, i, { start: e.target.value, starts: "" })}>
                  <option value="">Nothing</option><option value="value">This value</option>{(r.type === "date" || r.type === "text") && <option value="today">Today's date</option>}{r.type === "text" && <option value="submitted_by">The email of who asks</option>}{own.map((p) => <option key={p} value={`prop:${p}`}>The record's {p}</option>)}
                </select>
                {r.start === "value" && <div style={{ width: 160 }}><ValueInput p={{ name: "", label: "", required: false, object_type_id: null, type: r.type as ParamType, choices: r.choices.split(",").map((c) => c.trim()).filter(Boolean) }} value={r.starts === "" ? undefined : r.starts} set={(v) => patchRow(inputs, setInputs, i, { starts: String(v) })} /></div>}
                <span className="small muted">The person can change it</span></div>}
              <div className="row wrap"><span className="small" style={{ width: 110 }}>Ask for it only if</span>
                <ConditionFields c={r.when ?? NONE} set={(change) => patchRow(inputs, setInputs, i, { when: { ...(r.when ?? NONE), ...change } })} own={own} subjects={own} inputs={above(i)} who teams={teams} first="Always ask" about="Ask only if" /></div>
              {ofType(r) && <div className="row wrap"><span className="small" style={{ width: 110 }}>Only those where</span>
                <ConditionFields c={r.fit ?? NONE} set={(change) => patchRow(inputs, setInputs, i, { fit: { ...(r.fit ?? NONE), ...change } })} own={own} subjects={(types.find((t) => t.id === ofType(r))?.properties ?? []).map((p) => p.name)} inputs={above(i)} first="Its property…" about="Only records where" /></div>}
            </div>}
          </div>
        ))}
        <button type="button" className="btn sm" style={{ alignSelf: "flex-start" }} onClick={() => setInputs([...inputs, { target: "", type: "text", required: true, choices: "", on: made ? "new" : "object" }])}><Plus size={13} /> Add a value</button>
        {inputs.some((r) => r.on === "key") && <label className="check"><input type="checkbox" checked={either} onChange={(e) => setEither(e.target.checked)} /> If a record has this number already, change that one. Without this, it is refused</label>}
      </div>
      <div className="field stack tight" data-testid="lookups"><span>Values looked up or worked out</span>
        {looks.map((k, i) => {
          const q = usable.find((x) => x.id === k.query), of = held(k.query); const set = (change: Partial<LookRow>) => patchRow(looks, setLooks, i, change);
          return (
            <div key={k.id} className="stack tight">
              <div className="row wrap">
                <input className="input" style={{ width: 170 }} placeholder="Owes in total" maxLength={50} aria-label="What it is called" value={k.label} onChange={(e) => set({ label: e.target.value })} />
                <select className="input" style={{ width: 220 }} aria-label="Where it is looked up" value={k.query} onChange={(e) => set({ query: e.target.value, property: "", from: {}, fixed: {} })}><option value="">Where it comes from…</option><option value="formula">A formula</option>
                  {holders.length > 0 && <optgroup label="A chosen record">{holders.map((r) => <option key={r.target} value={`chosen:${slug(r.target)}`}>The {r.target} chosen</option>)}</optgroup>}
                  {type && !alone && finders.length > 0 && <optgroup label="A function in code">{finders.map((f) => <option key={f.name} value={`fn:${f.name}`}>{f.use}</option>)}</optgroup>}
                  {!alone && usable.length > 0 && <optgroup label="A saved query">{usable.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</optgroup>}</select>
                {of && <select className="input" style={{ width: 170 }} aria-label="Property to read" value={k.property} onChange={(e) => set({ property: e.target.value })}><option value="">Its property…</option>{of.properties.map((p) => <option key={p.name}>{p.name}</option>)}</select>}
                {!finder(k) && <select className="input" style={{ width: 120 }} aria-label="Kind of answer" value={k.type} onChange={(e) => set({ type: e.target.value as LookRow["type"] })}><option value="number">Number</option><option value="text">Text</option><option value="date">Date</option></select>}
                <button type="button" className="btn sm ghost icon" aria-label="Remove this row" onClick={() => dropLook(k.id)}><Trash2 size={13} /></button>
              </div>
              {finder(k) && <div className="stack tight" style={{ paddingLeft: 16 }} data-testid="found-by">{fill(finder(k)!.inputs, k.from, (from) => set({ from }), k.fixed, (fixed) => set({ fixed }), [])}</div>}
              {k.query === "formula" && <div className="stack tight" style={{ paddingLeft: 16 }}>
                <input className="input mono" placeholder="amount * (1 - discount / 100)" maxLength={1000} aria-label="Formula" value={k.formula ?? ""} onChange={(e) => set({ formula: e.target.value })} />
                <div className="row wrap"><span className="small muted">Put in:</span>{usableIn(i).map((x) => <button key={x.name} type="button" className="btn sm ghost" onClick={() => set({ formula: `${k.formula ?? ""}${k.formula && !/[\s(]$/.test(k.formula) ? " " : ""}${written(x.name)}` })}>{x.name}</button>)}</div>
                <span className="small muted">With + - * / and functions such as round(a, 2), if(a &gt; 5, b, c), first(a, 0), min, max and today(). If a value it needs is missing, the answer is empty.</span>
              </div>}
              {q?.inputs.map((n) => (
                <div key={n.name} className="row wrap" style={{ paddingLeft: 16 }}>
                  <span className="small mono" style={{ width: 154 }}>:{n.name}</span>
                  <select className="input" style={{ width: 250 }} aria-label={`What fills in ${n.name}`} value={k.from[n.name] ?? ""} onChange={(e) => set({ from: { ...k.from, [n.name]: e.target.value } })}>
                    <option value="">{n.default === null ? "Filled in with…" : `As saved (${n.default === true ? "yes" : n.default === false ? "no" : n.default})`}</option>
                    {n.type === "text" && <option value="object_id">The _id of the {type?.name ?? "object"}</option>}
                    {inputs.filter((x) => x.target.trim() && single(x)).map((x) => <option key={x.target} value={`input:${slug(x.target)}`}>The {x.target} filled in</option>)}
                    {(n.type === "date" || n.type === "text") && <option value="today">Today's date</option>}
                    {readable.map((p) => <option key={p} value={`prop:${p}`}>Its {p}</option>)}<option value="value">This value</option>
                  </select>
                  {k.from[n.name] === "value" && (n.type === "yesno" ? <select className="input" style={{ width: 120 }} aria-label={`Value for ${n.name}`} value={k.fixed[n.name] ?? ""} onChange={(e) => set({ fixed: { ...k.fixed, [n.name]: e.target.value } })}><option value="">Choose…</option><option value="yes">Yes</option><option value="no">No</option></select>
                    : <input className="input" style={{ width: 140 }} type={n.type === "date" ? "date" : "text"} inputMode={n.type === "number" ? "decimal" : undefined} aria-label={`Value for ${n.name}`} value={k.fixed[n.name] ?? ""} onChange={(e) => set({ fixed: { ...k.fixed, [n.name]: e.target.value } })} />)}
                </div>
              ))}
            </div>
          );
        })}
        {looks.length > 0 && <span className="small muted">Use it below, as an automatic value or in a check. A saved query has to give one value.</span>}
        {looks.length < 5 && <button type="button" className="btn sm" style={{ alignSelf: "flex-start" }} onClick={() => setLooks([...looks, { id: crypto.randomUUID(), label: "", query: "", property: "", type: "number", from: {}, fixed: {} }])}><Plus size={13} /> Look up or work out a value</button>}
      </div>
      {decides && <div className="field stack tight" data-testid="decides-from"><span>What {decides.name} works with</span>
        {fill(decides.inputs, gets, setGets, typed, setTyped)}
        <span className="small muted">A record that the person chooses is a value above, of the kind “Record to read”.</span>
      </div>}
      {!decides && <div className="field stack tight"><span>Values set automatically</span>
        {fixed.map((r, i) => (
          <div key={i} className="row wrap">
            <input className="input" style={{ width: 170 }} list={r.on === "new" ? "new-props" : "action-props"} placeholder="Property" aria-label="Property to set" value={r.property} onChange={(e) => patchRow(fixed, setFixed, i, { property: e.target.value })} />
            <select className="input" style={{ width: 160 }} aria-label="Where the value comes from" value={r.source} onChange={(e) => patchRow(fixed, setFixed, i, { source: e.target.value })}><option value="value">This value</option><option value="today">Date it is applied</option><option value="submitted_by">Who asked for it</option>{lookOptions}</select>
            {r.source === "value" && <input className="input" style={{ width: 140 }} aria-label="Value" value={r.value} onChange={(e) => patchRow(fixed, setFixed, i, { value: e.target.value })} />}
            {home(r.on, (on) => patchRow(fixed, setFixed, i, { on }), false)}
            {remove(fixed, setFixed, i)}
          </div>
        ))}
        <button type="button" className="btn sm" style={{ alignSelf: "flex-start" }} onClick={() => setFixed([...fixed, { on: made ? "new" : "object", property: "", source: "value", value: "" }])}><Plus size={13} /> Add an automatic value</button>
      </div>}
      {!alone && !decides && ways.length > 0 && <div className="field stack tight"><span>Also change linked records</span>
        {linked.map((r, i) => {
          const { near, far } = reached(r); const set = (change: Partial<LinkedRow>) => patchRow(linked, setLinked, i, change);
          return (
            <div key={i} className="row wrap">
              <select className="input" style={{ width: 230 }} aria-label="Which linked records" value={r.link} onChange={(e) => set({ link: e.target.value, then: "", property: "", when: "", gets: {}, order: "" })}><option value="">Every linked…</option>{ways.map((w) => <option key={w.value} value={w.value}>{w.label}</option>)}</select>
              {near && !shape && <select className="input" style={{ width: 230 }} aria-label="Go one link further" value={r.then} onChange={(e) => set({ then: e.target.value, property: "", when: "", gets: {}, order: "" })}><option value="">Change the {near.name}</option>{waysFrom(near, types, links).map((w) => <option key={w.value} value={w.value}>Go on to its {w.label}</option>)}</select>}
              <select className="input" style={{ width: 150 }} aria-label="Property to change on them" value={r.property} onChange={(e) => set({ property: e.target.value })}><option value="">Property…</option>{far?.properties.filter((p) => p.name !== far.key_property).map((p) => <option key={p.name}>{p.name}</option>)}</select>
              <select className="input" style={{ width: 160 }} aria-label="Where their value comes from" value={r.source} onChange={(e) => set({ source: e.target.value, gets: {} })}><option value="value">This value</option>{inputs.filter((x) => x.target.trim() && !["object", "unlink", "record", "file"].includes(x.type)).map((x) => <option key={x.target} value={`input:${slug(x.target)}`}>The {x.target} filled in</option>)}{lookOptions}<option value="today">Date it is applied</option><option value="submitted_by">Who asked for it</option>
                {sharing.length > 0 && <optgroup label="A value of its own, from a function">{sharing.map((f) => <option key={f.name} value={`fn:${f.name}`}>{f.use}</option>)}</optgroup>}</select>
              {r.source === "value" && <input className="input" style={{ width: 120 }} aria-label="Value for them" value={r.value} onChange={(e) => set({ value: e.target.value })} />}
              <span className="small muted">only where</span>
              <select className="input" style={{ width: 150 }} aria-label="Only where this property" value={r.when} onChange={(e) => set({ when: e.target.value })}><option value="">Always</option>{far?.properties.map((p) => <option key={p.name}>{p.name}</option>)}</select>
              {r.when && <select className="input" style={{ width: 130 }} aria-label="Comparison for them" value={r.op} onChange={(e) => set({ op: e.target.value })}>{OPS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select>}
              {r.when && !r.op.startsWith("is_") && <input className="input" style={{ width: 110 }} aria-label="Value to compare them with" value={r.than} onChange={(e) => set({ than: e.target.value })} />}
              {remove(linked, setLinked, i)}
              {sharer(r) && <div className="stack tight" style={{ flexBasis: "100%", paddingLeft: 16 }} data-testid="shares-from">
                {sharer(r)!.inputs.map((n) => (
                  <div key={n.name} className="row wrap">
                    <span className="small mono" style={{ width: 154 }}>{n.name}</span>
                    <select className="input" style={{ width: 250 }} aria-label={`What fills in ${n.name}`} value={r.gets?.[n.name] ?? ""} onChange={(e) => set({ gets: { ...r.gets, [n.name]: e.target.value } })}>
                      <option value="">Filled in with…</option>
                      {n.kind.startsWith("list of ") ? far?.properties.map((p) => <option key={p.name} value={`theirs:${p.name}`}>The {p.name} of each {far.name}</option>) : <>
                        {inputs.filter((x) => x.target.trim() && !["object", "unlink", "record"].includes(x.type) && single(x)).map((x) => <option key={x.target} value={`input:${slug(x.target)}`}>The {x.target} filled in</option>)}
                        {readable.map((p) => <option key={p} value={`prop:${p}`}>Its {p}</option>)}{lookOptions}{(n.kind === "date" || n.kind === "text") && <option value="today">Today's date</option>}<option value="value">This value</option></>}
                    </select>
                    {r.gets?.[n.name] === "value" && (n.kind === "yes or no" ? <select className="input" style={{ width: 120 }} aria-label={`Value for ${n.name}`} value={r.values?.[n.name] ?? ""} onChange={(e) => set({ values: { ...r.values, [n.name]: e.target.value } })}><option value="">Choose…</option><option value="yes">Yes</option><option value="no">No</option></select>
                      : <input className="input" style={{ width: 140 }} type={n.kind === "date" ? "date" : n.kind === "number" ? "number" : "text"} step="any" aria-label={`Value for ${n.name}`} value={r.values?.[n.name] ?? ""} onChange={(e) => set({ values: { ...r.values, [n.name]: e.target.value } })} />)}
                  </div>))}
                <div className="row wrap"><span className="small" style={{ width: 154 }}>In the order of their</span>
                  <select className="input" style={{ width: 250 }} aria-label="In which order the function gets them" value={r.order ?? ""} onChange={(e) => set({ order: e.target.value })}><option value="">No order</option>{far?.properties.map((p) => <option key={p.name}>{p.name}</option>)}</select></div>
                <span className="small muted">The function gives one value for each of them, in that order. A blank leaves that one as it is.</span>
              </div>}
            </div>
          );
        })}
        <button type="button" className="btn sm" style={{ alignSelf: "flex-start" }} onClick={() => setLinked([...linked, { then: "", link: ways.length === 1 ? ways[0].value : "", property: "", source: "value", value: "", when: "", op: "eq", than: "" }])}><Plus size={13} /> Add a linked change</button>
      </div>}
      <div className="field stack tight"><span>Only allow it when</span>
        {checks.map((r, i) => (
          <div key={i} className="stack tight" data-testid="check">
            {r.any.map((all, j) => all.map((c, n) => <div key={`${j}.${n}`} className="row wrap" style={n > 0 ? { paddingLeft: 24 } : undefined}>
              {(j > 0 || n > 0) && <span className="small muted">{n > 0 ? "and" : "or"}</span>}
              <ConditionFields c={c} set={(change) => alternative(i, j, all.map((x, k) => (k === n ? { ...x, ...change } : x)))} own={own} subjects={own} inputs={above()} looks={lookOptions} who teams={teams} first={alone ? "Value…" : "Property…"} about="Allow it when" />
              {n === all.length - 1 && n < 5 && <button type="button" className="btn sm ghost" onClick={() => alternative(i, j, [...all, NONE])}><Plus size={13} /> And</button>}
              {(j > 0 || n > 0) && <button type="button" className="btn sm ghost icon" aria-label={n > 0 ? "Remove this condition" : "Remove this alternative"} onClick={() => alternative(i, j, n > 0 ? all.filter((_, k) => k !== n) : [])}><Trash2 size={13} /></button>}
            </div>))}
            <div className="row wrap">
              <input className="input" style={{ width: 320 }} placeholder="Message when it is not allowed" aria-label="Message when it is not allowed" value={r.message} onChange={(e) => patchRow(checks, setChecks, i, { message: e.target.value })} />
              {r.any.length < 6 && <button type="button" className="btn sm ghost" onClick={() => patchRow(checks, setChecks, i, { any: [...r.any, [NONE]] })}><Plus size={13} /> Or</button>}
              {remove(checks, setChecks, i)}
            </div>
          </div>
        ))}
        <button type="button" className="btn sm" style={{ alignSelf: "flex-start" }} onClick={() => setChecks([...checks, { any: [[NONE]], message: "" }])}><Plus size={13} /> Add a check</button>
      </div>
      <div className="field stack tight" data-testid="notify"><span>Tell people once it is applied</span>
        {notes.map((n, i) => (
          <div key={i} className="row wrap">
            <select className="input" style={{ width: 230 }} aria-label="Who to tell" value={n.to} onChange={(e) => patchRow(notes, setNotes, i, { to: e.target.value as NoteRow["to"] })}>{Object.entries(TELLS).map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select>
            {n.to === "member" && <select className="input" style={{ width: 200 }} aria-label="Which member" value={n.member} onChange={(e) => patchRow(notes, setNotes, i, { member: e.target.value })}><option value="">Which member…</option>{members.data?.items.map((m) => <option key={m.id} value={m.email}>{m.name || m.email}</option>)}</select>}
            {n.to === "property" && <select className="input" style={{ width: 200 }} aria-label="Which property holds their email address" value={n.property} onChange={(e) => patchRow(notes, setNotes, i, { property: e.target.value })}><option value="">Property with their email…</option>{named.map((p) => <option key={p}>{p}</option>)}</select>}
            <input className="input" style={{ width: 340 }} maxLength={500} placeholder="{by} changed {record}" aria-label="What to tell them" value={n.message} onChange={(e) => patchRow(notes, setNotes, i, { message: e.target.value })} />
            {remove(notes, setNotes, i)}
          </div>
        ))}
        {notes.length > 0 && <span className="small muted">These are filled in: {["record", "by", ...inputs.map((r) => slug(r.target)), ...looks.map((k) => slug(k.label))].filter(Boolean).map((x) => `{${x}}`).join(", ")}. They see it under the bell, and those who asked for it get an email that something waits.</span>}
        {notes.length < 5 && <button type="button" className="btn sm" style={{ alignSelf: "flex-start" }} onClick={() => setNotes([...notes, { to: "owners", member: "", property: "", message: "" }])}><Plus size={13} /> Tell someone</button>}
      </div>
      <label className="check"><input type="checkbox" checked={approval} onChange={(e) => setApproval(e.target.checked)} /> Someone must approve each request (AI agents always need approval)</label>
      <label className="check"><input type="checkbox" checked={ownerOnly} onChange={(e) => setOwnerOnly(e.target.checked)} /> Only owners can use it</label>
    </Modal>
  );
}

export function ActionTypesPanel({ ws, types, links, interfaces, folders, onChanged }: { folders: Folders; ws: string; types: TypeInfo[]; links: LinkInfo[]; interfaces: Interface[]; onChanged: () => void }) {
  const state = useApi<{ role: string; items: ActionType[] }>(`/workspaces/${ws}/action-types`, [ws]);
  const [defining, setDefining] = useState(false);
  const [running, setRunning] = useState<ActionType | null>(null);
  const { run, busy } = useAction();
  const owner = state.data?.role === "owner", asks = !owner && !draftOf(ws) && folders.items.some(asksIn);
  const done = () => { state.reload(); onChanged(); };
  return (
    <div className="panel">
      <div className="panel-head"><h2>Your actions</h2>{(owner || asks) && <button className="btn primary" onClick={() => setDefining(true)}><Plus size={14} /> New action</button>}</div>
      <Async state={state}>
        {(d) => d.items.length === 0 ? <Empty title="No actions defined yet"><p>{owner ? "Define the changes your team makes often, such as raising a credit limit. People and AI agents then use the same checked form." : asks ? "Ask for the changes your team makes often. An owner approves each one before it can be used." : "An owner can define the changes your team makes often."}</p></Empty> : (
          <div className="table-wrap"><table className="data" data-testid="action-types">
            <thead><tr><th>Action</th><th>Changes</th><th>Asks for</th><th>Checks</th><th>Approval</th><th>Version</th><th /></tr></thead>
            <tbody>{d.items.map((a) => (
              <tr key={a.id}>
                <td style={{ fontWeight: 500 }}>{a.title}{a.required_role === "owner" && <> <Badge>owners only</Badge></>}
                  {a.folder_id !== undefined && <div className="xs"><Place name={a.title} at={a.folder_id} folders={folders} canEdit={owner} fixed={!owner || !!draftOf(ws)}
                    onMove={(to) => run(() => post(`/workspaces/${ws}/folders/actions`, { action_type_id: a.id, folder_id: to }), `${a.title} moved`).then(done)} /></div>}</td>
                <td><TypeChip name={a.object_type} />
                  {a.object_type_id !== a.applies_to[0] && a.applies_to.length > 0 && <div className="xs muted">{a.applies_to_names.join(", ")}</div>}
                  {a.also_changes.map((x, i) => <div key={i} className="xs muted">and {human(x.property).toLowerCase()} of each {x.type} linked to {x.then ? `its ${x.then.type}` : "it"}</div>)}
                  {a.creates.map((x, i) => <div key={i} className="xs muted">{x.or_changes ? (a.starts_from === "nothing" ? "creates one, or changes the one that is there" : `and creates or changes a linked ${x.type}`) : a.starts_from === "nothing" ? "creates a new one" : `and creates a linked ${x.type}`}</div>)}
                  {a.unlinks.map((x, i) => <div key={i} className="xs muted">and removes its link “{x.link}” to a chosen {x.type ?? "record"}</div>)}
                  {a.deletes && <div className="xs muted">and deletes it</div>}
                  {a.by_function && <div className="xs muted">and other records, as the function <span className="mono">{a.by_function.name}</span> decides</div>}
                  {a.left_out.map((x) => <div key={x} className="xs muted">Not used where: {x}</div>)}
                  {a.problem && <div className="xs" style={{ color: "var(--warn)" }}>{a.problem}</div>}</td>
                <td className="small">{a.parameters.map((p) => (p.label || human(p.name)) + (p.asked_if?.length ? " (only when needed)" : "")).join(", ") || "–"}{!!a.lookups?.length && <div className="xs muted">works out {a.lookups.map((k) => k.label || human(k.name)).join(", ")}</div>}</td>
                <td className="small">{a.checks.map((c) => c.message).join("; ") || "–"}</td>
                <td>{a.requires_approval ? <Badge tone="info">needs approval</Badge> : <Badge>people run it directly</Badge>}{!!a.notify?.length && <div className="xs muted">then tells {a.notify.flatMap((n) => [...(n.to ? [TELLS[n.to].toLowerCase()] : []), ...(n.members ?? []), ...(n.property ? [`whoever ${n.property} names`] : [])]).join(", ")}</div>}</td>
                <td className="num">{a.version}</td>
                <td className="nowrap">{a.starts_from === "nothing" && !a.problem && (owner || (state.data?.role === "editor" && a.required_role === "editor")) && <button className="btn sm primary" style={{ marginRight: 6 }} onClick={() => setRunning(a)}>Run</button>}
                  {(owner || (a.may_ask && asks)) && <button className="btn sm" title={owner ? undefined : "An owner approves it first"} disabled={busy} onClick={() => run(() => del(`/workspaces/${ws}/action-types/${a.id}`), "Action retired. Its history stays.").then((r) => { if (r) done(); })}>Retire</button>}</td>
              </tr>
            ))}</tbody>
          </table></div>
        )}
      </Async>
      {running && <RunAction ws={ws} action={running} onDone={done} onClose={() => setRunning(null)} />}
      {defining && <DefineAction ws={ws} types={types} links={links} interfaces={interfaces} folders={folders} owner={owner} onDone={done} onClose={() => setDefining(false)} />}
    </div>
  );
}
