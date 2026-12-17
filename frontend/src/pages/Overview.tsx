import { Link, useParams } from "react-router-dom";
import { UploadCloud } from "lucide-react";
import { PageHead } from "../components/Shell";
import { Async, Empty, StatusPill, TypeChip, useApi } from "../components/ui";
import { bytes, clock, num, typeColor } from "../format";
import { useOnEvents, useSession } from "../state";
import type { JobEvent } from "../api";

interface OverviewData {
  datasets: number; files: number; objects: number; links: number; stubs: number; object_types: number; link_types: number;
  records: number; failed_jobs: number; active_jobs: number; pending_reviews: number; conflicted_objects: number;
  storage_bytes: number; quota_bytes: number;
  objects_by_type: { type_id: string; type: string; count: number }[];
  links_by_type: { link_type_id: string; name: string; count: number }[];
  recent_events: JobEvent[];
}

export function Overview() {
  const { ws = "" } = useParams();
  const { workspaces, health } = useSession();
  const state = useApi<OverviewData>(`/workspaces/${ws}/overview`, [ws]);
  useOnEvents(state.reload);
  const w = workspaces.find((x) => x.id === ws);

  return (
    <>
      <PageHead
        title={w?.name ?? "Overview"}
        sub={w?.description || "What this workspace knows, where it came from and what needs attention."}
        actions={<Link className="btn primary" to={`/w/${ws}/uploads`}><UploadCloud /> Upload files</Link>}
      />
      <Async state={state}>
        {(d) => {
          if (d.files === 0) {
            return (
              <div className="panel">
                <Empty title="Nothing uploaded yet" icon={<UploadCloud size={22} />}>
                  <p>Drop CSV, Excel, JSON, PDF or Word files into the workspace. DataGram profiles each file, proposes object types and links, and builds the graph with evidence for every value.</p>
                  <Link className="btn primary" to={`/w/${ws}/uploads`}>Go to uploads</Link>
                </Empty>
              </div>
            );
          }
          const maxType = Math.max(1, ...d.objects_by_type.map((t) => t.count));
          const maxLink = Math.max(1, ...d.links_by_type.map((t) => t.count));
          return (
            <div className="stack loose">
              <div className="metrics">
                <div className="metric"><Link className="v" to={`/w/${ws}/graph`}>{num(d.objects)}</Link><div className="l">Objects</div><div className="d">{num(d.stubs)} referenced but not yet seen</div></div>
                <div className="metric"><Link className="v" to={`/w/${ws}/graph`}>{num(d.links)}</Link><div className="l">Links</div><div className="d">{d.link_types} link types</div></div>
                <div className="metric"><Link className="v" to={`/w/${ws}/datasets`}>{num(d.datasets)}</Link><div className="l">Datasets</div><div className="d">{num(d.records)} records from {d.files} files</div></div>
                <div className="metric"><Link className="v" to={`/w/${ws}/ontology`}>{num(d.object_types)}</Link><div className="l">Object types</div></div>
                <div className={`metric ${d.pending_reviews ? "alert" : ""}`}><Link className="v" to={`/w/${ws}/reviews`}>{num(d.pending_reviews)}</Link><div className="l">Open reviews</div><div className="d">{d.conflicted_objects} objects with conflicts</div></div>
                <div className={`metric ${d.failed_jobs ? "bad" : ""}`}><Link className="v" to={`/w/${ws}/uploads`}>{d.active_jobs ? `${d.active_jobs} running` : num(d.failed_jobs)}</Link><div className="l">{d.active_jobs ? "Jobs in progress" : "Failed jobs"}</div></div>
              </div>

              <div className="grid-main-side">
                <div className="panel">
                  <div className="panel-head"><h2>Objects by type</h2><Link className="small" to={`/w/${ws}/ontology`}>Open ontology</Link></div>
                  <div className="panel-body">
                    {d.objects_by_type.length === 0 ? <p className="muted">No objects yet.</p> : (
                      [...d.objects_by_type].sort((a, b) => b.count - a.count).map((t) => (
                        <div className="hbar-row" key={t.type_id}>
                          <Link to={`/w/${ws}/graph?types=${t.type_id}`}><TypeChip name={t.type} /></Link>
                          <div className="bar"><i style={{ width: `${(t.count / maxType) * 100}%`, background: typeColor(t.type) }} /></div>
                          <span className="num">{num(t.count)}</span>
                        </div>
                      ))
                    )}
                    {d.links_by_type.length > 0 && (
                      <>
                        <h3 className="small muted" style={{ margin: "16px 0 6px", fontWeight: 500 }}>Links by type</h3>
                        {[...d.links_by_type].sort((a, b) => b.count - a.count).map((t) => (
                          <div className="hbar-row" key={t.link_type_id}>
                            <span className="small truncate">{t.name}</span>
                            <div className="bar"><i style={{ width: `${(t.count / maxLink) * 100}%`, background: "var(--prov)" }} /></div>
                            <span className="num">{num(t.count)}</span>
                          </div>
                        ))}
                      </>
                    )}
                  </div>
                </div>
                <div className="stack">
                  <div className="panel">
                    <div className="panel-head"><h2>Recent pipeline activity</h2><Link className="small" to={`/w/${ws}/activity`}>All</Link></div>
                    <ul className="events" style={{ margin: 12, maxHeight: 340, overflow: "auto" }}>
                      {d.recent_events.map((e) => (
                        <li key={e.id} className={e.state === "COMPLETED" ? "done" : e.state === "FAILED" ? "fail" : ""}>
                          <time>{clock(e.created_at)}</time>
                          {e.message}
                        </li>
                      ))}
                    </ul>
                  </div>
                  <div className="panel">
                    <div className="panel-head"><h2>Storage</h2></div>
                    <div className="panel-body stack tight">
                      <div className="row between small"><span>{bytes(d.storage_bytes)} used</span><span className="muted">of {bytes(d.quota_bytes)}</span></div>
                      <div className="bar"><i style={{ width: `${Math.min(100, (d.storage_bytes / Math.max(1, d.quota_bytes)) * 100)}%` }} /></div>
                      {health && (
                        <div className="small muted">
                          Backend <span className="mono">{health.storage.backend}</span>. AI assistance{" "}
                          {health.ai.configured ? <StatusPill state="active" /> : <span>is unconfigured; deterministic search still works.</span>}
                        </div>
                      )}
                    </div>
                  </div>
                </div>
              </div>
            </div>
          );
        }}
      </Async>
    </>
  );
}
