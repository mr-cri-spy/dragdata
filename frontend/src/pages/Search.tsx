import { useEffect, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { ListChecks, MessageSquareText, Plus, Search as SearchIcon } from "lucide-react";
import { post, put, type EdgeView, type NodeView } from "../api";
import { CheckedQuestions, KeepQuestion, type KeptList } from "../components/checked";
import { PageHead } from "../components/Shell";
import { Async, Badge, Empty, ErrorBox, SourceChip, TypeChip, useAction, useApi } from "../components/ui";
import { num, show } from "../format";
import { useSession } from "../state";

interface SearchData {
  terms: string[];
  did_you_mean: string | null;
  objects: (NodeView & { properties: Record<string, unknown> })[];
  datasets: { id: string; name: string; row_count: number }[];
  files: { id: string; filename: string; status: string }[];
  ontology: { id: string; name: string; properties: string[] }[];
  attached?: { id: string; object_id: string; title: string; property: string; filename: string; location: unknown; text: string }[];
  documents: { id: string; file_id: string; object_id: string | null; location: unknown; text: string; filename: string }[];
  records: { id: string; dataset_id: string; dataset: string; row_number: number; object_id: string | null; data: Record<string, unknown> }[];
}
interface AskData { question: string; engine: string; nodes: NodeView[]; edges: EdgeView[]; answer: string; plan: string[]; sources: { object_id: string; filename: string; location: unknown }[]; ai_summary?: string; ai_error?: string; transmitted_to?: string; worked_out?: WorkedOut }
/** A number that nobody saved a metric for. */
interface WorkedOut { definition: { title: string }; split_by: string | null; can_keep: boolean; groups: { group: string | null; value: unknown; objects: number }[]; groups_hidden: number }

const holds = (v: unknown, terms: string[]) => terms.some((t) => show(v).toLowerCase().includes(t));

function Highlight({ text, terms }: { text: string; terms: string[] }) {
  if (!terms.length) return <>{text}</>;
  const any = [...terms].sort((a, b) => b.length - a.length).map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|");
  return <>{text.split(new RegExp(`(${any})`, "gi")).map((part, i) => i % 2
    ? <mark key={i} style={{ background: "var(--accent-soft)", color: "inherit", padding: "0 1px" }}>{part}</mark> : part)}</>;
}

function Ask({ ws }: { ws: string }) {
  const { health, workspaces } = useSession();
  const w = workspaces.find((x) => x.id === ws);
  const aiAllowed = !!(health?.ai.configured && w?.settings?.external_ai);
  const [question, setQuestion] = useState("");
  const [useAi, setUseAi] = useState(false);
  const [res, setRes] = useState<AskData | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const owner = w?.role === "owner";
  const kept = useApi<KeptList>(owner ? `/workspaces/${ws}/checked-questions` : null);
  const [keep, setKeep] = useState<"answer" | "empty" | null>(null);
  const { run, busy: keeping } = useAction();
  const canEdit = owner || w?.role === "editor";
  const made = res?.worked_out;
  const ask = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!question.trim()) return;
    setBusy(true);
    setErr(null);
    try {
      setRes(await post<AskData>(`/workspaces/${ws}/ask`, { question, use_ai: useAi && aiAllowed }));
    } catch (e2) {
      setErr((e2 as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const examples = ["who owes the most", "total sales by customer", "how many invoices this month", "orders for Acme Corporation", "objects with conflicts"];
  return (<>
    <section className="panel" aria-label="Ask a question">
      <div className="panel-head">
        <h2 className="row"><MessageSquareText size={16} /> Ask the graph</h2>
        {health && (health.ai.configured
          ? <Badge tone={aiAllowed ? "warn" : ""}>{aiAllowed ? `External AI allowed: ${health.ai.provider}` : "External AI off for this workspace"}</Badge>
          : <Badge>AI unconfigured: answers are deterministic</Badge>)}
      </div>
      <div className="panel-body stack">
        <form className="row wrap" onSubmit={ask}>
          <input className="input grow" style={{ minWidth: 240 }} placeholder="Ask about your data, for example: orders for Acme Corporation" value={question} onChange={(e) => setQuestion(e.target.value)} aria-label="Question" />
          {aiAllowed && <label className="check"><input type="checkbox" checked={useAi} onChange={(e) => setUseAi(e.target.checked)} /> Summarise with {health?.ai.provider}</label>}
          <button className="btn primary" disabled={busy || !question.trim()}>{busy ? "Working" : "Ask"}</button>
        </form>
        {!res && (
          <div className="row wrap xs">
            <span className="faint">Try</span>
            {examples.map((x) => <button key={x} className="btn sm ghost" onClick={() => setQuestion(x)}>{x}</button>)}
          </div>
        )}
        {err && <ErrorBox error={err} />}
        {res && (
          <div className="stack" data-testid="ask-result">
            <div className="subtle-box">
              <div style={{ fontWeight: 500 }}>{res.answer}</div>
              {res.ai_summary && <p className="small" style={{ marginTop: 6 }}>{res.ai_summary} <Badge tone="warn">sent to {res.transmitted_to}</Badge></p>}
              {res.ai_error && <p className="small" style={{ color: "var(--warn)", marginTop: 6 }}>The external summary failed ({res.ai_error}); the answer above is deterministic.</p>}
              <div className="xs faint" style={{ marginTop: 6 }}>Engine: {res.engine}</div>
            </div>
            <div className="row wrap">
              {canEdit && made?.can_keep && <button className="btn sm" disabled={keeping} onClick={() => run(async () => { const saved = await put(`/workspaces/${ws}/measures`, made.definition); setRes((r) => r?.worked_out === made ? { ...r, worked_out: { ...made, can_keep: false } } : r); return saved; }, "Kept as a metric")}><Plus size={13} /> Keep as a metric</button>}
              {owner && <button className="btn sm" onClick={() => setKeep("answer")}><ListChecks size={13} /> Keep as a checked question</button>}
            </div>
            {made?.split_by && made.groups.length > 0 && <div className="table-wrap"><table className="data" aria-label="Worked out">
              <thead><tr><th>{made.split_by}</th><th style={{ textAlign: "right" }}>Value</th><th style={{ textAlign: "right" }}>Records</th></tr></thead>
              <tbody>{made.groups.map((g, i) => <tr key={i}><td>{g.group ?? "(without one)"}</td><td style={{ textAlign: "right" }}>{typeof g.value === "number" ? num(g.value) : show(g.value)}</td><td style={{ textAlign: "right" }}>{num(g.objects)}</td></tr>)}</tbody>
            </table>{made.groups_hidden > 0 && <p className="xs muted">{num(made.groups_hidden)} more are not shown.</p>}</div>}
            {res.plan.length > 0 && (
              <div>
                <div className="small muted" style={{ marginBottom: 4 }}>How it was answered</div>
                <ol className="small" style={{ margin: 0, paddingLeft: 20 }}>{res.plan.map((p, i) => <li key={i}>{p}</li>)}</ol>
              </div>
            )}
            {res.nodes.length > 0 && (
              <table className="data">
                <thead><tr><th>Result</th><th>Type</th><th>Sources</th></tr></thead>
                <tbody>
                  {res.nodes.slice(0, 50).map((n) => (
                    <tr key={n.id}>
                      <td><Link to={`/w/${ws}/objects/${n.id}`}>{n.title}</Link></td>
                      <td><TypeChip name={n.type} /></td>
                      <td><div className="row wrap">{res.sources.filter((s) => s.object_id === n.id).slice(0, 3).map((s, i) => <SourceChip key={i} filename={s.filename} location={s.location} />)}</div></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        )}
      </div>
    </section>
    {owner && <CheckedQuestions ws={ws} state={kept} onNew={() => setKeep("empty")} />}
    {keep && <KeepQuestion ws={ws} onClose={() => setKeep(null)} onDone={() => { setKeep(null); kept.reload(); }}
      start={keep === "answer" && res ? { question: res.question, says: res.answer.length <= 200 ? [res.answer] : [], finds: res.answer.length <= 200 ? [] : res.nodes.slice(0, 5).map((n) => n.title) } : undefined} />}
  </>);
}

export function SearchPage() {
  const { ws = "" } = useParams();
  const [params, setParams] = useSearchParams();
  const q = params.get("q") ?? "";
  const [input, setInput] = useState(q);
  useEffect(() => setInput(q), [q]);
  const state = useApi<SearchData>(q ? `/workspaces/${ws}/search?q=${encodeURIComponent(q)}` : null, [q]);

  return (
    <>
      <PageHead title="Search and ask" sub="Search finds your words, in any order, in objects, records, documents, files and the ontology. Ask answers questions from the graph and shows its sources." />
      <div className="stack loose">
        <Ask ws={ws} />
        <section className="panel" aria-label="Search">
          <div className="panel-head">
            <form className="row grow" onSubmit={(e) => { e.preventDefault(); if (input.trim()) setParams({ q: input.trim() }); }}>
              <SearchIcon size={16} className="faint" />
              <input className="input grow" style={{ maxWidth: 420 }} placeholder="Search everything" value={input} onChange={(e) => setInput(e.target.value)} aria-label="Search everything" />
              <button className="btn">Search</button>
            </form>
          </div>
          {!q ? <Empty title="Type a name, an identifier or a phrase" /> : (
            <Async state={state}>
              {(d) => {
                const total = d.objects.length + d.records.length + d.documents.length + (d.attached?.length ?? 0) + d.datasets.length + d.files.length + d.ontology.length;
                if (!total) return (
                  <Empty title={`Nothing matches “${q}”`}>
                    {d.did_you_mean && <>Did you mean <Link to={`/w/${ws}/search?q=${encodeURIComponent(d.did_you_mean)}`}>{d.did_you_mean}</Link>?</>}
                  </Empty>
                );
                return (
                  <div className="panel-body stack loose">
                    {d.objects.length > 0 && (
                      <div className="stack tight">
                        <h3>Objects <span className="faint small">{num(d.objects.length)}</span></h3>
                        <div className="table-wrap"><table className="data">
                          <tbody>
                            {d.objects.map((o) => (
                              <tr key={o.id}>
                                <td style={{ width: "40%" }}><Link to={`/w/${ws}/objects/${o.id}`}>{o.title}</Link>{o.key && <div className="mono xs faint">{o.key}</div>}</td>
                                <td><TypeChip name={o.type} /></td>
                                <td className="small muted truncate" style={{ maxWidth: 380 }}>
                                  {Object.entries(o.properties ?? {}).filter(([, v]) => holds(v, d.terms)).slice(0, 2).map(([k, v]) => <span key={k}>{k}: <Highlight text={show(v)} terms={d.terms} />; </span>)}
                                </td>
                                <td className="nowrap"><Link className="xs" to={`/w/${ws}/graph?focus=${o.id}`}>Graph</Link></td>
                              </tr>
                            ))}
                          </tbody>
                        </table></div>
                      </div>
                    )}
                    {d.documents.length > 0 && (
                      <div className="stack tight">
                        <h3>Document passages <span className="faint small">{d.documents.length}</span></h3>
                        {d.documents.map((b) => (
                          <div key={b.id} className="subtle-box small">
                            <div className="row between wrap" style={{ marginBottom: 4 }}><SourceChip filename={b.filename} location={b.location} />{b.object_id && <Link className="xs" to={`/w/${ws}/objects/${b.object_id}`}>Open document object</Link>}</div>
                            <span>… <Highlight text={b.text} terms={d.terms} /> …</span>
                          </div>
                        ))}
                      </div>
                    )}
                    {!!d.attached?.length && (
                      <div className="stack tight" data-testid="in-attached">
                        <h3>In attached files <span className="faint small">{d.attached.length}</span></h3>
                        {d.attached.map((b) => (
                          <div key={b.id} className="subtle-box small">
                            <div className="row between wrap" style={{ marginBottom: 4 }}><SourceChip filename={b.filename} location={b.location} /><Link className="xs" to={`/w/${ws}/objects/${b.object_id}`}>{b.title}, {b.property}</Link></div>
                            <span>… <Highlight text={b.text} terms={d.terms} /> …</span>
                          </div>
                        ))}
                      </div>
                    )}
                    {d.records.length > 0 && (
                      <div className="stack tight">
                        <h3>Records <span className="faint small">{d.records.length}</span></h3>
                        <div className="table-wrap"><table className="data">
                          <tbody>
                            {d.records.map((r) => (
                              <tr key={r.id}>
                                <td className="nowrap"><Link to={`/w/${ws}/datasets/${r.dataset_id}`}>{r.dataset}</Link> <span className="xs faint">row {r.row_number}</span></td>
                                <td className="small truncate" style={{ maxWidth: 520 }}>{Object.entries(r.data).filter(([, v]) => holds(v, d.terms)).slice(0, 3).map(([k, v]) => <span key={k}>{k}: <Highlight text={show(v)} terms={d.terms} />; </span>)}</td>
                                <td>{r.object_id && <Link className="xs" to={`/w/${ws}/objects/${r.object_id}`}>Object</Link>}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table></div>
                      </div>
                    )}
                    <div className="grid-2">
                      {d.datasets.length + d.files.length > 0 && (
                        <div className="stack tight">
                          <h3>Datasets and files</h3>
                          {d.datasets.map((x) => <Link key={x.id} to={`/w/${ws}/datasets/${x.id}`}>{x.name} <span className="xs faint">{x.row_count} rows</span></Link>)}
                          {d.files.map((f) => <Link key={f.id} to={`/w/${ws}/datasets?file=${f.id}`}>{f.filename} <span className="xs faint">{f.status.toLowerCase()}</span></Link>)}
                        </div>
                      )}
                      {d.ontology.length > 0 && (
                        <div className="stack tight">
                          <h3>Ontology</h3>
                          {d.ontology.map((t) => <div key={t.id}><Link to={`/w/${ws}/ontology`}><TypeChip name={t.name} /></Link> <span className="xs muted">{t.properties.filter((p) => holds(p, d.terms)).join(", ")}</span></div>)}
                        </div>
                      )}
                    </div>
                  </div>
                );
              }}
            </Async>
          )}
        </section>
      </div>
    </>
  );
}
