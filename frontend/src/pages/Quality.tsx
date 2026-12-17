import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { PageHead } from "../components/Shell";
import { Async, Badge, Empty, useApi } from "../components/ui";
import { useOnEvents } from "../state";
import { severityTone, type Finding } from "./Datasets";

interface DS { id: string; name: string; row_count: number; quality: Finding[]; filename: string | null }

export function Quality() {
  const { ws = "" } = useParams();
  const datasets = useApi<{ items: DS[] }>(`/workspaces/${ws}/datasets`, [ws]);
  const overview = useApi<{ conflicted_objects: number; pending_reviews: number; failed_jobs: number }>(`/workspaces/${ws}/overview`, [ws]);
  useOnEvents(() => { datasets.reload(); overview.reload(); }, 1500);
  const [sev, setSev] = useState("");

  return (
    <>
      <PageHead title="Data quality" sub="Findings from profiling every dataset, plus conflicts between sources that need a decision." />
      <div className="stack loose">
        <Async state={overview}>
          {(o) => (
            <div className="metrics">
              <div className={`metric ${o.conflicted_objects ? "alert" : ""}`}><Link className="v" to={`/w/${ws}/reviews`}>{o.conflicted_objects}</Link><div className="l">Objects with conflicting values</div></div>
              <div className={`metric ${o.pending_reviews ? "alert" : ""}`}><Link className="v" to={`/w/${ws}/reviews`}>{o.pending_reviews}</Link><div className="l">Open review tasks</div></div>
              <div className={`metric ${o.failed_jobs ? "bad" : ""}`}><Link className="v" to={`/w/${ws}/uploads`}>{o.failed_jobs}</Link><div className="l">Failed files</div></div>
              <div className="metric"><div className="v">{datasets.data ? datasets.data.items.reduce((n, d) => n + (d.quality?.length ?? 0), 0) : "–"}</div><div className="l">Profiling findings</div></div>
            </div>
          )}
        </Async>
        <div className="panel">
          <div className="panel-head">
            <h2>Findings by dataset</h2>
            <select className="input" value={sev} onChange={(e) => setSev(e.target.value)} aria-label="Severity">
              <option value="">All severities</option>
              <option value="error">Errors</option>
              <option value="warning">Warnings</option>
              <option value="info">Information</option>
            </select>
          </div>
          <Async state={datasets}>
            {(d) => {
              const rows = d.items.flatMap((x) => (x.quality ?? []).map((f) => ({ ...f, ds: x }))).filter((f) => !sev || f.severity === sev);
              if (!rows.length) return <Empty title={d.items.length ? "No findings at this level" : "No datasets yet"} />;
              return (
                <div className="table-wrap">
                  <table className="data">
                    <thead><tr><th>Severity</th><th>Dataset</th><th>Column</th><th>Check</th><th>Finding</th></tr></thead>
                    <tbody>
                      {rows.map((f, i) => (
                        <tr key={i}>
                          <td><Badge tone={severityTone(f.severity)}>{f.severity}</Badge></td>
                          <td><Link to={`/w/${ws}/datasets/${f.ds.id}`}>{f.ds.name}</Link></td>
                          <td className="mono xs">{f.column ?? "–"}</td>
                          <td className="mono xs muted">{f.code}</td>
                          <td>{f.message}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              );
            }}
          </Async>
        </div>
      </div>
    </>
  );
}
