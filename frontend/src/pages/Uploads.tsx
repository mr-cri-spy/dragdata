import { useMemo, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { ChevronDown, ChevronRight, Download, FilePlus2, RotateCcw, Square, Trash2, UploadCloud, X } from "lucide-react";
import { API, post, type FileRow, type JobEvent } from "../api";
import { PageHead } from "../components/Shell";
import { FolderBar, InFolder, useFolders, type Folders } from "../components/folders";
import { DeleteFile, PreviewUpload } from "../components/impact";
import { Async, Badge, Empty, PipelineRail, StatusPill, Tabs, useAction, useApi } from "../components/ui";
import { bytes, clock, stamp, when } from "../format";
import { furthestStage, useEvents, useOnEvents, useSession, useUploads, type LocalUpload } from "../state";

interface Batch { id: string; name: string; created_at: string; status_counts: Record<string, number> }
interface Job { id: string; file_id: string; filename: string; kind: string; state: string; attempts: number; error: string | null; stats: Record<string, unknown> | null; created_at: string; finished_at: string | null }

const ACTIVE = new Set(["QUEUED", "EXTRACTING", "PROFILING", "SCHEMA_DISCOVERY", "MAPPING", "ENTITY_RESOLUTION", "GRAPH_UPDATING", "VALIDATING", "STORED", "UPLOADED", "CREATED"]);

const PHASE_LABEL: Record<string, string> = {
  hashing: "Computing checksum", requesting: "Registering", uploading: "Uploading", finalizing: "Verifying in storage",
  rejected: "Rejected", duplicate: "Duplicate", error: "Upload failed", aborted: "Cancelled", handed_off: "Queued",
};

function DropZone({ onFiles, disabled, canPreview }: { onFiles: (f: File[]) => void; disabled?: boolean; canPreview: boolean }) {
  const [trying, setTrying] = useState<File | null>(null);
  const one = useRef<HTMLInputElement>(null);
  const [over, setOver] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const { health } = useSession();
  const exts = health ? Object.values(health.formats).flatMap((f) => f.extensions) : [];
  return (
    <div
      className={`dropzone ${over ? "over" : ""}`}
      onDragOver={(e) => {
        e.preventDefault();
        setOver(true);
      }}
      onDragLeave={() => setOver(false)}
      onDrop={(e) => {
        e.preventDefault();
        setOver(false);
        if (!disabled) onFiles(Array.from(e.dataTransfer.files));
      }}
      data-testid="dropzone"
    >
      <div className="dz-icon"><UploadCloud size={22} /></div>
      <div className="grow stack tight">
        <h2>Drop files to add them to the graph</h2>
        <p className="small muted">
          Several at once is fine, and you can add more while others are processing. Each file is checksummed in your browser, sent straight to storage and
          then processed in the background.
          {health && <> Up to {bytes(health.limits.max_file_bytes)} per file.</>}
        </p>
        {exts.length > 0 && <p className="xs faint">Accepted: <span className="mono">{exts.join(" ")}</span></p>}
      </div>
      <input
        ref={input} type="file" multiple hidden accept={exts.join(",")} aria-label="Choose files to upload" data-testid="file-input"
        onChange={(e) => {
          onFiles(Array.from(e.target.files ?? []));
          e.target.value = "";
        }}
      />
      <button className="btn primary" onClick={() => input.current?.click()} disabled={disabled}>
        <FilePlus2 /> Choose files
      </button>
      <input
        ref={one} type="file" hidden accept={exts.join(",")} aria-label="Choose a file to preview" data-testid="preview-input"
        onChange={(e) => {
          setTrying(e.target.files?.[0] ?? null);
          e.target.value = "";
        }}
      />
      {canPreview && <button className="btn" onClick={() => one.current?.click()} disabled={disabled} title="See what a file would change before you upload it">Preview a file</button>}
      {trying && <PreviewUpload file={trying} onClose={() => setTrying(null)} onUpload={() => onFiles([trying])} />}
    </div>
  );
}

function SamplePacks() {
  const packs = useApi<{ items: { id: string; description: string; url: string }[] }>("/samples", []);
  if (!packs.data?.items.length) return null;
  return (
    <details className="panel" style={{ padding: "10px 16px" }}>
      <summary className="small" style={{ cursor: "pointer" }}>Need test files? Download a synthetic sample pack</summary>
      <div className="stack tight" style={{ marginTop: 10 }}>
        <p className="xs muted">Generated, fictional data only. Unzip a pack and drop its files above; upload batch 1 first, then batch 2 to see updates, a duplicate and a conflict.</p>
        {packs.data.items.map((p) => (
          <div key={p.id} className="row between wrap">
            <span className="small"><span className="mono">{p.id}</span> <span className="muted">{p.description}</span></span>
            <a className="btn sm" href={p.url.startsWith("/") ? p.url : `${API}/samples/${p.id}.zip`} download><Download size={13} /> {p.id}.zip</a>
          </div>
        ))}
      </div>
    </details>
  );
}

function Timeline({ events }: { events: JobEvent[] }) {
  if (!events.length) return <p className="xs faint" style={{ marginTop: 8 }}>No pipeline events yet.</p>;
  return (
    <ul className="events">
      {events.map((e) => (
        <li key={e.id} className={["COMPLETED", "PARTIALLY_COMPLETED"].includes(e.state) ? "done" : ["FAILED", "HELD"].includes(e.state) ? "fail" : ""}>
          <time>{clock(e.created_at)}</time>
          <span className="xs mono faint" style={{ marginRight: 6 }}>{e.state}</span>
          {e.message}
          {e.detail && Object.keys(e.detail).length > 0 && (
            <details className="more">
              <summary>Details</summary>
              <pre>{JSON.stringify(e.detail, null, 2)}</pre>
            </details>
          )}
        </li>
      ))}
    </ul>
  );
}

function FileLine({ f, local, events, canEdit, anywhere, isOwner, folders, onChanged }: {
  f: FileRow; folders: Folders; local?: LocalUpload; events: JobEvent[]; canEdit: boolean; anywhere: boolean; isOwner: boolean; onChanged: () => void;
}) {
  const { ws = "" } = useParams();
  const [open, setOpen] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const { run, busy } = useAction();
  const { abort } = useUploads();
  const uploading = local && ["uploading", "finalizing"].includes(local.phase);
  const state = uploading ? "UPLOADING" : f.status;
  const reached = furthestStage(events, f.status);
  const last = events[events.length - 1];
  const summary = (f.summary ?? null) as Record<string, number | string[]> | null;
  const act = (path: string, ok: string) => run(() => post(`/workspaces/${ws}/files/${f.id}/${path}`), ok).then(onChanged);

  return (
    <div className="file-row" data-testid="file-row" data-filename={f.filename} data-status={f.status}>
      <div className="row between wrap">
        <div className="row grow" style={{ minWidth: 220 }}>
          <button className="btn ghost icon sm" onClick={() => setOpen(!open)} aria-expanded={open} aria-label={`${open ? "Hide" : "Show"} timeline for ${f.filename}`}>
            {open ? <ChevronDown size={15} /> : <ChevronRight size={15} />}
          </button>
          <span className="file-name truncate">{f.filename}</span>
          <span className="xs faint nowrap">{bytes(f.size_bytes)}{f.format ? `, ${f.format.toUpperCase()}` : ""}</span>
        </div>
        <div className="row wrap">
          <StatusPill state={state} />
          {ACTIVE.has(f.status) && canEdit && (
            <button className="btn sm" disabled={busy} onClick={() => {
              if (uploading && local) abort(local.key);
              else act("cancel", "Cancellation requested");
            }}><Square size={12} /> Cancel</button>
          )}
          {["FAILED", "CANCELLED", "HELD"].includes(f.status) && canEdit && f.sha256 && (
            <button className="btn sm" disabled={busy} onClick={() => act("retry", "Queued again")}><RotateCcw size={12} /> {f.status === "HELD" ? "Check again" : "Retry"}</button>
          )}
          {f.status === "HELD" && isOwner && (
            <button className="btn sm" disabled={busy} onClick={() => act("load-anyway", "Queued. The checks stay for the next version")}>Load it anyway</button>
          )}
          {["COMPLETED", "PARTIALLY_COMPLETED", "NEEDS_REVIEW"].includes(f.status) && canEdit && (
            <button className="btn sm" disabled={busy} onClick={() => act("reprocess", "Reprocessing")}><RotateCcw size={12} /> Reprocess</button>
          )}
          {isOwner && !ACTIVE.has(f.status) && (
            <button className="btn sm ghost icon" aria-label={`Delete ${f.filename}`} disabled={busy} onClick={() => setDeleting(true)}><Trash2 size={13} /></button>
          )}
          {deleting && <DeleteFile id={f.id} filename={f.filename} onClose={() => setDeleting(false)} onDeleted={onChanged} />}
        </div>
      </div>
      {f.status === "DUPLICATE" ? (
        <p className="small muted" style={{ marginTop: 6 }}>Identical bytes are already in this workspace, so nothing was stored or processed twice.</p>
      ) : (
        <>
          {uploading && local ? (
            <div style={{ marginTop: 10 }}>
              <div className="upload-progress" role="progressbar" aria-valuenow={Math.round(local.progress * 100)} aria-valuemin={0} aria-valuemax={100} aria-label={`Upload of ${f.filename}`}>
                <i style={{ width: `${local.progress * 100}%` }} />
              </div>
              <div className="xs muted" style={{ marginTop: 4 }}>{PHASE_LABEL[local.phase]}, {Math.round(local.progress * 100)}%</div>
            </div>
          ) : (
            <PipelineRail state={f.status} reached={reached} />
          )}
          <div className="row between wrap" style={{ marginTop: 4 }}>
            <span className="small muted">{f.error ? <span style={{ color: f.status === "HELD" ? "var(--warn)" : "var(--bad)" }}>{f.error}</span> : last?.message ?? "Waiting for the worker"}</span>
            {summary && typeof summary === "object" && (
              <span className="row wrap xs muted">
                {summary.rows != null && <span>{String(summary.rows)} rows</span>}
                {summary.objects_created != null && <span>{String(summary.objects_created)} new objects</span>}
                {summary.links_created != null && <span>{String(summary.links_created)} links</span>}
                {Number(summary.duplicates_flagged) > 0 && <Badge tone="warn">{String(summary.duplicates_flagged)} possible duplicates</Badge>}
                {Number(summary.conflicts) > 0 && <Badge tone="warn">{String(summary.conflicts)} conflicts</Badge>}
              </span>
            )}
          </div>
        </>
      )}
      {open && (
        <div style={{ marginTop: 8 }}>
          <Timeline events={events} />
          <div className="row wrap small" style={{ marginTop: 8 }}>
            <span className="faint">File</span> <span className="mono xs">{f.id}</span>
            {f.sha256 && <><span className="faint">SHA-256</span> <span className="mono xs truncate" style={{ maxWidth: 260 }}>{f.sha256}</span></>}
            <Link to={`/w/${ws}/datasets?file=${f.id}`}>Datasets from this file</Link>
            <InFolder ws={ws} file={f} folders={folders} canEdit={anywhere} onChanged={onChanged} />
          </div>
        </div>
      )}
    </div>
  );
}

function LocalLine({ u }: { u: LocalUpload }) {
  const { dismiss, retryLocal, abort } = useUploads();
  const bad = ["rejected", "error", "aborted"].includes(u.phase);
  return (
    <div className="file-row" data-testid="local-row" data-filename={u.name} data-phase={u.phase}>
      <div className="row between wrap">
        <div className="row grow">
          <span className="file-name truncate">{u.name}</span>
          <span className="xs faint">{bytes(u.size)}</span>
        </div>
        <div className="row">
          <span className={`badge ${bad ? "bad" : u.phase === "duplicate" ? "" : "info"}`}><span className="dot" aria-hidden />{PHASE_LABEL[u.phase]}</span>
          {u.phase === "uploading" && <button className="btn sm" onClick={() => abort(u.key)}>Cancel</button>}
          {u.phase === "error" && u.file && <button className="btn sm" onClick={() => retryLocal(u.key)}><RotateCcw size={12} /> Retry</button>}
          {bad && <button className="btn ghost icon sm" aria-label={`Dismiss ${u.name}`} onClick={() => dismiss(u.key)}><X size={13} /></button>}
        </div>
      </div>
      {u.message && <p className="small" style={{ marginTop: 6, color: bad ? "var(--bad)" : "var(--text-2)" }}>{u.message}</p>}
      {u.phase === "uploading" && (
        <div className="upload-progress" style={{ marginTop: 8 }}><i style={{ width: `${u.progress * 100}%` }} /></div>
      )}
    </div>
  );
}

interface Files { items: FileRow[]; folder_id: string | null }

export function Uploads() {
  const { ws = "" } = useParams();
  const { workspaces } = useSession();
  const role = workspaces.find((w) => w.id === ws)?.role ?? "viewer";
  const canEdit = role !== "viewer";
  const files = useApi<Files>(`/workspaces/${ws}/files`, [ws]);
  const batches = useApi<{ items: Batch[] }>(`/workspaces/${ws}/batches`, [ws]);
  const jobs = useApi<{ items: Job[] }>(`/workspaces/${ws}/jobs`, [ws]);
  const folders = useFolders(ws);
  const [chosen, setFolder] = useState<string | null>(null);
  const folder = folders.items.some((f) => f.id === chosen) ? chosen : null;
  const inFolder = useApi<Files>(folder && `/workspaces/${ws}/files?folder_id=${folder}`, [ws]);
  // Asked for by itself, since the list of all files ends after the newest. What another folder held is not shown for this one.
  const shown = !folder ? files : inFolder.data?.folder_id === folder ? inFolder : { ...inFolder, data: null };
  const { byFile } = useEvents();
  const { items, add } = useUploads();
  const { run } = useAction();
  const [tab, setTab] = useState<"monitor" | "history">("monitor");
  const reloadAll = () => {
    files.reload();
    inFolder.reload();
    batches.reload();
    jobs.reload();
    folders.reload();
  };
  useOnEvents(reloadAll, 600);

  const mine = items.filter((u) => u.ws === ws);
  const localByFile = useMemo(() => new Map(mine.filter((u) => u.fileId).map((u) => [u.fileId!, u])), [mine]);
  const serverIds = new Set((files.data?.items ?? []).map((f) => f.id));
  // Local rows that the server list does not show yet (or never will: rejected, failed before registering).
  const pendingNoDup = mine.filter((u) => !u.fileId || !serverIds.has(u.fileId) || u.phase === "error");

  const onFiles = (fs: File[]) => {
    if (!fs.length) return;
    run(async () => {
      await add(ws, fs, folder);
      reloadAll();
    });
    setTimeout(reloadAll, 400);
  };

  const grouped = useMemo(() => {
    const byBatch = new Map<string, FileRow[]>();
    for (const f of shown.data?.items ?? []) {
      const k = f.batch_id ?? "none";
      byBatch.set(k, [...(byBatch.get(k) ?? []), f]);
    }
    const names = new Map((batches.data?.items ?? []).map((b) => [b.id, b]));
    return [...byBatch.entries()].map(([id, fs]) => ({ id, batch: names.get(id), files: fs.sort((a, b) => a.filename.localeCompare(b.filename)) }))
      .sort((a, b) => (b.batch?.created_at ?? "").localeCompare(a.batch?.created_at ?? ""));
  }, [shown.data, batches.data]);

  return (
    <>
      <PageHead title="Uploads" sub="Drop files in, watch each one move through the pipeline, and retry or reprocess when needed." />
      <div className="stack loose">
        {(folder ? folders.items.some((f) => f.id === folder && f.may_change) : canEdit) ? <DropZone onFiles={onFiles} canPreview={canEdit} /> : <div className="note-box">{folder && canEdit ? "Only the team of this folder and the owners add files to it." : folders.items.some((f) => f.may_change) ? "You can add files to the folders whose team you are in. Choose one below." : "You have view access to this workspace, so uploading is turned off."}</div>}
        <FolderBar ws={ws} folders={folders} chosen={folder} onChoose={setFolder} canEdit={canEdit} owner={role === "owner"} onChanged={reloadAll} />
        {canEdit && <SamplePacks />}

        <div>
          <Tabs label="Upload views" value={tab} onChange={setTab} tabs={[{ id: "monitor", label: "Live monitor" }, { id: "history", label: "Job history" }]} />
          {tab === "monitor" ? (
            <div className="stack">
              {pendingNoDup.length > 0 && (
                <div className="panel">
                  <div className="panel-head"><h2>Sending</h2><span className="xs muted">{pendingNoDup.length} file(s)</span></div>
                  {pendingNoDup.map((u) => <LocalLine key={u.key} u={u} />)}
                </div>
              )}
              <Async state={shown}>
                {(d) =>
                  !folder && d.items.length === 0 && !pendingNoDup.length ? (
                    <div className="panel"><Empty title="No uploads in this workspace">
                      <p>Files you add appear here with a live pipeline for each one.</p>
                    </Empty></div>
                  ) : (
                    <>
                      {folder && grouped.length === 0 && <div className="panel"><Empty title="Nothing in this folder yet" /></div>}
                      {grouped.map((g) => {
                        const counts = g.batch?.status_counts ?? {};
                        const running = g.files.filter((f) => ACTIVE.has(f.status)).length;
                        return (
                          <section className="panel" key={g.id} aria-label={g.batch?.name ?? "Files"}>
                            <div className="panel-head">
                              <div>
                                <h2>{g.batch?.name ?? "Files"}</h2>
                                <div className="xs muted">{g.batch ? stamp(g.batch.created_at) : ""}</div>
                              </div>
                              <div className="row wrap xs">
                                {running > 0 && <Badge tone="info">{running} processing</Badge>}
                                {Object.entries(counts).filter(([s]) => !ACTIVE.has(s)).map(([s, n]) => (
                                  <span key={s} className="muted">{n} {s.toLowerCase().replace(/_/g, " ")}</span>
                                ))}
                              </div>
                            </div>
                            {g.files.map((f) => (
                              <FileLine key={f.id} f={f} local={localByFile.get(f.id)} events={byFile.get(f.id) ?? []} canEdit={folders.items.find((x) => x.id === f.folder_id)?.may_change ?? canEdit} anywhere={canEdit} isOwner={role === "owner"} folders={folders} onChanged={reloadAll} />
                            ))}
                          </section>
                        );
                      })}
                    </>
                  )
                }
              </Async>
            </div>
          ) : (
            <div className="panel">
              <Async state={jobs}>
                {(d) =>
                  d.items.length === 0 ? <Empty title="No jobs have run yet" /> : (
                    <div className="table-wrap">
                      <table className="data">
                        <thead><tr><th>File</th><th>Kind</th><th>State</th><th className="num">Attempts</th><th>Result</th><th>Started</th><th>Finished</th></tr></thead>
                        <tbody>
                          {d.items.map((j) => (
                            <tr key={j.id}>
                              <td className="truncate" style={{ maxWidth: 260 }}>{j.filename}</td>
                              <td className="muted">{j.kind}</td>
                              <td><StatusPill state={j.state} /></td>
                              <td className="num">{j.attempts}</td>
                              <td className="small" style={{ maxWidth: 340 }}>
                                {j.error ? <span style={{ color: "var(--bad)" }}>{j.error}</span> : j.stats ? (
                                  <span className="muted">{["rows", "objects_created", "links_created", "duplicates_flagged"].filter((k) => j.stats![k] != null).map((k) => `${j.stats![k]} ${k.replace(/_/g, " ")}`).join(", ")}</span>
                                ) : "–"}
                              </td>
                              <td className="nowrap muted">{when(j.created_at)}</td>
                              <td className="nowrap muted">{j.finished_at ? clock(j.finished_at) : "–"}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )
                }
              </Async>
            </div>
          )}
        </div>
      </div>
    </>
  );
}
