import { useState } from "react";
import { useParams } from "react-router-dom";
import { PageHead } from "../components/Shell";
import { Async, Empty, Tabs, useApi } from "../components/ui";
import { clock, stamp } from "../format";
import { useEvents } from "../state";

interface AuditRow { id: number; action: string; target: string | null; detail: Record<string, unknown>; created_at: string; email: string | null }

export function AuditTable({ ws }: { ws: string }) {
  const state = useApi<{ items: AuditRow[] }>(`/workspaces/${ws}/audit`, [ws]);
  const [f, setF] = useState("");
  return (
    <div className="panel">
      <div className="panel-head"><input className="input" placeholder="Filter by action or person" value={f} onChange={(e) => setF(e.target.value)} aria-label="Filter audit log" /></div>
      <Async state={state}>
        {(d) => {
          const items = d.items.filter((a) => !f || `${a.action} ${a.email}`.toLowerCase().includes(f.toLowerCase()));
          if (!items.length) return <Empty title="No audit events" />;
          return (
            <div className="table-wrap" style={{ maxHeight: 620 }}><table className="data">
              <thead><tr><th>When</th><th>Who</th><th>Action</th><th>Target</th><th>Detail</th></tr></thead>
              <tbody>
                {items.map((a) => (
                  <tr key={a.id}>
                    <td className="nowrap xs muted">{stamp(a.created_at)}</td>
                    <td className="small">{a.email ?? "system"}</td>
                    <td className="mono xs">{a.action}</td>
                    <td className="mono xs truncate" style={{ maxWidth: 160 }}>{a.target ?? "–"}</td>
                    <td className="xs muted truncate" style={{ maxWidth: 360 }} title={JSON.stringify(a.detail)}>{a.detail && Object.keys(a.detail).length ? JSON.stringify(a.detail) : "–"}</td>
                  </tr>
                ))}
              </tbody>
            </table></div>
          );
        }}
      </Async>
    </div>
  );
}

export function Activity() {
  const { ws = "" } = useParams();
  const { events, mode } = useEvents();
  const [tab, setTab] = useState<"events" | "audit">("events");
  const recent = [...events].reverse().slice(0, 400);
  return (
    <>
      <PageHead title="Jobs and activity" sub={`Pipeline events as they happen (${mode === "live" ? "streaming" : mode}) and the audit trail of every change people made.`} />
      <Tabs label="Activity views" value={tab} onChange={setTab} tabs={[{ id: "events", label: "Pipeline events" }, { id: "audit", label: "Audit log" }]} />
      {tab === "events" ? (
        <div className="panel">
          {recent.length === 0 ? <Empty title="No pipeline events yet" /> : (
            <div className="table-wrap" style={{ maxHeight: 640 }}><table className="data">
              <thead><tr><th>Time</th><th>State</th><th>Message</th></tr></thead>
              <tbody>
                {recent.map((e) => (
                  <tr key={e.id}><td className="nowrap xs muted">{clock(e.created_at)}</td><td className="mono xs">{e.state}</td><td className="small">{e.message}</td></tr>
                ))}
              </tbody>
            </table></div>
          )}
        </div>
      ) : <AuditTable ws={ws} />}
    </>
  );
}
