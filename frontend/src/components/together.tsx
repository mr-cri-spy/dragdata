/** Properties that belong together, such as the street, city and PIN code of an address. */
import { useState } from "react";
import { useParams } from "react-router-dom";
import { ArrowUp, X } from "lucide-react";
import { del, post, put } from "../api";
import { show } from "../format";
import type { ObjectType } from "../pages/Ontology";
import { isGroups } from "./groups";
import { Field, Modal, useAction } from "./ui";

export interface InGroup { name: string; at: number }
interface Grouped { name: string; group?: InGroup }

/** The groups of a type: each name with its properties, in order. */
export function groupsOf(properties: Grouped[]): Map<string, string[]> {
  const found = new Map<string, Grouped[]>();
  for (const p of properties) if (p.group) found.set(p.group.name, [...(found.get(p.group.name) ?? []), p]);
  return new Map([...found].map(([name, ps]) => [name, ps.sort((a, b) => a.group!.at - b.group!.at).map((p) => p.name)]));
}

/** `onRefused` reads the type again: the group can have changed since this was opened. */
export function GroupForm({ type, name: old, onClose, onSaved, onRefused }: { type: ObjectType; name?: string; onClose: () => void; onSaved: () => void; onRefused: () => void }) {
  const { ws = "" } = useParams();
  const [name, setName] = useState(old ?? ""), [chosen, setChosen] = useState<string[]>(old ? groupsOf(type.properties).get(old) ?? [] : []);
  const [was] = useState(chosen);  // so that nobody's change is lost that was saved while this is open
  const { run, busy } = useAction();
  const free = type.properties.filter((p) => !chosen.includes(p.name) && !isGroups(p.type) && (!p.group || p.group.name === old) && ![type.key_property, type.title_property, "name"].includes(p.name));
  const at = `/workspaces/${ws}/ontology/types/${type.id}/property-groups`;
  const same = [...groupsOf(type.properties).keys()].find((g) => g !== old && g.toLowerCase() === name.trim().replace(/\s+/g, " ").toLowerCase());
  return (
    <Modal title={old ? `The group ${old}` : `Properties of ${type.name} that belong together`} onClose={onClose} footer={<>
      {old && <button className="btn" style={{ marginRight: "auto" }} disabled={busy} onClick={() => run(() => del(`${at}/${encodeURIComponent(old)}?${was.map((p) => `was=${encodeURIComponent(p)}`).join("&")}`), `${old} is no longer a group`).then((r) => (r ? onSaved() : onRefused()))}>Take apart</button>}
      <button className="btn" onClick={onClose}>Cancel</button>
      <button className="btn primary" disabled={busy || !name.trim() || !!same || chosen.length < 2} onClick={() => run(() => put(at, { name, properties: chosen, was }), "Group saved").then((r) => (r ? onSaved() : onRefused()))}>Save</button>
    </>}>
      {!old && <Field label="Name"><input className="input" maxLength={80} placeholder="Address" value={name} onChange={(e) => setName(e.target.value)} /></Field>}
      {same && <p className="small" style={{ color: "var(--warn)" }}>There is already a group {same}</p>}
      <div className="stack tight" data-testid="group-properties">{chosen.map((p, i) => (
        <div key={p} className="row between"><span className="mono small">{p}</span><span className="row">
          {i > 0 && <button className="btn sm ghost icon" aria-label={`Move ${p} up`} onClick={() => setChosen(chosen.map((x, j) => (j === i - 1 ? p : j === i ? chosen[i - 1] : x)))}><ArrowUp size={13} /></button>}
          <button className="btn sm ghost icon" aria-label={`Leave out ${p}`} onClick={() => setChosen(chosen.filter((x) => x !== p))}><X size={13} /></button>
        </span></div>
      ))}</div>
      {free.length > 0 && chosen.length < 20 && <Field label="Add a property"><select className="input" value="" onChange={(e) => e.target.value && setChosen([...chosen, e.target.value])}><option value="">Choose one</option>{free.map((p) => <option key={p.name}>{p.name}</option>)}</select></Field>}
      <p className="xs muted">They are shown together and can be changed as one. Their values never come from sources that disagree: if one file gives a street in Pune and a later one says Mumbai, the record shows Mumbai without that street. Each stays a property of its own for filters, metrics and files.</p>
    </Modal>
  );
}

/** The number that a text says, or the text itself where a number would lose some of its digits. */
function exactly(v: string): number | string {
  const plain = v.replace(/^(-?)0+(?=\d)/, "$1").replace(/(\.\d*?)0+$/, "$1").replace(/\.$/, "");
  return String(Number(v)) === plain ? Number(v) : v;
}

/** Changes several properties of a record as one edit. Only what the person changed is sent, also if the record changed meanwhile. */
export function EditTogether({ ws, oid, name, properties, values, onDone, onClose }: { ws: string; oid: string; name: string; properties: { name: string; type: string }[]; values: Record<string, unknown>; onDone: () => void; onClose: () => void }) {
  const text = (v: unknown) => (v === null || v === undefined ? "" : typeof v === "object" ? show(v) : String(v));
  const [now, setNow] = useState<Record<string, string>>(() => Object.fromEntries(properties.map((p) => [p.name, text(values[p.name])])));
  const [opened] = useState(now);
  const [note, setNote] = useState("");
  const { run, busy } = useAction();
  const changed = properties.filter((p) => now[p.name] !== opened[p.name]);
  const typed = (p: { name: string; type: string }) => { const v = now[p.name].trim(); return !v ? null : ["integer", "decimal"].includes(p.type) && /^-?\d{1,15}(\.\d+)?$/.test(v) ? exactly(v) : v; };
  return (
    <Modal title={`Edit ${name}`} onClose={onClose} footer={<>
      <button className="btn" onClick={onClose}>Cancel</button>
      <button className="btn primary" disabled={busy || !changed.length} onClick={() => run(() => post(`/workspaces/${ws}/objects/${oid}/properties/together`, { values: Object.fromEntries(changed.map((p) => [p.name, typed(p)])), note }), `${name} updated`).then((r) => { if (r) { onDone(); onClose(); } })}>Save</button>
    </>}>
      {properties.map((p) => <Field key={p.name} label={p.name}><input className="input" value={now[p.name]} onChange={(e) => setNow({ ...now, [p.name]: e.target.value })} /></Field>)}
      <Field label="Reason (recorded in the audit log)"><input className="input" value={note} onChange={(e) => setNote(e.target.value)} /></Field>
      <p className="small muted">What you change becomes one edit, which can be undone as one. The values from source files stay on record.</p>
    </Modal>
  );
}
