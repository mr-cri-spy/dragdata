import { Link, useParams } from "react-router-dom";
import { ArrowRight, Trash2 } from "lucide-react";
import { del } from "../api";
import { num, show } from "../format";
import { Async, Badge, Empty, Modal, useAction, useApi } from "./ui";

// ------------------------------------------------------------------ before a file is deleted
interface Moved { name: string; title: string; kind: "metric" | "rule"; percent: boolean; before: number | string | null; after: number | string | null; problem: string | null; groups_changed: number; moved: boolean }
interface FileImpact {
  measured: boolean; note: string | null; links_removed: number; measures_not_checked: number;
  objects: { type: string; removed: number; changed: number; unchanged: number }[]; measures: Moved[];
}

function value(v: number | string | null, percent: boolean) {
  if (v === null) return "no value";
  const n = Number(v);
  if (!Number.isFinite(n)) return show(v);
  return percent ? `${num(Math.round(n * 10000) / 100)}%` : num(n);
}

function Changes({ d }: { d: FileImpact }) {
  if (!d.measured) return <p className="small">{d.note}.</p>;
  const moved = d.measures.filter((m) => m.moved || m.problem);
  const still = d.measures.length - moved.length;
  return (
    <>
      {d.objects.length === 0 ? <p className="small">No object in the graph comes from this file.</p> : (
        <div className="table-wrap"><table className="data">
          <thead><tr><th>Objects</th><th className="num">Removed</th><th className="num">Changed</th><th className="num">Not affected</th></tr></thead>
          <tbody>{d.objects.map((o) => <tr key={o.type}><td style={{ fontWeight: 500 }}>{o.type}</td><td className="num">{num(o.removed)}</td><td className="num">{num(o.changed)}</td><td className="num">{num(o.unchanged)}</td></tr>)}</tbody>
        </table></div>
      )}
      {d.links_removed > 0 && <p className="small">{num(d.links_removed)} {d.links_removed === 1 ? "link goes" : "links go"} away.</p>}
      {moved.length > 0 && (
        <div className="table-wrap"><table className="data" data-testid="moved">
          <thead><tr><th>Metric or rule</th><th className="num">Now</th><th className="num">After</th></tr></thead>
          <tbody>{moved.map((m) => (
            <tr key={m.name}>
              <td style={{ fontWeight: 500 }}>{m.title}{m.groups_changed > 0 && <div className="xs muted" style={{ fontWeight: 400 }}>{num(m.groups_changed)} {m.groups_changed === 1 ? "group changes" : "groups change"}</div>}{m.problem && <div className="xs muted" style={{ fontWeight: 400 }}>{m.problem}</div>}</td>
              <td className="num nowrap">{value(m.before, m.percent)}</td>
              <td className="num nowrap"><ArrowRight size={12} aria-hidden style={{ verticalAlign: "-1px", marginRight: 6 }} />{value(m.after, m.percent)}</td>
            </tr>
          ))}</tbody>
        </table></div>
      )}
      {still > 0 && <p className="small muted">{moved.length ? `${still} other ${still === 1 ? "metric or rule keeps its" : "metrics and rules keep their"} value.` : "No metric or rule changes its value."}</p>}
      {d.measures_not_checked > 0 && <p className="small muted">{d.measures_not_checked} more use this data and were not worked out.</p>}
    </>
  );
}

/** Shows what a delete would do, worked out by doing it and taking it back, before the person confirms. */
export function DeleteFile({ id, filename, onClose, onDeleted }: { id: string; filename: string; onClose: () => void; onDeleted: () => void }) {
  const { ws = "" } = useParams();
  const state = useApi<FileImpact>(`/workspaces/${ws}/files/${id}/impact`);
  const { run, busy } = useAction();
  return (
    <Modal title={`Delete ${filename}?`} onClose={onClose} footer={<>
      <button className="btn" onClick={onClose}>Keep it</button>
      <button className="btn danger solid" disabled={busy || state.loading || !!state.error} onClick={() => run(() => del(`/workspaces/${ws}/files/${id}`), "File deleted").then((r) => { if (r) { onClose(); onDeleted(); } })}><Trash2 size={13} /> Delete for good</button>
    </>}>
      <p className="small">The stored file and everything read from it are deleted. This cannot be undone. The result below is worked out now, so a file loaded in the meantime can change it.</p>
      <Async state={state} rows={3}>{(d) => <Changes d={d} />}</Async>
    </Modal>
  );
}

// ------------------------------------------------------------------ what uses a type
interface Read { property: string | null; how: string }
export interface Usage {
  type: { id: string; name: string }; properties: string[];
  fed_by: { property: string; column: string; table: string; file_id: string; filename: string }[];
  used_by: { kind: string; name: string; title: string; reads: Read[] }[];
}

export function UsageModal({ type, onClose, onReject }: { type: { id: string; name: string }; onClose: () => void; onReject?: () => void }) {
  const { ws = "" } = useParams();
  const state = useApi<Usage>(`/workspaces/${ws}/ontology/types/${type.id}/usage`);
  const uses = (d: Usage, p: string | null) => d.used_by.flatMap((u) => u.reads.filter((r) => r.property === p).map((r) => ({ ...u, how: r.how })));
  const list = (items: (Usage["used_by"][number] & { how: string })[]) => items.map((u) => (
    <div key={u.kind + u.name}>{u.title} <span className="xs muted">{u.kind === "automation" ? "automatic request" : u.kind}, {u.how}</span></div>
  ));
  return (
    <Modal wide title={onReject ? `Reject ${type.name}?` : `What uses ${type.name}`} onClose={onClose} footer={onReject && <>
      <button className="btn" onClick={onClose}>Keep it</button>
      <button className="btn danger solid" disabled={state.loading} onClick={() => { onClose(); onReject(); }}>Reject</button>
    </>}>
      <Async state={state}>{(d) => {
        const whole = uses(d, null);
        return (
          <>
            {onReject && <p className="small">{d.used_by.length === 0 ? "Nothing else uses this type." : `${d.used_by.length === 1 ? "One thing below may stop" : `The ${d.used_by.length} things below may stop`} working until you approve the type again.`}</p>}
            {whole.length > 0 && <div className="small stack tight"><strong>The type as a whole</strong>{list(whole)}</div>}
            {d.properties.length === 0 ? <Empty title="This type has no properties" /> : (
              <div className="table-wrap"><table className="data">
                <thead><tr><th>Property</th><th>Comes from</th><th>Used by</th></tr></thead>
                <tbody>{d.properties.map((p) => {
                  const from = d.fed_by.filter((f) => f.property === p);
                  const by = uses(d, p);
                  return (
                    <tr key={p}>
                      <td style={{ fontWeight: 500 }}>{p}</td>
                      <td className="small">{from.length === 0 ? <span className="muted">No file</span> : from.map((f, i) => <div key={i}>{f.filename}<span className="xs muted">, {f.column}</span></div>)}
                        {new Set(from.map((f) => f.file_id)).size === 1 && by.length > 0 && <Badge tone="warn">Only source</Badge>}</td>
                      <td className="small">{by.length ? list(by) : <span className="muted">Nothing</span>}</td>
                    </tr>
                  );
                })}</tbody>
              </table></div>
            )}
            {!onReject && <p className="xs muted">To see what deleting a file would change, use the delete button on the <Link to={`/w/${ws}/uploads`}>Uploads</Link> page. It shows the result first.</p>}
          </>
        );
      }}</Async>
    </Modal>
  );
}
