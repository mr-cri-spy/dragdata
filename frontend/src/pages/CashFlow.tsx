import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { AlertTriangle, ArrowUpRight, CheckCircle2, Clock3, Download, FileText, FileUp, RefreshCw, Wallet } from "lucide-react";
import { post } from "../api";
import { PageHead } from "../components/Shell";
import { CaseHistory, ChecksButton, FollowUpButton } from "../components/cashflow";
import { Async, Badge, useAction, useApi } from "../components/ui";
import { useSession } from "../state";
import { CashFlowImportWizard } from "./CashFlowImportWizard";

type CaseStatus = "open" | "in_review" | "resolved" | "dismissed" | "cleared";
type CaseKind = "delivered_not_invoiced" | "overdue_invoice" | "short_payment" | "duplicate_invoice" | "po_mismatch" | "unmatched_payment" | "receipt_not_in_bank";

interface CashFlowSummary {
  open_cases: number;
  high_priority: number;
  in_review: number;
  resolved_cases: number;
  cleared_cases: number;
  open_exposure: number;
  resolved_exposure: number;
  records: number;
  source_documents: number;
  synthetic_demo: boolean;
  by_type: Record<string, number>;
}
interface Evidence {
  source_file: string;
  source_location?: Record<string, unknown> | null;
  record_type: string;
  record_id: string;
  fields: Record<string, unknown>;
}
interface CashFlowCase {
  id: string;
  kind: CaseKind;
  title: string;
  customer: string;
  reference: string;
  order_ref: string;
  exposure: number;
  age_days: number;
  priority_score: number;
  priority: "high" | "medium" | "low";
  score_factors: Record<string, number>;
  evidence: Evidence[];
  explanation: string;
  recommendation: string;
  status: CaseStatus;
  created_at: string;
}
const KIND_LABEL: Record<CaseKind, string> = {
  delivered_not_invoiced: "Delivered · not invoiced",
  overdue_invoice: "Overdue invoice",
  short_payment: "Short payment",
  duplicate_invoice: "Possible duplicate",
  po_mismatch: "PO mismatch",
  unmatched_payment: "Unmatched receipt",
  receipt_not_in_bank: "Receipt not in the bank statement",
};
const money = (value: number) => new Intl.NumberFormat("en-IN", {
  style: "currency", currency: "INR", maximumFractionDigits: 0,
}).format(value || 0);
const pretty = (value: string) => value.replace(/_/g, " ").replace(/^\w/, (c) => c.toUpperCase());

export function CashFlow() {
  const { ws = "" } = useParams();
  const { workspaces } = useSession();
  const role = workspaces.find((w) => w.id === ws)?.role ?? "viewer";
  const canEdit = role !== "viewer";
  const [followUps, setFollowUps] = useState(0);
  const [status, setStatus] = useState("active");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [note, setNote] = useState("");
  const fileInput = useRef<HTMLInputElement>(null);
  const summary = useApi<CashFlowSummary>(`/workspaces/${ws}/cashflow/summary`, [ws]);
  const exceptionPath = `/workspaces/${ws}/cashflow/exceptions?status=${status}`;
  const cases = useApi<{ items: CashFlowCase[] }>(exceptionPath, [ws, status]);
  const { run, busy } = useAction();
  const items = cases.data?.items ?? [];
  const selected = useMemo(() => items.find((item) => item.id === selectedId) ?? items[0] ?? null,
    [items, selectedId]);

  useEffect(() => {
    if (selected && selected.id !== selectedId) setSelectedId(selected.id);
  }, [selected, selectedId]);

  const loadDemo = async () => {
    const result = await run(() => post(`/workspaces/${ws}/cashflow/demo/load`), "Synthetic scenario analysed");
    if (result) {
      summary.reload();
      cases.reload();
    }
  };

  const importRecords = async (file: File) => {
    const result = await run(async () => {
      let parsed: unknown;
      try {
        parsed = JSON.parse(await file.text());
      } catch {
        throw new Error("Choose a valid JSON file.");
      }
      if (!parsed || typeof parsed !== "object" || !("records" in parsed)
        || !Array.isArray((parsed as { records?: unknown }).records)) {
        throw new Error('The JSON file must contain a top-level "records" array.');
      }
      return post("/workspaces/" + ws + "/cashflow/records/import", parsed);
    }, "Records imported and analysed");
    if (result) {
      summary.reload();
      cases.reload();
    }
  };

  const transition = async (action: "start_review" | "resolve" | "dismiss" | "reopen") => {
    if (!selected) return;
    const message = action === "start_review" ? "Case moved to review"
      : action === "resolve" ? "Case marked resolved"
      : action === "dismiss" ? "Case dismissed" : "Case reopened";
    const result = await run(() => post(
      `/workspaces/${ws}/cashflow/exceptions/${selected.id}/transition`,
      { action, note },
    ), message);
    if (result) {
      setNote("");
      summary.reload();
      cases.reload();
    }
  };

  return (
    <>
      <PageHead
        title="CashFlow Intelligence"
        sub="Order-to-cash exception detection for B2B manufacturers, industrial suppliers and distributors."
        actions={
          <>
            <a className="btn" href={"/api/dg/workspaces/" + ws + "/cashflow/records/example"}>
              <Download size={14} /> Example JSON
            </a>
            <button className="btn" disabled={!canEdit || busy} onClick={() => fileInput.current?.click()}>
              <FileUp size={14} /> Import JSON records
            </button>
            <ChecksButton ws={ws} isOwner={role === "owner"} onSaved={() => { summary.reload(); cases.reload(); }} />
            <button className="btn" onClick={() => { summary.reload(); cases.reload(); }}>
              <RefreshCw size={14} /> Refresh
            </button>
          </>
        }
      />
      <input
        ref={fileInput}
        type="file"
        accept=".json,application/json"
        aria-label="Import normalised CashFlow JSON records"
        style={{ display: "none" }}
        onChange={(event) => {
          const file = event.target.files?.[0];
          if (file) void importRecords(file);
          event.target.value = "";
        }}
      />
      <div className="cashflow-intro">
        <div className="cashflow-intro-mark"><Wallet size={21} /></div>
        <div>
          <strong>Find the money trapped between order, delivery, invoice and payment.</strong>
          <p>DataGram connects operational evidence into a reviewable exception queue. Each case shows the source records, exposure and the reason it was prioritised.</p>
        </div>
        <div className="cashflow-intro-tag"><span className="dot" /> Evidence-first workflow</div>
      </div>
      <CashFlowImportWizard
        ws={ws}
        canEdit={canEdit}
        onImported={() => { summary.reload(); cases.reload(); }}
      />
      {role === "owner" && <p className="small muted" style={{ margin: "8px 0 12px" }}>To keep this page up to date by itself, add a database table or sheet under <Link to={`/w/${ws}/integrations`}>Integrations</Link> and press CashFlow next to it.</p>}
      <div className="row wrap" style={{ marginBottom: 12 }}>
        <Link className="btn" to={`/w/${ws}/graph`}>Explore ontology graph</Link>
        <Link className="btn" to={`/w/${ws}/ontology`}>Inspect ontology model</Link>
        <Link className="btn" to={`/w/${ws}/lineage`}>Trace source lineage</Link>
      </div>
      <Async state={summary}>
        {(s) => (
          <div className="stack loose">
            {s.synthetic_demo && (
              <div className="cashflow-demo-note">
                <Badge tone="info">Synthetic demo</Badge>
                <span>Sample records only. Exposure is not money recovered, and no ERP, bank or customer system has been changed.</span>
              </div>
            )}
            <div className="metrics cashflow-metrics">
              <div className="metric">
                <div className="v">{money(s.open_exposure)}</div>
                <div className="l">Open exposure</div>
                <div className="d">Open and in-review cases</div>
              </div>
              <div className="metric">
                <div className="v">{s.open_cases}</div>
                <div className="l">Active exceptions</div>
                <div className="d">{s.in_review} currently in review</div>
              </div>
              <div className="metric alert">
                <div className="v">{s.high_priority}</div>
                <div className="l">High priority</div>
                <div className="d">Prioritised by value, age, risk and evidence</div>
              </div>
              <div className="metric">
                <div className="v">{s.resolved_cases}</div>
                <div className="l">Resolved cases</div>
                <div className="d">{money(s.resolved_exposure)} resolved exposure, not verified collections. {s.cleared_cases} more cleared by newer records or changed checks</div>
              </div>
              <div className="metric">
                <div className="v">{s.source_documents}</div>
                <div className="l">Source documents</div>
                <div className="d">{s.records} normalised records</div>
              </div>
            </div>

            {s.records === 0 ? (
              <div className="panel">
                <div className="cashflow-empty">
                  <div className="cashflow-empty-icon"><Wallet size={24} /></div>
                  <h2>Start with a working scenario</h2>
                  <p>Load a clearly labelled synthetic manufacturer/distributor scenario to explore the exception workflow. It includes sales orders, delivery proof, invoices and a bank statement.</p>
                  <button className="btn primary" disabled={!canEdit || busy} onClick={loadDemo}>Load sample order-to-cash data</button>
                  {!canEdit && <span className="small muted">An editor or workspace owner must load the sample data.</span>}
                </div>
              </div>
            ) : (
              <div className="cashflow-workspace">
                <section className="panel cashflow-queue">
                  <div className="panel-head cashflow-queue-head">
                    <div>
                      <h2>Exception queue</h2>
                      <span className="small muted">{items.length} {items.length === 1 ? "case" : "cases"} · ranked by explainable priority</span>
                    </div>
                    <select className="input" aria-label="Filter cases" value={status} onChange={(e) => setStatus(e.target.value)}>
                      <option value="active">Open + in review</option>
                      <option value="open">Open</option>
                      <option value="in_review">In review</option>
                      <option value="resolved">Resolved</option>
                      <option value="dismissed">Dismissed</option>
                      <option value="cleared">Cleared</option>
                    </select>
                  </div>
                  <Async state={cases}>
                    {(data) => data.items.length === 0 ? (
                      <div className="empty"><h3>No cases in this view</h3><p>Try another status filter or load a fresh scenario in a new workspace.</p></div>
                    ) : (
                      <div className="cashflow-case-list">
                        {data.items.map((item) => (
                          <button
                            type="button"
                            className={`cashflow-case-row ${selected?.id === item.id ? "selected" : ""}`}
                            key={item.id}
                            onClick={() => setSelectedId(item.id)}
                          >
                            <span className="cashflow-case-main">
                              <span className="cashflow-case-title">{item.title}</span>
                              <span className="cashflow-case-meta">{item.customer} <span>·</span> {item.age_days} days aged</span>
                              <span className="cashflow-case-kind">{KIND_LABEL[item.kind] ?? pretty(item.kind)}</span>
                            </span>
                            <span className="cashflow-case-value">
                              <strong>{money(item.exposure)}</strong>
                              <Badge tone={item.priority === "high" ? "bad" : item.priority === "medium" ? "warn" : ""}>{item.priority} · {item.priority_score}</Badge>
                            </span>
                          </button>
                        ))}
                      </div>
                    )}
                  </Async>
                </section>
                <section className="panel cashflow-detail">
                  {selected ? (
                    <>
                      <div className="panel-head">
                        <div>
                          <span className="small muted">CASE {selected.id.slice(-8).toUpperCase()}</span>
                          <h2>{selected.title}</h2>
                        </div>
                        <Badge tone={selected.status === "resolved" ? "ok" : selected.status === "dismissed" || selected.status === "cleared" ? "" : "warn"}>{pretty(selected.status)}</Badge>
                      </div>
                      <div className="panel-body stack">
                        <div className="cashflow-exposure">
                          <div><span className="small muted">Exposure under review</span><strong>{money(selected.exposure)}</strong></div>
                          <div><span className="small muted">Priority score</span><strong>{selected.priority_score}<small>/100</small></strong></div>
                        </div>
                        <div className="cashflow-score">
                          {[
                            ["Value", selected.score_factors?.value ?? 0, 30],
                            ["Age", selected.score_factors?.age ?? 0, 25],
                            ["Exception risk", selected.score_factors?.exception_risk ?? 0, 25],
                            ["Evidence", selected.score_factors?.evidence ?? 0, 20],
                          ].map(([label, value, max]) => (
                            <div className="cashflow-score-line" key={String(label)}>
                              <span>{label}</span><div className="bar"><i style={{ width: `${Math.min(100, Number(value) / Number(max) * 100)}%` }} /></div>
                              <span className="mono">{value}/{max}</span>
                            </div>
                          ))}
                          <p className="xs muted">A deterministic ranking aid. It is not a probability of collection or a credit-risk model.</p>
                        </div>
                        <div className="cashflow-explain">
                          <h3>Why this was flagged</h3>
                          <p>{selected.explanation}</p>
                        </div>
                        <div className="cashflow-explain">
                          <h3>Recommended next step</h3>
                          <p>{selected.recommendation}</p>
                        </div>
                        <div>
                          <h3 className="cashflow-section-title">Source evidence</h3>
                          <div className="cashflow-evidence-list">
                            {selected.evidence.map((ev, i) => (
                              <div className="cashflow-evidence" key={`${ev.record_id}-${i}`}>
                                <div className="row between">
                                  <strong><FileText size={14} /> {ev.source_file}</strong>
                                  <span className="mono xs">{ev.record_id}</span>
                                </div>
                                {ev.source_location && (
                                  <div className="xs muted">
                                    {ev.source_location.sheet ? String(ev.source_location.sheet) + " · " : ""}
                                    {(ev.source_location.row ?? ev.source_location.line) != null ? (ev.source_location.sheet ? "Row " : "Line ") + String(ev.source_location.row ?? ev.source_location.line) : ""}
                                  </div>
                                )}
                                <div className="cashflow-evidence-fields">
                                  {Object.entries(ev.fields).map(([key, value]) => (
                                    <span key={key}><b>{pretty(key)}</b> {String(value ?? "—")}</span>
                                  ))}
                                </div>
                              </div>
                            ))}
                          </div>
                        </div>
                        <CaseHistory ws={ws} id={selected.id} refresh={`${selected.status}-${followUps}`} />
                        {canEdit && selected.status !== "cleared" && (
                          <div className="cashflow-actions">
                            <label className="field">
                              <span>Review note (optional)</span>
                              <input className="input" value={note} onChange={(e) => setNote(e.target.value)} placeholder="Add a reason or hand-off note" maxLength={2000} />
                            </label>
                            <div className="row wrap">
                              {selected.status === "open" && <button className="btn" disabled={busy} onClick={() => transition("start_review")}><Clock3 size={14} /> Start review</button>}
                              {(selected.status === "open" || selected.status === "in_review") && <button className="btn primary" disabled={busy} onClick={() => transition("resolve")}><CheckCircle2 size={14} /> Mark resolved</button>}
                              {(selected.status === "open" || selected.status === "in_review") && <button className="btn" disabled={busy} onClick={() => transition("dismiss")}><AlertTriangle size={14} /> Dismiss</button>}
                              {(selected.status === "open" || selected.status === "in_review") && <FollowUpButton ws={ws} id={selected.id} onSent={() => setFollowUps((n) => n + 1)} />}
                              {(selected.status === "resolved" || selected.status === "dismissed") && <button className="btn" disabled={busy} onClick={() => transition("reopen")}><ArrowUpRight size={14} /> Reopen</button>}
                            </div>
                            <p className="xs muted">Resolution records a human workflow decision only. Verify actual cash received in the accounting ledger before reporting collections.</p>
                          </div>
                        )}
                      </div>
                    </>
                  ) : <div className="empty"><h3>Select a case</h3><p>Choose an exception from the queue to inspect its evidence and recommended action.</p></div>}
                </section>
              </div>
            )}
          </div>
        )}
      </Async>
    </>
  );
}
