import { useState } from "react";
import { Link } from "react-router-dom";
import { Check, Plus, Trash2, Undo2, X } from "lucide-react";
import { del, get, post, put, qs, type NodeView } from "../api";
import { Async, Badge, Empty, Field, Modal, TypeChip, useAction, useApi, type Loaded } from "./ui";
import { show, stamp } from "../format";
import type { Interface } from "./interfaces";

type ParamType = "text" | "number" | "date" | "boolean" | "choice" | "object";
export interface Parameter { name: string; label: string; type: ParamType; required: boolean; choices: string[]; object_type_id: string | null }
interface CheckDef { property?: string | null; parameter?: string | null; op: string; value?: unknown; message: string }
interface Edit { op: "set_property" | "add_link" | "set_linked"; link_type_id?: string; object_type_id?: string; only_if?: { property: string; op: string; value?: unknown } | null; property?: string; parameter?: string | null; value?: unknown; special?: "today" | "submitted_by" | null; name?: string }
export interface ActionType {
  id: string; name: string; title: string; description: string; object_type_id: string; object_type: string | null; version: number;
  applies_to: string[]; applies_to_names: string[]; left_out: string[]; problem: string | null;
  also_changes: { type: string | null; property: string; link: string | null }[];
  parameters: Parameter[]; checks: CheckDef[]; edits: Edit[]; required_role: "editor" | "owner"; requires_approval: boolean;
}
export interface ActionRun {
  id: string; action_name: string; object_id: string; object_title: string | null; parameters: Record<string, unknown>; status: "waiting" | "applied" | "rejected" | "undone" | "withdrawn";
  submitted_by: string; via: "app" | "agent" | "rule"; note: string; created_at: string; decided_at: string | null;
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

/** One input of an action, other than a linked object. */
export function ValueInput({ p, value, set }: { p: Parameter; value: unknown; set: (v: unknown) => void }) {
  const text = value === undefined ? "" : String(value);
  return p.type === "choice" || p.type === "boolean" ? (
    <select className="input" value={text} onChange={(e) => set(p.type === "boolean" && e.target.value ? e.target.value === "true" : e.target.value)}>
      <option value="">Choose…</option>
      {p.type === "boolean" ? <><option value="true">Yes</option><option value="false">No</option></> : p.choices.map((c) => <option key={c}>{c}</option>)}
    </select>
  ) : <input className="input" type={p.type === "date" ? "date" : "text"} inputMode={p.type === "number" ? "decimal" : undefined} value={text} onChange={(e) => set(e.target.value)} />;
}

/** The form a person fills in to run an action, built from its parameters. */
export function RunAction({ ws, oid, action, onDone, onClose }: { ws: string; oid: string; action: ActionType; onDone: () => void; onClose: () => void }) {
  const [values, setValues] = useState<Record<string, unknown>>({});
  const [picked, setPicked] = useState<Record<string, string>>({});
  const [note, setNote] = useState("");
  const [key] = useState(() => `web-${crypto.randomUUID()}`);
  const { run, busy } = useAction();
  const set = (name: string, v: unknown) => setValues((prev) => ({ ...prev, [name]: v === "" ? undefined : v }));
  const missing = action.parameters.filter((p) => p.required && (values[p.name] === undefined));
  // The run is tied to the linked records shown here: it waits for the list, and the server refuses it if the list changed.
  const others = action.also_changes.length > 0;
  const given = action.parameters.filter((p) => !p.required && values[p.name] !== undefined).map((p) => `&given=${p.name}`).join("");
  const plan = useApi<LinkedPlan>(others ? `/workspaces/${ws}/action-types/${action.name}/linked${qs({ object_id: oid })}${given}` : null);
  const waiting = others && (plan.loading || !!plan.error || !plan.data);
  const submit = () => run(() => post(`/workspaces/${ws}/action-types/${action.name}/runs`, { object_id: oid, parameters: values, note, idempotency_key: key, linked: others ? plan.data?.items.map((x) => x.records.map((r) => r.id)) : undefined }),
    action.requires_approval ? "Sent for approval" : "Done").then((r) => { if (r) { onDone(); onClose(); } else if (others) plan.reload(); });
  return (
    <Modal title={action.title} onClose={onClose} footer={<>
      <button className="btn" onClick={onClose}>Cancel</button>
      <button className="btn primary" disabled={busy || missing.length > 0 || waiting} onClick={submit}>{action.requires_approval ? "Send for approval" : "Run"}</button>
    </>}>
      {action.description && <p className="small muted">{action.description}</p>}
      {action.parameters.map((p) => {
        const label = (p.label || human(p.name)) + (p.required ? "" : " (optional)");
        const value = values[p.name];
        if (p.type === "object") return (
          <div className="field" key={p.name}><span>{label}</span>
            {picked[p.name] ? <span className="row">{picked[p.name]}<button type="button" className="btn sm" onClick={() => { set(p.name, undefined); setPicked({ ...picked, [p.name]: "" }); }}>Change</button></span>
              : <PickObject ws={ws} typeId={p.object_type_id ?? undefined} exclude={oid} label={`Find ${label.toLowerCase()}`} onPick={(n) => { set(p.name, n.id); setPicked({ ...picked, [p.name]: n.title }); }} />}
          </div>
        );
        return <Field key={p.name} label={label}><ValueInput p={p} value={value} set={(v) => set(p.name, v)} /></Field>;
      })}
      {others && <AlsoChanges state={plan} />}
      <Field label="Note for the record (optional)"><input className="input" maxLength={500} value={note} onChange={(e) => setNote(e.target.value)} /></Field>
      {action.requires_approval && <p className="small muted">Nothing changes until someone approves this in the review queue.</p>}
    </Modal>
  );
}

interface LinkedPlan { items: { property: string; type: string; records: { id: string; title: string }[] }[] }

/** Every linked record the action would change if it ran now. */
function AlsoChanges({ state }: { state: Loaded<LinkedPlan> }) {
  return (
    <Async state={state}>{(d) => (
      <div className="stack tight" data-testid="also-changes">{d.items.map((x, i) => (
        <div key={i} className="small">
          <b>{x.records.length === 0 ? `No linked ${x.type} needs its ${human(x.property).toLowerCase()} changed.` : `Also changes ${human(x.property).toLowerCase()} on ${x.records.length} linked ${x.type} ${x.records.length === 1 ? "record" : "records"}:`}</b>
          {x.records.length > 0 && <div className="muted" style={{ maxHeight: 120, overflow: "auto" }}>{x.records.map((r) => r.title).join(", ")}</div>}
        </div>
      ))}</div>
    )}</Async>
  );
}

const RUN_TONE = { waiting: "warn", applied: "ok", rejected: "bad", undone: "", withdrawn: "" } as const;
const RUN_NAME: Record<string, string> = { set_property: "Edited a property", add_link: "Added a link", merge_objects: "Merged objects" };

export function RunHistory({ ws, oid, canEdit, onChanged, tick }: { ws: string; oid?: string; canEdit: boolean; onChanged?: () => void; tick?: unknown }) {
  const state = useApi<{ items: ActionRun[] }>(`/workspaces/${ws}/action-runs${qs({ object_id: oid })}`, [ws, oid, tick]);
  const { run, busy } = useAction();
  return (
    <Async state={state}>
      {(d) => d.items.length === 0 ? <Empty title="No actions yet"><p>Every edit, approval and action shows up here, and most can be undone.</p></Empty> : (
        <div className="table-wrap"><table className="data" data-testid="action-runs">
          <thead><tr><th>Action</th>{!oid && <th>Object</th>}<th>Values</th><th>By</th><th>Status</th><th>When</th><th /></tr></thead>
          <tbody>
            {d.items.map((r) => (
              <tr key={r.id}>
                <td>{RUN_NAME[r.action_name] ?? human(r.action_name)}{oid && r.object_id !== oid && <div className="xs muted">run on <Link to={`/w/${ws}/objects/${r.object_id}`}>{r.object_title ?? r.object_id}</Link></div>}</td>
                {!oid && <td><Link to={`/w/${ws}/objects/${r.object_id}`}>{r.object_title ?? r.object_id}</Link></td>}
                <td className="small">{Object.entries(r.parameters).map(([k, v]) => `${human(k)}: ${show(v)}`).join(", ") || "–"}</td>
                <td className="small">{r.submitted_by}{r.via === "agent" && <> <Badge tone="info">AI agent</Badge></>}{r.via === "rule" && <> <Badge>automatic</Badge></>}</td>
                <td><Badge tone={RUN_TONE[r.status]}>{r.status}</Badge></td>
                <td className="nowrap xs muted">{stamp(r.created_at)}</td>
                <td>{canEdit && r.status === "applied" && <button className="btn sm" disabled={busy} onClick={() => run(() => post(`/workspaces/${ws}/action-runs/${r.id}/undo`), "Undone").then((ok) => { if (ok) { state.reload(); onChanged?.(); } })}><Undo2 size={13} /> Undo</button>}</td>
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
  r: { id: string; kind: string; status: string; payload: Record<string, unknown>; objects?: (NodeView & { properties: Record<string, unknown> })[] };
  ws: string; canEdit: boolean; onDone: () => void;
}) {
  const { run, busy } = useAction();
  const p = r.payload as { change?: string; property?: string; value?: unknown; link_name?: string; object_id?: string; related_object_id?: string; rationale?: string; proposed_by?: string; parameters?: Record<string, unknown>; edits?: Edit[]; linked?: string[][]; submitted_by?: string; via?: string; note?: string };
  const obj = r.objects?.find((o) => o.id === p.object_id);
  const advice = p.change === "ontology" || p.change === "other";
  const now = (name?: string) => show(name ? obj?.properties?.[name] : undefined);
  const row = (k: string, prop: string, next: string) => <tr key={k}><td>{human(prop)}</td><td className="muted">{now(prop)}</td><td style={{ fontWeight: 500 }}>{next}</td></tr>;
  const link = (id: string | undefined, text: string) => id ? <Link to={`/w/${ws}/objects/${id}`}>{text}</Link> : text;
  const after = (e: Edit) => e.parameter ? show(p.parameters?.[e.parameter]) : e.special === "today" ? "Date of approval" : e.special === "submitted_by" ? String(p.submitted_by) : show(e.value);
  const given = (e: Edit) => !e.parameter || p.parameters?.[e.parameter] !== undefined;
  const others = (p.edits ?? []).filter((e) => e.op === "set_linked").flatMap((e, i) => given(e) ? (p.linked?.[i] ?? []).map((id) => ({ e, o: r.objects?.find((x) => x.id === id), key: `${i}-${id}` })) : []);
  const rows = p.change === "set_property" ? [row("p", p.property ?? "", show(p.value))]
    : (p.edits ?? []).filter((e) => e.op === "set_property" && given(e)).map((e, i) => row(String(i), e.property ?? "", after(e)));
  const links = (p.edits ?? []).filter((e) => e.op === "add_link" && e.parameter && p.parameters?.[e.parameter]);
  const decide = (decision: "approve" | "reject", ok: string) => run(() => post(`/workspaces/${ws}/reviews/${r.id}/resolve`, { decision }), ok).then((x) => { if (x) onDone(); });
  return (
    <div className="stack" data-testid="approve-card">
      <p className="small">
        <Badge tone={r.kind === "agent_proposal" || p.via === "agent" ? "info" : ""}>{r.kind === "agent_proposal" || p.via === "agent" ? "AI agent" : p.via === "rule" ? "Automatic" : "Person"}</Badge>{" "}
        {p.proposed_by ?? p.submitted_by} {advice ? "suggests a change you would make yourself" : "asks to change"}{obj && <> {link(obj.id, obj.title)}</>}.
      </p>
      {(p.rationale || p.note) && <p className="small muted">Reason: {p.rationale || p.note}</p>}
      {rows.length > 0 && <table className="data"><thead><tr><th>Property</th><th>Now</th><th>After approval</th></tr></thead><tbody>{rows}</tbody></table>}
      {others.length > 0 && <div className="stack tight" data-testid="linked-changes">
        <p className="small"><b>Also changes {others.length} linked {others.length === 1 ? "record" : "records"}</b></p>
        <div className="table-wrap" style={{ maxHeight: 300, overflow: "auto" }}><table className="data"><thead><tr><th>Record</th><th>Property</th><th>Now</th><th>After approval</th></tr></thead>
          <tbody>{others.map(({ e, o, key }) => <tr key={key}><td>{o ? link(o.id, o.title) : "A record that is gone"}</td><td>{human(e.property ?? "")}</td><td className="muted">{show(o?.properties?.[e.property ?? ""])}</td><td style={{ fontWeight: 500 }}>{after(e)}</td></tr>)}</tbody></table></div>
      </div>}
      {p.change === "merge_objects" && <p className="small">Merge {link(p.related_object_id, "this object")} into {obj?.title}. The evidence and links move across.</p>}
      {p.change === "add_link" && <p className="small">Link {obj?.title} to {link(p.related_object_id, "this object")} as “{p.link_name ?? "related to"}”.</p>}
      {links.map((e, i) => <p key={i} className="small">Link {obj?.title} to {link(String(p.parameters?.[e.parameter!]), "this object")} as “{e.name}”.</p>)}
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
const OPS: [string, string][] = [["eq", "is"], ["ne", "is not"], ["gt", "is more than"], ["gte", "is at least"], ["lt", "is less than"], ["lte", "is at most"], ["is_set", "has a value"], ["is_empty", "is empty"]];
const propName = (s: string, known: string[]) => (known.includes(s) || /^[A-Za-z][A-Za-z0-9_]{0,79}$/.test(s) ? s : slug(s));
const slug = (s: string) => s.replace(/([a-z])([A-Z])/g, "$1_$2").toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^[^a-z]+|_+$/g, "").slice(0, 50);
interface InputRow { target: string; type: ParamType; required: boolean; choices: string }
interface FixedRow { property: string; source: "value" | "today" | "submitted_by"; value: string }
interface LinkedRow { link: string; property: string; source: string; value: string; when: string; op: string; than: string }
interface CheckRow { subject: string; op: string; value: string; message: string }

function DefineAction({ ws, types, links, interfaces, onDone, onClose }: { ws: string; types: TypeInfo[]; links: LinkInfo[]; interfaces: Interface[]; onDone: () => void; onClose: () => void }) {
  const [title, setTitle] = useState("");
  const [typeId, setTypeId] = useState(types[0]?.id ?? "");
  const [inputs, setInputs] = useState<InputRow[]>([{ target: "", type: "text", required: true, choices: "" }]);
  const [fixed, setFixed] = useState<FixedRow[]>([]);
  const [checks, setChecks] = useState<CheckRow[]>([]);
  const [linked, setLinked] = useState<LinkedRow[]>([]);
  const [approval, setApproval] = useState(true);
  const [ownerOnly, setOwnerOnly] = useState(false);
  const { run, busy } = useAction();
  const type = types.find((t) => t.id === typeId);
  const shape = interfaces.find((i) => i.id === typeId);
  const readable = ((type ?? shape)?.properties ?? []).map((p) => p.name);
  const props = readable.filter((n) => n !== type?.key_property);
  // One choice for each way to follow a link from this type: "<link id>:<direction>".
  const ways = !type ? [] : links.filter((l) => l.status !== "rejected").flatMap((l) => (["out", "in"] as const).flatMap((dir) => {
    const [mine, far] = dir === "out" ? [l.source_type_id, l.target_type_id] : [l.target_type_id, l.source_type_id];
    const other = types.find((t) => t.id === far);
    return mine === type.id && other ? [{ value: `${l.id}:${dir}`, other, label: `${other.name}, by “${l.name}”${mine === far ? (dir === "out" ? " (from this one)" : " (to this one)") : ""}` }] : [];
  }));
  const farProps = (way: string) => ways.find((w) => w.value === way)?.other;
  const patchRow = <T,>(rows: T[], set: (r: T[]) => void, i: number, change: Partial<T>) => set(rows.map((r, j) => (j === i ? { ...r, ...change } : r)));
  const remove = <T,>(rows: T[], set: (r: T[]) => void, i: number) => <button type="button" className="btn sm ghost icon" aria-label="Remove this row" onClick={() => set(rows.filter((_, j) => j !== i))}><Trash2 size={13} /></button>;
  const save = () => {
    const given = inputs.filter((r) => r.target.trim());
    const body = {
      name: slug(title), title, object_type_id: typeId, requires_approval: approval, required_role: ownerOnly ? "owner" : "editor",
      parameters: given.map((r) => ({ name: slug(r.target), label: r.target, type: r.type, required: r.required, choices: r.type === "choice" ? r.choices.split(",").map((c) => c.trim()).filter(Boolean) : [] })),
      edits: [
        ...given.map((r) => r.type === "object" ? { op: "add_link", name: r.target, parameter: slug(r.target) } : { op: "set_property", property: propName(r.target.trim(), props), parameter: slug(r.target) }),
        ...fixed.filter((r) => r.property).map((r) => ({ op: "set_property", property: propName(r.property.trim(), props), ...(r.source === "value" ? { value: r.value } : { special: r.source }) })),
        ...linked.filter((r) => r.link && r.property).map((r) => ({ op: "set_linked", link_type_id: r.link.split(":")[0], direction: r.link.split(":")[1], property: r.property,
          ...(r.source === "value" ? { value: r.value } : r.source.startsWith("input:") ? { parameter: r.source.slice(6) } : { special: r.source }),
          ...(r.when ? { only_if: { property: r.when, op: r.op, ...(r.op.startsWith("is_") ? {} : { value: r.than }) } } : {}) })),
      ],
      checks: checks.filter((r) => r.subject).map((r) => ({ property: r.subject, op: r.op, ...(r.op.startsWith("is_") ? {} : { value: r.value }), message: r.message || `${human(r.subject)} ${OPS.find((o) => o[0] === r.op)?.[1]} ${r.op.startsWith("is_") ? "" : r.value}`.trim() + " is required" })),
    };
    run(() => put(`/workspaces/${ws}/action-types`, body), "Action saved").then((r) => { if (r) { onDone(); onClose(); } });
  };
  return (
    <Modal title="New action" onClose={onClose} footer={<><button className="btn" onClick={onClose}>Cancel</button><button className="btn primary" disabled={busy || slug(title).length < 2 || !typeId} onClick={save}>Save action</button></>}>
      <Field label="What does it do?"><input className="input" placeholder="Raise the credit limit" value={title} onChange={(e) => setTitle(e.target.value)} /></Field>
      <Field label="Which objects does it change?"><select className="input" value={typeId} onChange={(e) => { setTypeId(e.target.value); setChecks([]); setLinked([]); }}>
        {types.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
        {interfaces.length > 0 && <optgroup label="Several types at once">{interfaces.map((i) => <option key={i.id} value={i.id} disabled={!!i.problem}>{i.name}</option>)}</optgroup>}
      </select></Field>
      {shape && <p className="small muted">Works on {shape.implementations.map((x) => types.find((t) => t.id === x.object_type_id)?.name).filter(Boolean).join(", ")}. Use the shared names: {props.join(", ")}. Each type's own property is changed.</p>}
      <datalist id="action-props">{props.map((p) => <option key={p} value={p} />)}</datalist>
      <div className="field stack tight"><span>Values the person fills in</span>
        {inputs.map((r, i) => (
          <div key={i} className="row wrap">
            <input className="input" style={{ width: 170 }} list="action-props" placeholder={r.type === "object" ? "Link name" : "Property"} aria-label="Property to fill in" value={r.target} onChange={(e) => patchRow(inputs, setInputs, i, { target: e.target.value })} />
            <select className="input" style={{ width: 120 }} aria-label="Kind of value" value={r.type} onChange={(e) => patchRow(inputs, setInputs, i, { type: e.target.value as ParamType })}>
              <option value="text">Text</option><option value="number">Number</option><option value="date">Date</option><option value="boolean">Yes or no</option><option value="choice">Choice</option><option value="object">Linked object</option>
            </select>
            {r.type === "choice" && <input className="input" style={{ width: 180 }} placeholder="Low, Medium, High" aria-label="Choices, separated by commas" value={r.choices} onChange={(e) => patchRow(inputs, setInputs, i, { choices: e.target.value })} />}
            <label className="check"><input type="checkbox" checked={r.required} onChange={(e) => patchRow(inputs, setInputs, i, { required: e.target.checked })} /> Required</label>
            {remove(inputs, setInputs, i)}
          </div>
        ))}
        <button type="button" className="btn sm" style={{ alignSelf: "flex-start" }} onClick={() => setInputs([...inputs, { target: "", type: "text", required: true, choices: "" }])}><Plus size={13} /> Add a value</button>
      </div>
      <div className="field stack tight"><span>Values set automatically</span>
        {fixed.map((r, i) => (
          <div key={i} className="row wrap">
            <input className="input" style={{ width: 170 }} list="action-props" placeholder="Property" aria-label="Property to set" value={r.property} onChange={(e) => patchRow(fixed, setFixed, i, { property: e.target.value })} />
            <select className="input" style={{ width: 160 }} aria-label="Where the value comes from" value={r.source} onChange={(e) => patchRow(fixed, setFixed, i, { source: e.target.value as FixedRow["source"] })}><option value="value">This value</option><option value="today">Date it is applied</option><option value="submitted_by">Who asked for it</option></select>
            {r.source === "value" && <input className="input" style={{ width: 140 }} aria-label="Value" value={r.value} onChange={(e) => patchRow(fixed, setFixed, i, { value: e.target.value })} />}
            {remove(fixed, setFixed, i)}
          </div>
        ))}
        <button type="button" className="btn sm" style={{ alignSelf: "flex-start" }} onClick={() => setFixed([...fixed, { property: "", source: "value", value: "" }])}><Plus size={13} /> Add an automatic value</button>
      </div>
      {ways.length > 0 && <div className="field stack tight"><span>Also change linked records</span>
        {linked.map((r, i) => {
          const far = farProps(r.link); const set = (change: Partial<LinkedRow>) => patchRow(linked, setLinked, i, change);
          return (
            <div key={i} className="row wrap">
              <select className="input" style={{ width: 230 }} aria-label="Which linked records" value={r.link} onChange={(e) => set({ link: e.target.value, property: "", when: "" })}><option value="">Every linked…</option>{ways.map((w) => <option key={w.value} value={w.value}>{w.label}</option>)}</select>
              <select className="input" style={{ width: 150 }} aria-label="Property to change on them" value={r.property} onChange={(e) => set({ property: e.target.value })}><option value="">Property…</option>{far?.properties.filter((p) => p.name !== far.key_property).map((p) => <option key={p.name}>{p.name}</option>)}</select>
              <select className="input" style={{ width: 160 }} aria-label="Where their value comes from" value={r.source} onChange={(e) => set({ source: e.target.value })}><option value="value">This value</option>{inputs.filter((x) => x.target.trim() && x.type !== "object").map((x) => <option key={x.target} value={`input:${slug(x.target)}`}>The {x.target} filled in</option>)}<option value="today">Date it is applied</option><option value="submitted_by">Who asked for it</option></select>
              {r.source === "value" && <input className="input" style={{ width: 120 }} aria-label="Value for them" value={r.value} onChange={(e) => set({ value: e.target.value })} />}
              <span className="small muted">only where</span>
              <select className="input" style={{ width: 150 }} aria-label="Only where this property" value={r.when} onChange={(e) => set({ when: e.target.value })}><option value="">Always</option>{far?.properties.map((p) => <option key={p.name}>{p.name}</option>)}</select>
              {r.when && <select className="input" style={{ width: 130 }} aria-label="Comparison for them" value={r.op} onChange={(e) => set({ op: e.target.value })}>{OPS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select>}
              {r.when && !r.op.startsWith("is_") && <input className="input" style={{ width: 110 }} aria-label="Value to compare them with" value={r.than} onChange={(e) => set({ than: e.target.value })} />}
              {remove(linked, setLinked, i)}
            </div>
          );
        })}
        <button type="button" className="btn sm" style={{ alignSelf: "flex-start" }} onClick={() => setLinked([...linked, { link: ways.length === 1 ? ways[0].value : "", property: "", source: "value", value: "", when: "", op: "eq", than: "" }])}><Plus size={13} /> Add a linked change</button>
      </div>}
      <div className="field stack tight"><span>Only allow it when</span>
        {checks.map((r, i) => (
          <div key={i} className="row wrap">
            <select className="input" style={{ width: 150 }} aria-label="Property to check" value={r.subject} onChange={(e) => patchRow(checks, setChecks, i, { subject: e.target.value })}><option value="">Property…</option>{readable.map((p) => <option key={p}>{p}</option>)}</select>
            <select className="input" style={{ width: 130 }} aria-label="Comparison" value={r.op} onChange={(e) => patchRow(checks, setChecks, i, { op: e.target.value })}>{OPS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select>
            {!r.op.startsWith("is_") && <input className="input" style={{ width: 110 }} aria-label="Value to compare with" value={r.value} onChange={(e) => patchRow(checks, setChecks, i, { value: e.target.value })} />}
            <input className="input" style={{ width: 220 }} placeholder="Message when it is not allowed" aria-label="Message when it is not allowed" value={r.message} onChange={(e) => patchRow(checks, setChecks, i, { message: e.target.value })} />
            {remove(checks, setChecks, i)}
          </div>
        ))}
        <button type="button" className="btn sm" style={{ alignSelf: "flex-start" }} onClick={() => setChecks([...checks, { subject: "", op: "eq", value: "", message: "" }])}><Plus size={13} /> Add a check</button>
      </div>
      <label className="check"><input type="checkbox" checked={approval} onChange={(e) => setApproval(e.target.checked)} /> Someone must approve each request (AI agents always need approval)</label>
      <label className="check"><input type="checkbox" checked={ownerOnly} onChange={(e) => setOwnerOnly(e.target.checked)} /> Only owners can use it</label>
    </Modal>
  );
}

export function ActionTypesPanel({ ws, types, links, interfaces, onChanged }: { ws: string; types: TypeInfo[]; links: LinkInfo[]; interfaces: Interface[]; onChanged: () => void }) {
  const state = useApi<{ role: string; items: ActionType[] }>(`/workspaces/${ws}/action-types`, [ws]);
  const [defining, setDefining] = useState(false);
  const { run, busy } = useAction();
  const owner = state.data?.role === "owner";
  const done = () => { state.reload(); onChanged(); };
  return (
    <div className="panel">
      <div className="panel-head"><h2>Your actions</h2>{owner && <button className="btn primary" onClick={() => setDefining(true)}><Plus size={14} /> New action</button>}</div>
      <Async state={state}>
        {(d) => d.items.length === 0 ? <Empty title="No actions defined yet"><p>{owner ? "Define the changes your team makes often, such as raising a credit limit. People and AI agents then use the same checked form." : "An owner can define the changes your team makes often."}</p></Empty> : (
          <div className="table-wrap"><table className="data" data-testid="action-types">
            <thead><tr><th>Action</th><th>Changes</th><th>Asks for</th><th>Checks</th><th>Approval</th><th>Version</th><th /></tr></thead>
            <tbody>{d.items.map((a) => (
              <tr key={a.id}>
                <td style={{ fontWeight: 500 }}>{a.title}{a.required_role === "owner" && <> <Badge>owners only</Badge></>}</td>
                <td><TypeChip name={a.object_type} />
                  {a.object_type_id !== a.applies_to[0] && a.applies_to.length > 0 && <div className="xs muted">{a.applies_to_names.join(", ")}</div>}
                  {a.also_changes.map((x, i) => <div key={i} className="xs muted">and {human(x.property).toLowerCase()} of each linked {x.type}</div>)}
                  {a.left_out.map((x) => <div key={x} className="xs muted">Not used where: {x}</div>)}
                  {a.problem && <div className="xs" style={{ color: "var(--warn)" }}>{a.problem}</div>}</td>
                <td className="small">{a.parameters.map((p) => p.label || human(p.name)).join(", ") || "–"}</td>
                <td className="small">{a.checks.map((c) => c.message).join("; ") || "–"}</td>
                <td>{a.requires_approval ? <Badge tone="info">needs approval</Badge> : <Badge>people run it directly</Badge>}</td>
                <td className="num">{a.version}</td>
                <td>{owner && <button className="btn sm" disabled={busy} onClick={() => run(() => del(`/workspaces/${ws}/action-types/${a.id}`), "Action retired. Its history stays.").then((r) => { if (r) done(); })}>Retire</button>}</td>
              </tr>
            ))}</tbody>
          </table></div>
        )}
      </Async>
      {defining && <DefineAction ws={ws} types={types} links={links} interfaces={interfaces} onDone={done} onClose={() => setDefining(false)} />}
    </div>
  );
}
