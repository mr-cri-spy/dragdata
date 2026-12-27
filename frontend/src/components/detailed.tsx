/** Links that carry their own details: read through the records in between, such as the order lines between a customer and a product. */
import { useState } from "react";
import { Link } from "react-router-dom";
import { Plus, Trash2, Zap } from "lucide-react";
import { del, put } from "../api";
import { num, show } from "../format";
import type { LinkType, ObjectType } from "../pages/Ontology";
import { Empty, Field, Modal, TypeChip, useAction } from "./ui";

export interface DetailedLink { id: string; name: string; through: string; from_link: string; to_link: string; from_type: string | null; to_type: string | null; problem: string | null }
export interface DetailedOn { id: string; name: string; back: boolean; through: string; type: string; total: number; columns: string[]; items: { other: { id: string; title: string }; record: { id: string; title: string }; values: unknown[] }[] }

const farEnd = (l: LinkType, through: string) => (l.source_type_id === through ? l.target_type_id : l.source_type_id);
/** The links of a type that can be one half: they lead to another type. */
const halves = (links: LinkType[], through: string) => links.filter((l) => l.status !== "rejected" && l.source_type_id !== l.target_type_id && [l.source_type_id, l.target_type_id].includes(through));

function Define({ ws, types, links, onDone, onClose }: { ws: string; types: ObjectType[]; links: LinkType[]; onDone: () => void; onClose: () => void }) {
  const able = types.filter((t) => t.status !== "rejected" && halves(links, t.id).length > 1);
  const [f, setF] = useState({ name: "", through: "", from: "", to: "" });
  const { run, busy } = useAction();
  const of = halves(links, f.through), nameOf = (id: string) => types.find((t) => t.id === id)?.name ?? "record";
  const choose = (through: string) => { const h = halves(links, through); setF({ ...f, through, from: h[0]?.id ?? "", to: h[1]?.id ?? "" }); };
  const end = (id: string) => { const l = of.find((x) => x.id === id); return l ? nameOf(farEnd(l, f.through)) : "…"; };
  const pick = (label: string, at: "from" | "to") => <Field label={label}><select className="input" value={f[at]} onChange={(e) => setF({ ...f, [at]: e.target.value })}>{of.map((l) => <option key={l.id} value={l.id}>{nameOf(farEnd(l, f.through))} ({l.name})</option>)}</select></Field>;
  return (
    <Modal title="New link with details" onClose={onClose} footer={<><button className="btn" onClick={onClose}>Cancel</button><button className="btn primary" disabled={busy || f.name.trim().length < 2 || !f.through || f.from === f.to} onClick={() => run(() => put(`/workspaces/${ws}/ontology/detailed-links`, { name: f.name, through: f.through, from_link: f.from, to_link: f.to }), "Link saved").then((r) => { if (r) { onDone(); onClose(); } })}>Save</button></>}>
      {able.length === 0 ? <p className="small">No type is linked to two others yet. A file whose rows name two records, such as the customer and the product of an order line, gives one.</p> : <>
        <Field label="Which records are in between?"><select className="input" value={f.through} onChange={(e) => choose(e.target.value)}><option value="">Choose…</option>{able.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}</select></Field>
        {f.through && <>{pick("From", "from")}{pick("To", "to")}
          <Field label="What is the link called?"><input className="input" maxLength={80} placeholder="bought" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
          <p className="small muted">{f.from === f.to ? "Choose two different links." : `${end(f.from)} ${f.name.trim() || "…"} ${end(f.to)}. The properties of each ${nameOf(f.through)} are the details. Nothing is copied.`}</p></>}
      </>}
    </Modal>
  );
}

const slug = (s: string) => s.replace(/([a-z])([A-Z])/g, "$1_$2").toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^[^a-z]+|_+$/g, "").slice(0, 40);

/** An action that makes one: the person picks both ends and fills in the details. */
function maker(d: DetailedLink, types: ObjectType[], links: LinkType[]) {
  const t = types.find((x) => x.id === d.through), a = links.find((l) => l.id === d.from_link), b = links.find((l) => l.id === d.to_link);
  // An action links the record it makes to a chosen one, so both links must start at the record in between.
  if (!t?.key_property || !a || !b || a.source_type_id !== t.id || b.source_type_id !== t.id) return null;
  const nameOf = (id: string) => types.find((x) => x.id === id)?.name ?? "record";
  const same = a.target_type_id === b.target_type_id;
  const ends = [{ l: a, label: `${same ? "From " : ""}${nameOf(a.target_type_id)}` }, { l: b, label: `${same ? "To " : ""}${nameOf(b.target_type_id)}` }].map((e) => ({ ...e, name: slug(e.label) }));
  const own = t.properties.filter((p) => p.name !== t.key_property && p.name !== a.via_property && p.name !== b.via_property && !ends.some((e) => e.name === slug(p.name))).slice(0, 15);
  const kind = (type: string) => (["integer", "decimal", "number", "currency"].includes(type) ? "number" : type === "date" ? "date" : type === "boolean" ? "boolean" : "text");
  return {
    name: `add_${slug(d.name)}`, title: `Add: ${nameOf(a.target_type_id)} ${d.name} ${nameOf(b.target_type_id)}`, object_type_id: t.id, starts_from: "nothing", requires_approval: false,
    parameters: [...ends.map((e) => ({ name: e.name, label: e.label, type: "object", object_type_id: e.l.target_type_id })), ...own.map((p) => ({ name: slug(p.name), label: p.name, type: kind(p.type), required: false }))],
    edits: [{ op: "create_object", object_type_id: t.id, values: own.map((p) => ({ property: p.name, parameter: slug(p.name) })) }, ...ends.map((e) => ({ op: "add_link", name: e.l.name, parameter: e.name }))],
  };
}

export function DetailedLinksPanel({ ws, items, types, links, canEdit, isOwner, onChanged }: { ws: string; items: DetailedLink[]; types: ObjectType[]; links: LinkType[]; canEdit: boolean; isOwner: boolean; onChanged: () => void }) {
  const [adding, setAdding] = useState(false);
  const { run, busy } = useAction();
  const nameOf = (id: string | null) => types.find((t) => t.id === id)?.name;
  return (
    <div className="panel" data-testid="detailed-links">
      <div className="panel-head"><h2>Links with details</h2>{canEdit && <button className="btn primary" onClick={() => setAdding(true)}><Plus size={14} /> New link with details</button>}</div>
      {items.length === 0 ? <Empty title="None yet"><p>When records stand between two others, such as order lines between customers and products, name that link here. Each record then shows the other side, with the amount and the date.</p></Empty> : (
        <div className="table-wrap"><table className="data">
          <thead><tr><th>Link</th><th>From</th><th>To</th><th>Details on</th><th /></tr></thead>
          <tbody>{items.map((d) => {
            const action = isOwner && !d.problem ? maker(d, types, links) : null;
            return (
              <tr key={d.id}>
                <td style={{ fontWeight: 500 }}>{d.name}{d.problem && <div className="xs" style={{ color: "var(--warn)" }}>{d.problem}</div>}</td>
                <td>{d.from_type && <TypeChip name={nameOf(d.from_type)} />}</td><td>{d.to_type && <TypeChip name={nameOf(d.to_type)} />}</td>
                <td><TypeChip name={nameOf(d.through)} /></td>
                <td className="nowrap">{action && <button className="btn sm" style={{ marginRight: 6 }} disabled={busy} title="People then choose both sides and fill in the details" onClick={() => run(() => put(`/workspaces/${ws}/action-types`, action), "Action saved. It is under Actions, where you can run it.")}><Zap size={13} /> Make an action to add one</button>}
                  {canEdit && <button className="btn sm ghost icon" aria-label={`Delete the link ${d.name}`} title="Delete the link. The records in between stay" disabled={busy} onClick={() => run(() => del(`/workspaces/${ws}/ontology/detailed-links/${encodeURIComponent(d.name)}`), "Link deleted. The records in between stay.").then((r) => { if (r) onChanged(); })}><Trash2 size={13} /></button>}</td>
              </tr>
            );
          })}</tbody>
        </table></div>
      )}
      {adding && <Define ws={ws} types={types} links={links} onDone={onChanged} onClose={() => setAdding(false)} />}
    </div>
  );
}

/** What one record is linked to in this way, on its page. */
export function DetailedOnObject({ ws, items }: { ws: string; items: DetailedOn[] }) {
  return <>{items.map((d) => (
    <div key={d.id + d.back} className="panel" data-testid="detailed-on">
      <div className="panel-head"><h2>{d.back ? `${d.type} that ${d.name} this` : `${d.name.charAt(0).toUpperCase()}${d.name.slice(1)}`} <span className="muted">({num(d.total)})</span></h2></div>
      <div className="table-wrap"><table className="data">
        <thead><tr><th>{d.type}</th>{d.columns.map((c) => <th key={c}>{c}</th>)}<th>{d.through}</th></tr></thead>
        <tbody>{d.items.map((i) => (
          <tr key={i.record.id + i.other.id}><td style={{ fontWeight: 500 }}><Link to={`/w/${ws}/objects/${i.other.id}`}>{i.other.title}</Link></td>
            {i.values.map((v, n) => <td key={d.columns[n]}>{v == null || v === "" ? "–" : show(v)}</td>)}
            <td className="small"><Link to={`/w/${ws}/objects/${i.record.id}`}>{i.record.title}</Link></td></tr>
        ))}</tbody>
      </table></div>
      {d.total > d.items.length && <p className="panel-body xs muted">Showing {num(d.items.length)} of {num(d.total)}. Explore shows them all.</p>}
    </div>
  ))}</>;
}
