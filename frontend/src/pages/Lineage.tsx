import { useState, type ReactNode } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { ChevronRight } from "lucide-react";
import { get, qs, type NodeView } from "../api";
import { FlowView } from "../components/flow";
import { PageHead } from "../components/Shell";
import { Async, Badge, Empty, TypeChip, describeLocation, useApi } from "../components/ui";
import { show, stamp } from "../format";

interface Chain {
  property: string; value: unknown; active: boolean;
  file: { id: string; filename: string; sha256?: string } | null; location: unknown;
  record: { id: string; row_number: number; raw: Record<string, unknown> } | null;
  dataset: { id: string; name: string } | null;
  mapping: { column: string | null; kind: string | null; transform: string | null; rationale?: string | null; status?: string } | null;
  asserted_at: string;
}
interface LineageData {
  object: NodeView & { properties: Record<string, unknown> };
  chains: Chain[];
  dependents: { id: string; direction: string; link_type: string; other: NodeView }[];
}

function Step({ k, children, cls = "" }: { k: string; children: ReactNode; cls?: string }) {
  return (
    <div className={`chain-step ${cls}`}>
      <div className="k">{k}</div>
      <div>{children}</div>
    </div>
  );
}

function sourceFileName(c: Chain): string | null {
  const location = c.location && typeof c.location === "object"
    ? c.location as Record<string, unknown> : {};
  return c.file?.filename ?? (typeof location.file === "string" ? location.file : null);
}

function sourceRecordLabel(c: Chain): string | null {
  const location = c.location && typeof c.location === "object"
    ? c.location as Record<string, unknown> : {};
  const externalId = location.external_id;
  if (!externalId) return null;
  const kind = typeof location.record_type === "string" ? location.record_type : "source";
  return `${kind} · ${String(externalId)}`;
}
const Arrow = () => <div className="chain-arrow" aria-hidden><ChevronRight size={16} /></div>;

function Picker() {
  const { ws = "" } = useParams();
  const nav = useNavigate();
  const [q, setQ] = useState("");
  const [res, setRes] = useState<NodeView[] | null>(null);
  return (
    <div className="panel">
      <div className="panel-body stack">
        <p className="muted">Choose an object to trace each of its values back to the file, row and mapping that produced it.</p>
        <form className="row" onSubmit={async (e) => {
          e.preventDefault();
          const r = await get<{ items: NodeView[] }>(`/workspaces/${ws}/objects${qs({ q, size: 25, include_stubs: false })}`);
          setRes(r.items);
        }}>
          <input className="input grow" style={{ maxWidth: 380 }} placeholder="Object name or identifier" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Find an object" />
          <button className="btn primary">Find</button>
        </form>
        {res && (res.length === 0 ? <p className="small muted">No objects match.</p> : (
          <table className="data">
            <tbody>
              {res.map((n) => (
                <tr key={n.id} className="clickable" onClick={() => nav(`/w/${ws}/lineage/${n.id}`)}>
                  <td><Link to={`/w/${ws}/lineage/${n.id}`}>{n.title}</Link></td>
                  <td><TypeChip name={n.type} /></td>
                  <td className="mono xs muted">{n.key}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ))}
      </div>
    </div>
  );
}

export function Lineage() {
  const { ws = "", oid } = useParams();
  const [prop, setProp] = useState("");
  const [showHistory, setShowHistory] = useState(false);
  const state = useApi<LineageData>(oid ? `/workspaces/${ws}/objects/${oid}/lineage${qs({ property: prop })}` : null, [oid, prop]);

  if (!oid) {
    return (
      <>
        <PageHead title="Lineage" sub="What feeds what in this workspace, and where each value of an object came from." />
        <div className="stack loose"><FlowView ws={ws} /><Picker /></div>
      </>
    );
  }
  return (
    <>
      <PageHead
        title={state.data ? `Lineage of ${state.data.object.title}` : "Lineage"}
        sub="Each row reads left to right: where a value was found, how it was transformed and which property of this object it set."
        actions={<><Link className="btn" to={`/w/${ws}/objects/${oid}`}>Open object</Link><Link className="btn" to={`/w/${ws}/lineage`}>Trace another</Link></>}
      />
      <Async state={state}>
        {(d) => {
          const props = Array.from(new Set(d.chains.map((c) => c.property))).sort();
          const chains = d.chains.filter((c) => showHistory || c.active);
          return (
            <div className="stack loose">
              <div className="row wrap">
                <TypeChip name={d.object.type} />
                <select className="input" value={prop} onChange={(e) => setProp(e.target.value)} aria-label="Property">
                  <option value="">All properties</option>
                  {Object.keys(d.object.properties ?? {}).map((p) => <option key={p} value={p}>{p}</option>)}
                </select>
                <label className="check"><input type="checkbox" checked={showHistory} onChange={(e) => setShowHistory(e.target.checked)} /> Include superseded values</label>
                <span className="small muted">{chains.length} evidence chain(s) across {props.length} properties</span>
              </div>
              {chains.length === 0 ? <div className="panel"><Empty title="No evidence chains for this selection" /></div> : (
                <div className="panel">
                  {chains.map((c, i) => (
                    <div key={i} style={{ padding: 12, borderBottom: "1px solid var(--line)", opacity: c.active ? 1 : 0.6 }} data-testid="lineage-chain">
                      <div className="chain">
                        <Step k="File" cls="file">
                          {sourceFileName(c) ? <span className="truncate" style={{ display: "block" }}>{sourceFileName(c)}</span> : <span className="muted">Manual or derived assertion</span>}
                          {c.file?.sha256 && <div className="mono xs faint truncate">{c.file.sha256.slice(0, 16)}</div>}
                        </Step>
                        <Arrow />
                        <Step k="Location">
                          {describeLocation(c.location) || "–"}
                          {c.dataset && <div className="xs"><Link to={`/w/${ws}/datasets/${c.dataset.id}`}>{c.dataset.name}</Link></div>}
                        </Step>
                        <Arrow />
                        <Step k={c.record ? `Raw record, row ${c.record.row_number}` : "Raw record"}>
                          {c.record ? (
                            <details className="more"><summary className="small">{c.mapping?.column ? <>{c.mapping.column}: <span className="mono">{show(c.record.raw?.[c.mapping.column])}</span></> : "Show row"}</summary><pre>{JSON.stringify(c.record.raw, null, 2)}</pre></details>
                          ) : <span className="muted">{sourceRecordLabel(c) ?? "No extracted Core row; source identity is shown above"}</span>}
                        </Step>
                        <Arrow />
                        <Step k="Mapping">
                          {c.mapping?.kind && <Badge>{c.mapping.kind}</Badge>} {c.mapping?.column && <span className="mono xs">{c.mapping.column}</span>} {c.mapping?.transform && <span className="mono xs">{c.mapping.transform}</span>}
                          {c.mapping?.rationale && <div className="xs muted clamp-3" style={{ marginTop: 2 }} title={c.mapping.rationale}>{c.mapping.rationale}</div>}
                        </Step>
                        <Arrow />
                        <Step k="Property">
                          <strong style={{ fontWeight: 500 }}>{c.property}</strong> = {show(c.value)}
                          <div className="xs faint">{c.active ? "active" : "superseded"}, {stamp(c.asserted_at)}</div>
                        </Step>
                        <Arrow />
                        <Step k="Object" cls="obj"><Link to={`/w/${ws}/objects/${oid}`}>{d.object.title}</Link></Step>
                      </div>
                    </div>
                  ))}
                </div>
              )}
              <div className="panel">
                <div className="panel-head"><h2>Dependent links</h2><span className="xs muted">Links that rely on this object</span></div>
                {d.dependents.length === 0 ? <Empty title="Nothing depends on this object" /> : (
                  <table className="data">
                    <tbody>
                      {d.dependents.map((l) => (
                        <tr key={l.id}>
                          <td className="small muted">{l.direction === "out" ? "this object" : <Link to={`/w/${ws}/lineage/${l.other.id}`}>{l.other.title}</Link>}</td>
                          <td>{l.link_type}</td>
                          <td>{l.direction === "out" ? <Link to={`/w/${ws}/lineage/${l.other.id}`}>{l.other.title}</Link> : "this object"}</td>
                          <td><TypeChip name={l.other.type} /></td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </div>
            </div>
          );
        }}
      </Async>
    </>
  );
}
