import { useEffect, useMemo, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { ArrowDown, ArrowUp, CircleCheck, Columns3, Combine, Download, ExternalLink, Network } from "lucide-react";
import { API, patch, qs } from "../api";
import { ChecksBadge, ChecksEditor, type ChecksOf } from "../components/checks";
import { CombinedPanel, OriginsModal } from "../components/combine";
import { DraftButton } from "../components/drafts";
import { PageHead } from "../components/Shell";
import { Async, Badge, Empty, StatusPill, Tabs, TypeChip, useAction, useApi, useToast } from "../components/ui";
import { leftOver } from "../components/rename";
import { num, pct, show, stamp, when } from "../format";
import { useOnEvents, useSession } from "../state";

export interface Finding { severity: string; column: string | null; code: string; message: string }
interface DatasetRow {
  id: string; name: string; kind: string; row_count: number; columns: { name: string; type: string; hidden?: boolean }[]; quality: Finding[]; closed: boolean;
  schema_version: number; updated_at: string; file_id: string | null; object_type_id: string | null; filename: string | null; object_type: string | null;
}
interface Profile {
  name: string; type: string; count: number; nulls: number; null_rate: number; distinct: number; uniqueness: number;
  top_values?: [unknown, number][] | { value: unknown; count: number }[]; samples?: unknown[]; min?: unknown; max?: unknown; mean?: number | null; semantic?: string | null; currency?: string | null;
}
export interface Mapping {
  id: string; source_column: string; kind: string; property_name: string | null; transform: string | null; rationale: string | null;
  evidence: unknown; status: string; object_type?: string | null; dataset?: string; dataset_id?: string;
}
interface DatasetDetailData {
  dataset: DatasetRow & { profile: Record<string, Profile>; source_part?: string; combined: boolean; checks?: ChecksOf | null };
  mappings: Mapping[];
  schema_versions: { version: number; columns: { name: string; type: string; hidden?: boolean }[]; created_at: string; file_id?: string }[];
  file: { id: string; filename: string; sha256: string; created_at: string } | null;
}
interface RowsData { total: number; page: number; size: number; columns: { name: string; type: string; hidden?: boolean }[]; items: { id: string; row_number: number; location: unknown; data: Record<string, unknown>; normalized: Record<string, unknown>; object_id: string | null }[] }

export function severityTone(s: string) {
  return s === "error" || s === "high" ? "bad" : s === "warning" || s === "medium" ? "warn" : "";
}

export function Datasets() {
  const { ws = "" } = useParams();
  const [params, setParams] = useSearchParams();
  const fileFilter = params.get("file");
  const state = useApi<{ items: DatasetRow[] }>(`/workspaces/${ws}/datasets`, [ws]);
  useOnEvents(state.reload, 1500);
  const [q, setQ] = useState("");
  const { workspaces } = useSession();
  const owner = workspaces.find((w) => w.id === ws)?.role === "owner";

  return (
    <>
      <PageHead title="Datasets" sub="Every table, sheet and document extracted from your uploads, with its profile, mappings and quality findings."
        actions={owner && !fileFilter && <DraftButton ws={ws} />} />
      {owner && !fileFilter && <CombinedPanel ws={ws} />}
      <div className="panel">
        <div className="panel-head">
          <input className="input" style={{ maxWidth: 320 }} placeholder="Filter datasets" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Filter datasets by name" />
          {fileFilter && <button className="btn sm" onClick={() => setParams({})}>Showing one file. Show all</button>}
        </div>
        <Async state={state}>
          {(d) => {
            const items = d.items.filter((x) => (!fileFilter || x.file_id === fileFilter) && (!q || `${x.name} ${x.filename} ${x.object_type}`.toLowerCase().includes(q.toLowerCase())));
            if (!d.items.length) return <Empty title="No datasets yet"><p>Datasets appear once an uploaded file has been extracted.</p><Link className="btn" to={`/w/${ws}/uploads`}>Upload files</Link></Empty>;
            if (!items.length) return <Empty title="No dataset matches that filter" />;
            return (
              <div className="table-wrap">
                <table className="data">
                  <thead><tr><th>Dataset</th><th>Kind</th><th>Maps to</th><th className="num">Rows</th><th className="num">Columns</th><th>Quality</th><th>Source file</th><th>Updated</th></tr></thead>
                  <tbody>
                    {items.map((x) => {
                      const issues = x.quality?.length ?? 0;
                      return (
                        <tr key={x.id}>
                          <td><Link to={`/w/${ws}/datasets/${x.id}`} style={{ fontWeight: 500 }}>{x.name}</Link></td>
                          <td className="muted">{x.kind}</td>
                          <td>{x.object_type ? <TypeChip name={x.object_type} /> : <span className="faint">–</span>}</td>
                          <td className="num">{num(x.row_count)}</td>
                          <td className="num">{x.columns?.length ?? 0}</td>
                          <td>{x.closed ? <Badge tone="warn">Under a label</Badge> : issues ? <Badge tone="warn">{issues} finding{issues > 1 ? "s" : ""}</Badge> : <Badge tone="ok">Clean</Badge>}</td>
                          <td className="truncate small" style={{ maxWidth: 220 }}>{x.filename ?? "–"}</td>
                          <td className="nowrap muted">{when(x.updated_at)}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            );
          }}
        </Async>
      </div>
    </>
  );
}

function topValues(p: Profile): { value: unknown; count: number }[] {
  const t = p.top_values ?? [];
  return (t as unknown[]).map((x) => (Array.isArray(x) ? { value: x[0], count: Number(x[1]) } : (x as { value: unknown; count: number })));
}

function Explorer({ ws, did, columns, typeName, combined }: { combined: boolean; ws: string; did: string; columns: { name: string; type: string; hidden?: boolean }[]; typeName: string | null }) {
  const [page, setPage] = useState(1);
  const [size, setSize] = useState(25);
  const [q, setQ] = useState("");
  const [qDebounced, setQD] = useState("");
  const [sort, setSort] = useState("");
  const [dir, setDir] = useState<"asc" | "desc">("asc");
  const [fcol, setFcol] = useState("");
  const [fval, setFval] = useState("");
  const [hidden, setHidden] = useState<Set<string>>(new Set());
  useEffect(() => {
    const t = setTimeout(() => {
      setQD(q);
      setPage(1);
    }, 300);
    return () => clearTimeout(t);
  }, [q]);
  const path = `/workspaces/${ws}/datasets/${did}/rows${qs({ page, size, q: qDebounced, sort, direction: dir, filter_column: fval ? fcol : "", filter_value: fcol ? fval : "" })}`;
  const rows = useApi<RowsData>(path);
  const [origin, setOrigin] = useState<{ id: string; title: string } | null>(null);
  const visible = columns.filter((c) => !hidden.has(c.name));
  const pages = rows.data ? Math.max(1, Math.ceil(rows.data.total / size)) : 1;

  const toggleSort = (c: string) => {
    if (sort === c) setDir(dir === "asc" ? "desc" : "asc");
    else {
      setSort(c);
      setDir("asc");
    }
  };

  return (
    <div className="panel">
      <div className="panel-head" style={{ flexWrap: "wrap" }}>
        <div className="row wrap grow">
          <input className="input" style={{ width: 220 }} placeholder="Search rows" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search rows" />
          <select className="input" value={fcol} onChange={(e) => setFcol(e.target.value)} aria-label="Filter column">
            <option value="">Filter column</option>
            {columns.map((c) => <option key={c.name} value={c.name}>{c.name}</option>)}
          </select>
          {fcol && <input className="input" style={{ width: 160 }} placeholder="contains" value={fval} onChange={(e) => { setFval(e.target.value); setPage(1); }} aria-label={`Value for ${fcol}`} />}
          <details className="popover-wrap" style={{ position: "relative" }}>
            <summary className="btn sm" style={{ listStyle: "none" }}><Columns3 size={13} /> Columns ({visible.length}/{columns.length})</summary>
            <div className="panel" style={{ position: "absolute", zIndex: 5, top: 32, left: 0, padding: 10, width: 240, maxHeight: 300, overflow: "auto", boxShadow: "var(--shadow-pop)" }}>
              {columns.map((c) => (
                <label key={c.name} className="check" style={{ display: "flex", padding: "2px 0" }}>
                  <input type="checkbox" checked={!hidden.has(c.name)} onChange={() => {
                    const n = new Set(hidden);
                    if (n.has(c.name)) n.delete(c.name); else n.add(c.name);
                    setHidden(n);
                  }} />
                  {c.name}
                </label>
              ))}
            </div>
          </details>
        </div>
        <a className="btn sm" href={`${API}/workspaces/${ws}/datasets/${did}/export.csv`} download><Download size={13} /> Export CSV</a>
      </div>
      <Async state={rows}>
        {(d) => d.items.length === 0 ? <Empty title="No rows match" /> : (
          <>
            <div className="table-wrap" style={{ maxHeight: 560 }}>
              <table className="data">
                <thead>
                  <tr>
                    <th className="num">Row</th>
                    {visible.map((c) => (
                      <th key={c.name} className="sortable" aria-sort={sort === c.name ? (dir === "asc" ? "ascending" : "descending") : "none"}>
                        <button onClick={() => toggleSort(c.name)}>
                          {c.name}
                          <span className="xs faint mono">{c.type}</span>
                          {sort === c.name && (dir === "asc" ? <ArrowUp size={12} /> : <ArrowDown size={12} />)}
                        </button>
                      </th>
                    ))}
                    <th>{typeName ?? "Object"}</th>
                    {combined && <th>Made from</th>}
                  </tr>
                </thead>
                <tbody>
                  {d.items.map((r) => (
                    <tr key={r.id}>
                      <td className="num faint">{r.row_number}</td>
                      {visible.map((c) => {
                        const v = r.data[c.name];
                        return <td key={c.name} className={v === null || v === undefined || v === "" ? "cell-null" : ""}>{v === null || v === undefined || v === "" ? (c.hidden ? "hidden" : "empty") : show(v)}</td>;
                      })}
                      <td className="nowrap">
                        {r.object_id ? <Link to={`/w/${ws}/objects/${r.object_id}`} aria-label={`Open object for row ${r.row_number}`}><ExternalLink size={13} /> Open</Link> : <span className="faint">–</span>}
                      </td>
                      {combined && <td><button className="btn sm ghost" aria-label={`Where row ${r.row_number} comes from`} onClick={() => setOrigin({ id: r.id, title: `row ${r.row_number}` })}><Combine size={13} /> Show rows</button></td>}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="panel-head" style={{ borderTop: "1px solid var(--line)", borderBottom: 0 }}>
              <span className="small muted">{num(d.total)} rows{qDebounced || fval ? " match" : ""}</span>
              <div className="row">
                <select className="input" value={size} onChange={(e) => { setSize(Number(e.target.value)); setPage(1); }} aria-label="Rows per page">
                  {[10, 25, 50, 100].map((s) => <option key={s} value={s}>{s} per page</option>)}
                </select>
                <button className="btn sm" disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous</button>
                <span className="small nowrap">Page {page} of {pages}</span>
                <button className="btn sm" disabled={page >= pages} onClick={() => setPage(page + 1)}>Next</button>
              </div>
            </div>
          </>
        )}
      </Async>
      {origin && <OriginsModal ws={ws} record={origin} onClose={() => setOrigin(null)} />}
    </div>
  );
}

function Profiles({ profile, columns }: { profile: Record<string, Profile>; columns: { name: string; type: string; hidden?: boolean }[] }) {
  const list = columns.map((c) => profile?.[c.name]).filter(Boolean) as Profile[];
  if (!list.length) return <div className="panel"><Empty title="No column profile for this dataset" /></div>;
  return (
    <div className="panel">
      <div className="table-wrap">
        <table className="data">
          <thead><tr><th>Column</th><th>Type</th><th>Meaning</th><th className="num">Filled</th><th className="num">Distinct</th><th className="num">Unique</th><th>Range</th><th>Most common</th></tr></thead>
          <tbody>
            {list.map((p) => (
              <tr key={p.name}>
                <td style={{ fontWeight: 500 }}>{p.name}</td>
                <td className="mono xs">{p.type}{p.currency ? ` ${p.currency}` : ""}</td>
                <td>{p.semantic?.length ? <Badge tone="prov">{([] as string[]).concat(p.semantic).map((x) => x.replace("holds:", "")).join(", ")}</Badge> : <span className="faint">–</span>}</td>
                <td className="num">
                  <div style={{ minWidth: 70 }}>{pct(1 - (p.null_rate ?? 0))}</div>
                  <div className="bar" style={{ marginTop: 3 }}><i style={{ width: `${(1 - (p.null_rate ?? 0)) * 100}%`, background: (p.null_rate ?? 0) > 0.2 ? "var(--warn)" : "var(--prov)" }} /></div>
                </td>
                <td className="num">{num(p.distinct)}</td>
                <td className="num">{pct(p.uniqueness)}</td>
                <td className="small nowrap">{p.min != null || p.max != null ? `${show(p.min)} to ${show(p.max)}` : "–"}{p.mean != null ? <div className="xs faint">mean {Number(p.mean).toFixed(2)}</div> : null}</td>
                <td className="small" style={{ maxWidth: 280 }}>
                  {topValues(p).slice(0, 3).map((t, i) => <div key={i} className="truncate"><span className="mono xs">{show(t.value)}</span> <span className="faint xs">×{t.count}</span></div>)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

export function QualityList({ findings, ws, did }: { findings: Finding[]; ws?: string; did?: string }) {
  if (!findings.length) return <Empty title="No quality findings" icon={<Badge tone="ok">Clean</Badge>}><p>Profiling found no missing keys, duplicates, type mismatches or outliers.</p></Empty>;
  return (
    <div className="table-wrap">
      <table className="data">
        <thead><tr><th>Severity</th><th>Column</th><th>Check</th><th>Finding</th></tr></thead>
        <tbody>
          {findings.map((f, i) => (
            <tr key={i}>
              <td><Badge tone={severityTone(f.severity)}>{f.severity}</Badge></td>
              <td className="mono xs">{f.column ?? "–"}</td>
              <td className="mono xs muted">{f.code}</td>
              <td>{f.message}{ws && did && f.column ? <> <Link className="xs" to={`/w/${ws}/datasets/${did}`}>View rows</Link></> : null}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function MappingTable({ mappings, ws, onChanged, showDataset }: { mappings: Mapping[]; ws: string; onChanged: () => void; showDataset?: boolean }) {
  const { workspaces } = useSession();
  const canEdit = (workspaces.find((w) => w.id === ws)?.role ?? "viewer") !== "viewer";
  const { run, busy } = useAction();
  const toast = useToast();
  const [editing, setEditing] = useState<string | null>(null);
  const [val, setVal] = useState("");
  if (!mappings.length) return <Empty title="No mappings" />;
  return (
    <div className="table-wrap">
      <table className="data">
        <thead><tr>{showDataset && <th>Dataset</th>}<th>Source column</th><th>Becomes</th><th>Type</th><th>Why</th><th>Status</th>{canEdit && <th />}</tr></thead>
        <tbody>
          {mappings.map((m) => (
            <tr key={m.id}>
              {showDataset && <td className="small truncate" style={{ maxWidth: 180 }}>{m.dataset}</td>}
              <td className="mono xs">{m.source_column}</td>
              <td>
                {editing === m.id ? (
                  <form className="row" onSubmit={(e) => {
                    e.preventDefault();
                    run(() => patch<{ updated?: string[] }>(`/workspaces/${ws}/ontology/mappings/${m.id}`, { property_name: val }), "Mapping corrected").then((r) => { setEditing(null); onChanged(); const left = r && leftOver(r); if (left) toast(left, true); });
                  }}>
                    <input className="input" value={val} onChange={(e) => setVal(e.target.value)} aria-label="Property name" style={{ width: 150 }} />
                    <button className="btn sm primary" disabled={busy || !val.trim()}>Save</button>
                    <button type="button" className="btn sm" onClick={() => setEditing(null)}>Cancel</button>
                  </form>
                ) : (
                  <span>
                    <span className="xs faint">{m.kind}</span>{" "}
                    <strong style={{ fontWeight: 500 }}>{m.property_name ?? "–"}</strong>
                    {m.transform && <span className="xs mono faint"> via {m.transform}</span>}
                  </span>
                )}
              </td>
              <td>{m.object_type ? <TypeChip name={m.object_type} /> : "–"}</td>
              <td className="small" style={{ maxWidth: 360 }}>
                {m.rationale ?? "–"}
                {m.evidence != null && (typeof m.evidence !== "object" || Object.keys(m.evidence as object).length > 0) && (
                  <details className="more"><summary>Evidence</summary><pre>{JSON.stringify(m.evidence, null, 2)}</pre></details>
                )}
              </td>
              <td><StatusPill state={m.status} /></td>
              {canEdit && (
                <td className="nowrap">
                  {["property", "key"].includes(m.kind) && editing !== m.id && (
                    <button className="btn sm ghost" onClick={() => { setEditing(m.id); setVal(m.property_name ?? ""); }}>Rename</button>
                  )}
                  {m.status !== "approved" && <button className="btn sm ghost" disabled={busy} onClick={() => run(() => patch(`/workspaces/${ws}/ontology/mappings/${m.id}`, { status: "approved" }), "Mapping approved").then(onChanged)}>Approve</button>}
                  {m.status !== "rejected" && <button className="btn sm ghost" disabled={busy} onClick={() => run(() => patch(`/workspaces/${ws}/ontology/mappings/${m.id}`, { status: "rejected" }), "Mapping rejected").then(onChanged)}>Reject</button>}
                </td>
              )}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

type DTab = "rows" | "columns" | "quality" | "mappings" | "schema" | "source";
export function DatasetDetail() {
  const { ws = "", did = "" } = useParams();
  const state = useApi<DatasetDetailData>(`/workspaces/${ws}/datasets/${did}`, [ws, did]);
  const [tab, setTab] = useState<DTab>("rows");
  const [checking, setChecking] = useState(false);
  const d = state.data;
  const quality = useMemo(() => d?.dataset.quality ?? [], [d]);
  return (
    <>
      <PageHead
        title={d?.dataset.name ?? "Dataset"}
        sub={d ? <span className="row wrap"><span>{num(d.dataset.row_count)} rows, {d.dataset.columns.length} columns, schema version {d.dataset.schema_version}.</span>{d.dataset.object_type && <>Rows become <TypeChip name={d.dataset.object_type} /></>}</span> : undefined}
        actions={d ? <>
          {d.dataset.checks !== undefined && <><ChecksBadge of={d.dataset.checks} /><button className="btn" onClick={() => setChecking(true)}><CircleCheck /> Checks</button></>}
          {d.dataset.object_type_id && <Link className="btn" to={`/w/${ws}/graph?types=${d.dataset.object_type_id}`}><Network /> Show in graph</Link>}
        </> : undefined}
      />
      {checking && d && <ChecksEditor ws={ws} of="datasets" source={{ id: did, name: d.dataset.name }} onClose={() => setChecking(false)} onSaved={() => { setChecking(false); state.reload(); }} />}
      <Async state={state}>
        {(d) => d.dataset.closed ? (
          <div className="panel"><Empty title="A security label covers this file"><p>You see that {d.file?.filename ?? "it"} is here, and not what it holds. A workspace owner can say who holds the label. If there is a key at the top of the page, a reason may open it.</p></Empty></div>
        ) : (
          <>
            <Tabs label="Dataset sections" value={tab} onChange={setTab} tabs={[
              { id: "rows", label: "Records" },
              { id: "columns", label: "Column profiles" },
              { id: "quality", label: <>Quality {quality.length > 0 && <Badge tone="warn">{quality.length}</Badge>}</> },
              { id: "mappings", label: `Mappings (${d.mappings.length})` },
              { id: "schema", label: "Schema versions" },
              { id: "source", label: "Source file" },
            ]} />
            {tab === "rows" && (d.dataset.columns.length ? <Explorer ws={ws} did={did} columns={d.dataset.columns} typeName={d.dataset.object_type} combined={d.dataset.combined} /> : <div className="panel"><Empty title="This dataset has no tabular rows">{d.dataset.kind === "document" && <p>It is a document. Its text blocks are searchable and linked to the objects they mention.</p>}</Empty></div>)}
            {tab === "columns" && <Profiles profile={d.dataset.profile} columns={d.dataset.columns} />}
            {tab === "quality" && <div className="panel"><QualityList findings={quality} /></div>}
            {tab === "mappings" && <div className="panel"><MappingTable mappings={d.mappings} ws={ws} onChanged={state.reload} /></div>}
            {tab === "schema" && (
              <div className="panel">
                {d.schema_versions.length === 0 ? <Empty title="No schema versions recorded" /> : (
                  <table className="data">
                    <thead><tr><th>Version</th><th>Columns</th><th>Recorded</th></tr></thead>
                    <tbody>
                      {d.schema_versions.map((v) => (
                        <tr key={v.version}>
                          <td>v{v.version}</td>
                          <td className="small">{(v.columns ?? []).map((c) => c.name).join(", ")}</td>
                          <td className="nowrap muted">{stamp(v.created_at)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </div>
            )}
            {tab === "source" && (
              <div className="panel"><div className="panel-body">
                {d.file ? (
                  <dl className="kv">
                    <dt>File</dt><dd>{d.file.filename}</dd>
                    <dt>Part</dt><dd>{d.dataset.source_part ?? "–"}</dd>
                    <dt>SHA-256</dt><dd className="mono xs">{d.file.sha256}</dd>
                    <dt>Uploaded</dt><dd>{stamp(d.file.created_at)}</dd>
                    <dt>Pipeline</dt><dd><Link to={`/w/${ws}/uploads`}>See its timeline in Uploads</Link></dd>
                  </dl>
                ) : <p className="muted">This dataset was not produced from an uploaded file (for example, a domain pack).</p>}
              </div></div>
            )}
          </>
        )}
      </Async>
    </>
  );
}
