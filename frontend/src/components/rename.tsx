import { useState } from "react";
import { useParams } from "react-router-dom";
import { post } from "../api";
import type { Usage } from "./impact";
import { Async, Modal, useAction, useApi, useToast } from "./ui";

/** What a person has to put right after a rename. There is nothing to say yet when the rename is only asked for, or in a draft. */
export const leftOver = (r: { updated?: string[] }) => r.updated?.find((u) => u.endsWith("by a person"));

/** Renames a property on the type and in everything that uses it, after listing what that is. */
export function RenameProperty({ type, property, onClose, onRenamed }: { type: { id: string; name: string }; property: string; onClose: () => void; onRenamed: () => void }) {
  const { ws = "" } = useParams();
  const [to, setTo] = useState(property);
  const { run, busy } = useAction();
  const toast = useToast();
  const usage = useApi<Usage>(`/workspaces/${ws}/ontology/types/${type.id}/usage`);
  const save = () => run(() => post<{ updated?: string[] }>(`/workspaces/${ws}/ontology/types/${type.id}/rename-property`, { property, to: to.trim() }),
    `${property} is now ${to.trim()}`).then((r) => { if (r) { onClose(); onRenamed(); const left = leftOver(r); if (left) toast(left, true); } });
  return (
    <Modal title={`Rename ${property}`} onClose={onClose} footer={<>
      <button className="btn" onClick={onClose}>Cancel</button>
      <button className="btn primary" form="rename-property" disabled={busy || !to.trim() || to.trim() === property}>Rename</button>
    </>}>
      <form id="rename-property" className="stack tight" onSubmit={(e) => { e.preventDefault(); save(); }}>
        <label className="small" htmlFor="rename-to">New name</label>
        <input id="rename-to" className="input" value={to} maxLength={80} autoComplete="off" onChange={(e) => setTo(e.target.value)} />
        <span className="xs muted">Letters, digits and underscores.</span>
      </form>
      <Async state={usage} rows={2}>{(d) => {
        const by = d.used_by.filter((u) => u.reads.some((r) => r.property === property));
        return by.length === 0 ? <p className="small">No formula, metric, rule, action, interface or saved query uses it.</p> : (
          <div className="small stack tight">
            <strong>These follow the new name and keep working</strong>
            {by.map((u) => <div key={u.kind + u.name}>{u.title} <span className="xs muted">{u.kind === "automation" ? "automatic request" : u.kind === "query" ? "saved query" : u.kind}</span></div>)}
            {by.some((u) => u.kind === "query") && <p className="xs muted">A saved query cannot always follow, for example when another table in it has a column with the same name. You are told when it could not.</p>}
          </div>
        );
      }}</Async>
      <p className="xs muted">No value changes. Files loaded later under the old column name feed the new name. Exports and other systems that read the old name need updating.</p>
    </Modal>
  );
}
