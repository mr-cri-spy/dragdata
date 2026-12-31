import { useParams } from "react-router-dom";
import { Package } from "lucide-react";
import { post } from "../api";
import { PageHead } from "../components/Shell";
import { Async, Badge, useAction, useApi } from "../components/ui";
import { AgentsPanel } from "../components/agents";
import { PackagesPanel } from "../components/packages";
import { WebPagesPanel } from "../components/webPages";
import { SourcesPanel } from "../components/sources";
import { SystemsPanel } from "../components/systems";
import { WebhooksPanel } from "../components/webhooks";
import { bytes, num } from "../format";
import { useSession } from "../state";

interface Pack { id: string; name: string; description: string; years?: number[] }

export function Integrations() {
  const { ws = "" } = useParams();
  const { health, workspaces } = useSession();
  const role = workspaces.find((w) => w.id === ws)?.role ?? "viewer";
  const canEdit = role !== "viewer";
  const h = useApi<typeof health>(`/system/health`, []);
  const packs = useApi<{ items: Pack[] }>(`/domain-packs`, []);
  const { run, busy } = useAction();

  return (
    <>
      <PageHead title="Integrations" sub="The services DataGram depends on, the file formats it reads and the domain packs you can import." />
      <Async state={h}>
        {(s) => s && (
          <div className="stack loose">
            <div className="panel">
              <div className="table-wrap"><table className="data">
                <thead><tr><th>Service</th><th>Status</th><th>Detail</th></tr></thead>
                <tbody>
                  <tr><td>Database</td><td>{s.database.ok ? <Badge tone="ok">Connected</Badge> : <Badge tone="bad">Unavailable</Badge>}</td><td className="small"><span className="mono">{s.database.dialect}</span>, schema version {s.database.schema_version ?? "–"}</td></tr>
                  <tr><td>Object storage</td><td>{s.storage.durable === false ? <Badge tone="warn">Development only</Badge> : <Badge tone="ok">Configured</Badge>}</td><td className="small"><span className="mono">{s.storage.backend}</span>{s.storage.bucket && <>, bucket <span className="mono">{s.storage.bucket}</span></>}{s.storage.endpoint_host && <> at <span className="mono">{s.storage.endpoint_host}</span></>}{s.storage.note && <div className="xs muted">{s.storage.note}</div>}</td></tr>
                  <tr><td>Processing worker</td><td>{s.worker.alive ? <Badge tone="ok">Running</Badge> : <Badge tone="bad">Stopped</Badge>}</td><td className="small">{s.worker.mode ?? ""}{s.worker.processed != null && <>, {num(s.worker.processed)} jobs processed</>}</td></tr>
                  <tr><td>AI assistance</td><td>{s.ai.configured ? <Badge tone="ok">Configured</Badge> : <Badge>Unconfigured</Badge>}</td><td className="small">{s.ai.configured ? <>Provider <span className="mono">{s.ai.provider}</span>, model <span className="mono">{s.ai.model}</span>. Data is sent only when a workspace owner opts in.</> : s.ai.note}</td></tr>
                  <tr><td>Extraction</td><td><Badge>v{s.extraction_version}</Badge></td><td className="small">Up to {bytes(s.limits.max_file_bytes)} per file, {num(s.limits.max_rows_per_file)} rows per file, {s.limits.max_files_per_request} files per request, {bytes(s.limits.workspace_quota_bytes)} per workspace</td></tr>
                </tbody>
              </table></div>
            </div>
            {role === "owner" && <SourcesPanel ws={ws} />}
            {role === "owner" && <AgentsPanel ws={ws} />}
            {role === "owner" && <PackagesPanel ws={ws} />}
            {role === "owner" && <WebPagesPanel ws={ws} />}
            {role === "owner" && <SystemsPanel ws={ws} />}
            {role === "owner" && <WebhooksPanel ws={ws} />}
            <div className="grid-2">
              <div className="panel">
                <div className="panel-head"><h2>File formats</h2></div>
                <table className="data">
                  <thead><tr><th>Format</th><th>Extensions</th><th>Status</th></tr></thead>
                  <tbody>
                    {Object.entries(s.formats).map(([k, f]) => (
                      <tr key={k}><td>{f.label}</td><td className="mono xs">{f.extensions.join(" ")}</td><td><Badge tone={f.status === "supported" ? "ok" : ""}>{f.status}</Badge></td></tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div className="panel">
                <div className="panel-head"><h2>Domain packs</h2></div>
                <Async state={packs}>
                  {(p) => (
                    <div>
                      {p.items.map((x) => (
                        <div key={x.id} className="file-row stack tight">
                          <div className="row between wrap"><strong className="row" style={{ fontWeight: 500 }}><Package size={15} /> {x.name}</strong>
                            {canEdit && <button className="btn sm" disabled={busy} onClick={() => run(() => post<Record<string, unknown>>(`/workspaces/${ws}/domain-packs/${x.id}/import`), `${x.name} imported into this workspace`)}>Import into workspace</button>}
                          </div>
                          <p className="small muted">{x.description}</p>
                        </div>
                      ))}
                    </div>
                  )}
                </Async>
              </div>
            </div>
          </div>
        )}
      </Async>
    </>
  );
}
