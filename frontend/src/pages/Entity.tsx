import { Fragment, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { ArrowLeftRight, GitBranch, GitMerge, Link2, MessageCircleQuestion, Network, Pencil, Trash2, Undo2, X, Zap } from "lucide-react";
import { draftOf, post, type NodeView } from "../api";
import { PageHead } from "../components/Shell";
import { Async, Badge, Empty, Field, Modal, SourceChip, Tabs, TypeChip, useAction, useApi } from "../components/ui";
import { DeleteNote, PickObject, RunAction, RunHistory, type ActionType } from "../components/actions";
import { AskFunction, canAsk, type CodeFunction } from "../components/code";
import { DetailedOnObject, type DetailedOn } from "../components/detailed";
import { OriginsModal } from "../components/combine";
import { OverTime, type Timeline } from "../components/timeline";
import { num, shapeOf, show, stamp, when } from "../format";
import { PlaceMap } from "../components/placemap";
import { useSession } from "../state";
import { Value, rank, type Format } from "../values";
import { GroupsInput, GroupsTable, asRows, isGroups, type Filled } from "../components/groups";
import { SeriesLine, isSeries } from "../components/series";
import { AttachedHere, EditFile, entriesOf, fileOf, filesOf, holdsFiles } from "../components/attached";
import { EditTogether, groupsOf, type InGroup } from "../components/together";

interface PropSource { value: unknown; file_id: string | null; filename: string | null; location: unknown; column: string | null; transform: string | null; record_id: string | null; combined: boolean; active: boolean; asserted_at: string }
interface Conflict { property: string; values: { value: unknown; sources: { file_id: string; filename: string; location: unknown; assertion_id: string }[] }[] }
export interface ObjectDetail {
  object: Omit<NodeView, "conflicts"> & { properties: Record<string, unknown>; hidden_properties: string[]; conflicts: Conflict[]; version: number; created_at: string; updated_at: string; merged_into: string | null; key_property: string | null; title_property: string | null };
  type: { id: string; name: string; properties: { name: string; type: string; format?: Format; group?: InGroup }[] };
  links: { id: string; direction: "in" | "out"; link_type: string; via: string | null; other: NodeView; evidence: unknown[] }[];
  detailed_links: DetailedOn[];
  property_sources: Record<string, PropSource[]>;
  calculated: { name: string; value: unknown; type: string; formula: string; reads: string[]; linked: { type: string; records: number }[] }[];
  source_files: { id: string; filename: string; format: string; created_at: string; status: string; assertions: number }[];
  versions: { version: number; properties: Record<string, unknown>; changed: string[] | Record<string, unknown> | null; reason: string | null; created_at: string; job_id: string | null }[];
  merged_from: { id: string; merged_id: string; actor: string | null; created_at: string; undone_at?: string | null }[];
  merges: { id: string; survivor_id: string; merged_id: string; actor: string | null; created_at: string; undone_at?: string | null }[];
}

function EditProperty({ ws, oid, props, kinds, now, initial, onDone, onClose }: { ws: string; oid: string; props: string[]; kinds: Map<string, string>; now: Record<string, unknown>; initial?: string; onDone: () => void; onClose: () => void }) {
  const [prop, setProp] = useState(initial ?? props[0] ?? "");
  const [value, setValue] = useState("");
  const [rows, setRows] = useState<Record<string, Filled[]>>({});  // by property, so that nothing typed for one is saved for another
  const [note, setNote] = useState("");
  const { run, busy } = useAction();
  const kind = kinds.get(prop), grouped = isGroups(kind), groups = Object.prototype.hasOwnProperty.call(rows, prop) ? rows[prop] : asRows(now[prop]);
  return (
    <Modal wide={grouped} title="Edit a property" onClose={onClose} footer={
      <>
        <button className="btn" onClick={onClose}>Cancel</button>
        <button className="btn primary" disabled={busy || !prop} onClick={() => run(() => post(`/workspaces/${ws}/objects/${oid}/properties`, { property: prop, value: grouped ? groups : value, note }), "Property updated").then((r) => { if (r) { onDone(); onClose(); } })}>Save</button>
      </>
    }>
      <Field label="Property">
        <input className="input" list="prop-names" value={prop} onChange={(e) => setProp(e.target.value)} />
        <datalist id="prop-names">{props.map((p) => <option key={p} value={p} />)}</datalist>
      </Field>
      {grouped ? <GroupsInput kind={kind!} rows={groups} onChange={(r) => setRows({ ...rows, [prop]: r })} left={asRows(now[prop]).length < (Array.isArray(now[prop]) ? now[prop].length : 0)} /> : <Field label="New value"><input className="input" value={value} onChange={(e) => setValue(e.target.value)} /></Field>}
      {kind === "area" && <p className="small muted">Paste an area or a line as GeoJSON or WKT, or write the corners of an area as places: 18, 72; 18, 74; 20, 74</p>}
      <Field label="Reason (recorded in the audit log)"><input className="input" value={note} onChange={(e) => setNote(e.target.value)} /></Field>
      <p className="small muted">Your edit is added as a manual assertion. The values from source files stay on record and remain visible in lineage. In a property that holds a list, write ; between the values.</p>
    </Modal>
  );
}

type ETab = "properties" | "time" | "links" | "sources" | "history";
/** Each record has a page of its own, so nothing that was opened or loaded for one is shown or saved for the next. */
export function EntityPage() {
  const { ws = "", oid = "" } = useParams();
  return <OneRecord key={`${ws}/${oid}`} ws={ws} oid={oid} />;
}

function OneRecord({ ws, oid }: { ws: string; oid: string }) {
  const nav = useNavigate();
  const { workspaces } = useSession();
  const own = workspaces.find((w) => w.id === ws);
  const limited = own?.limited ?? false;
  const canEdit = !limited && (own?.role ?? "viewer") !== "viewer";
  const state = useApi<ObjectDetail>(`/workspaces/${ws}/objects/${oid}`, [ws, oid]);
  const time = useApi<Timeline>(`/workspaces/${ws}/objects/${oid}/timeline`, [ws, oid]);
  const periods = time.data?.periods ?? [];
  const [tab, setTab] = useState<ETab>("properties");
  const [editing, setEditing] = useState<string | null | undefined>(undefined);
  const [changing, setChanging] = useState<string | null>(null);  // a group of properties
  const [merging, setMerging] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [action, setAction] = useState<ActionType | null>(null);
  const [choosing, setChoosing] = useState(false);
  const actionTypes = useApi<{ role: string; items: ActionType[] }>(limited || draftOf(ws) ? null : `/workspaces/${ws}/action-types`, [ws]);
  const written = useApi<{ items: CodeFunction[] }>(limited || draftOf(ws) ? null : `/workspaces/${ws}/functions`, [ws]);
  const [asking, setAsking] = useState<string | null>(null);
  const [more, setMore] = useState(false);
  const [linking, setLinking] = useState(false);
  const [linkName, setLinkName] = useState("related to");
  const [origin, setOrigin] = useState<{ id: string; title: string } | null>(null);
  const [openSources, setOpenSources] = useState<string | null>(null);
  const { run, busy } = useAction();

  return (
    <Async state={state}>
      {(d) => {
        const o = d.object;
        const available = (actionTypes.data?.items ?? []).filter((a) => a.starts_from === "object" && a.applies_to.includes(o.type_id) && (a.required_role === "editor" || actionTypes.data?.role === "owner"));
        const askable = (written.data?.items ?? []).filter((f) => canAsk(f) && f.inputs.some((i) => i.object_type_id === o.type_id));
        const conflicts = new Map((o.conflicts ?? []).map((c) => [c.property, c]));
        const propNames = Array.from(new Set([...d.type.properties.map((p) => p.name), ...Object.keys(o.properties ?? {})])).filter((p) => !o.hidden_properties.includes(p));
        const kinds = new Map(d.type.properties.map((p) => [p.name, p.type]));
        const formats = new Map(d.type.properties.map((p) => [p.name, p.format])), place = (p: string) => rank(formats.get(p));
        // One that sources disagree on is never tucked away.
        const away = (p: string) => place(p) === 2 && !conflicts.has(p);
        // Properties that belong together stand where the first of them does.
        const groups = new Map([...groupsOf(d.type.properties)].map(([g, ps]) => [g, ps.filter((p) => propNames.includes(p))]));
        const inGroup = new Map([...groups].flatMap(([g, ps]) => ps.map((p) => [p, g] as const)));
        const blocks = propNames.filter((p) => !inGroup.has(p) || groups.get(inGroup.get(p)!)!.every((x) => propNames.indexOf(x) >= propNames.indexOf(p)))
          .map((p) => ({ group: inGroup.get(p), props: inGroup.has(p) ? groups.get(inGroup.get(p)!)! : [p] }));
        const first = (b: { props: string[] }) => Math.min(...b.props.map(place));
        const last = blocks.filter((b) => b.props.every(away)), listed = blocks.filter((b) => !b.props.every(away)).sort((a, b) => first(a) - first(b));
        return (
          <>
            <PageHead
              title={o.title || o.key || "Object"}
              sub={<span className="row wrap"><TypeChip name={o.type} />{o.key && <span className="mono xs">{o.key_property}: {o.key}</span>}<span className="xs faint">version {o.version}, updated {when(o.updated_at)}</span>{o.stub && <Badge>Referenced by other records but not yet seen in its own source</Badge>}{o.status !== "active" && <Badge tone="warn">{o.status}</Badge>}</span>}
              actions={
                <>
                  <Link className="btn" to={`/w/${ws}/graph?focus=${oid}`}><Network /> In graph</Link>
                  {!limited && <Link className="btn" to={`/w/${ws}/lineage/${oid}`}><GitBranch /> Lineage</Link>}
                  {canEdit && o.status === "active" && available.length > 0 && <button className="btn primary" onClick={() => setChoosing(true)}><Zap /> Actions</button>}
                  {o.status === "active" && askable.length > 0 && <button className="btn" onClick={() => setAsking(oid)}><MessageCircleQuestion /> Ask</button>}
                  {canEdit && o.status === "active" && <button className="btn" onClick={() => setEditing(null)}><Pencil /> Edit property</button>}
                  {canEdit && o.status === "active" && <button className="btn" onClick={() => setLinking(true)}><Link2 /> Link</button>}
                  {canEdit && o.status === "active" && <button className="btn" onClick={() => setMerging(true)}><GitMerge /> Merge</button>}
                  {canEdit && o.status === "active" && <button className="btn" onClick={() => setDeleting(true)}><Trash2 /> Delete</button>}
                </>
              }
            />
            {o.status === "retired" && (
              <div className="note-box" style={{ marginBottom: 16 }}>No current file holds this object any more. Its history is below, and it returns if a new file mentions it.</div>
            )}
            {o.status === "deleted" && (
              <div className="note-box" style={{ marginBottom: 16 }}>Someone deleted this. Files that hold it do not bring it back. {canEdit ? "To bring it back, undo the deletion under History and undo." : "An editor can undo that."}</div>
            )}
            {asking === oid && askable.length > 0 && <AskFunction key={oid} ws={ws} functions={askable} about={{ id: oid, title: o.title, type_id: o.type_id }} onClose={() => setAsking(null)} />}
            {deleting && <Modal title={`Delete ${o.title}?`} onClose={() => setDeleting(false)} footer={<><button className="btn" onClick={() => setDeleting(false)}>Cancel</button>
              <button className="btn primary" disabled={busy} onClick={() => run(() => post(`/workspaces/${ws}/objects/${oid}/delete`), "Deleted. You can undo it under History and undo.").then((r) => { if (r) { setDeleting(false); setTab("history"); state.reload(); } })}>Delete</button></>}><DeleteNote /></Modal>}
            {o.merged_into && (
              <div className="note-box" style={{ marginBottom: 16 }}>
                This object was merged into <Link to={`/w/${ws}/objects/${o.merged_into}`}>another object</Link>.
              </div>
            )}
            {o.conflicts?.length > 0 && (
              <div className="note-box" style={{ marginBottom: 16 }}>
                Sources disagree on {o.conflicts.map((c) => c.property).join(", ")}.{!limited && <> <Link to={`/w/${ws}/reviews`}>Resolve in the review queue</Link>.</>}
              </div>
            )}
            <Tabs label="Object sections" value={tab} onChange={setTab} tabs={[
              { id: "properties", label: "Properties" },
              ...(periods.length ? [{ id: "time" as const, label: `Over time (${periods.length})` }] : []),
              { id: "links", label: `Links (${d.links.length})` },
              { id: "sources", label: `Source files (${d.source_files.length})` },
              ...(limited ? [] : [{ id: "history" as const, label: "History and undo" }]),
            ]} />
            {tab === "properties" && (
              <div className="panel">
                {o.hidden_properties.length > 0 && (
                  <p className="small muted" style={{ padding: "10px 14px 0" }}>Hidden from you: {o.hidden_properties.join(", ")}. A workspace owner can change this. If there is a key at the top of the page, a reason may open it.</p>
                )}
                {propNames.length === 0 ? <Empty title="No properties" /> : [...listed, ...(more ? last : [])].map((b) => <Fragment key={b.group ?? b.props[0]}>
                  {b.group && <div className="prop-row prop-group" data-testid="prop-group"><span className="prop-name">{b.group}</span>
                    <span className="row between"><span className="small muted">{b.props.map((p) => o.properties?.[p]).filter((v) => v !== null && v !== undefined && v !== "").map(show).join(", ") || "–"}</span>
                      {canEdit && o.status === "active" && <button className="btn sm ghost icon" aria-label={`Edit ${b.group}`} onClick={() => setChanging(b.group!)}><Pencil size={13} /></button>}</span></div>}
                  {b.props.map((p) => {
                  const srcs = d.property_sources[p] ?? [];
                  const active = srcs.filter((s) => s.active);
                  const conflict = conflicts.get(p);
                  return (
                    <div key={p} className={`prop-row ${conflict ? "conflict" : ""} ${b.group ? "in-group" : ""}`} data-testid="prop-row">
                      <div className="prop-name">
                        {p}
                        {p === o.key_property && <> <Badge>key</Badge></>}
                      </div>
                      <div className="stack tight">
                        <div className="row between wrap">
                          <span className="prop-val">{holdsFiles(kinds.get(p)) && filesOf(o.properties?.[p]).length > 0 ? <span className="attached-all">{entriesOf(o.properties[p]).map((x, i) => { const f = fileOf(x); return f ? <AttachedHere key={f.id} ws={ws} oid={oid} {...f} /> : <span key={i}>{show(x)}</span>; })}</span> : isGroups(kinds.get(p)) ? <GroupsTable value={o.properties?.[p]} kind={kinds.get(p)!} /> : <Value v={o.properties?.[p]} f={formats.get(p)} />}
                            {kinds.get(p) === "area" && shapeOf(String(o.properties?.[p] ?? "")) && <span className="area-here"><PlaceMap marks={[{ at: String(o.properties[p]), count: 1 }]} /></span>}</span>
                          <span className="row">
                            {srcs.length > 0 && (
                              <button className="btn sm ghost" onClick={() => setOpenSources(openSources === p ? null : p)} aria-expanded={openSources === p}>
                                {active.length} source{active.length === 1 ? "" : "s"}
                              </button>
                            )}
                            {canEdit && <button className="btn sm ghost icon" aria-label={`Edit ${p}`} onClick={() => setEditing(p)}><Pencil size={13} /></button>}
                          </span>
                        </div>
                        {conflict && (
                          <div className="stack tight">
                            {conflict.values.map((v, i) => (
                              <div key={i} className="row wrap small">
                                <span style={{ fontWeight: 500 }}>{show(v.value)}</span>
                                {v.sources.map((s) => <SourceChip key={s.assertion_id} filename={s.filename} location={s.location} />)}
                              </div>
                            ))}
                          </div>
                        )}
                        {b.group && (o.properties?.[p] ?? null) === null && active.some((s) => s.value !== null) && <span className="xs muted">{show(active.find((s) => s.value !== null)!.value)} does not go with the latest {b.group}, so it is left out</span>}
                        {!conflict && active.length > 0 && openSources !== p && (
                          <div className="row wrap">{active.slice(0, 2).map((s, i) => <SourceChip key={i} filename={s.filename ?? "manual edit"} location={s.location} />)}</div>
                        )}
                        {openSources === p && (
                          <table className="data" style={{ marginTop: 4 }}>
                            <thead><tr><th>Value</th><th>From</th><th>Column</th><th>Transform</th><th>State</th><th>When</th></tr></thead>
                            <tbody>
                              {srcs.map((s, i) => (
                                <tr key={i}>
                                  <td>{show(s.value)}</td>
                                  <td>{s.filename ? <SourceChip filename={s.filename} location={s.location} /> : <span className="small">manual or review</span>}{s.combined && s.active && s.record_id && !limited && <button className="btn sm ghost" onClick={() => setOrigin({ id: s.record_id!, title: `this row of ${s.filename}` })}>Made from</button>}</td>
                                  <td className="mono xs">{s.column ?? "–"}</td>
                                  <td className="mono xs">{s.transform ?? "–"}</td>
                                  <td>{s.active ? <Badge tone="ok">active</Badge> : <Badge>history</Badge>}</td>
                                  <td className="nowrap xs muted">{stamp(s.asserted_at)}</td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        )}
                      </div>
                    </div>
                  );
                  })}
                </Fragment>)}
                {last.length > 0 && <div className="prop-row"><button className="btn sm ghost" aria-expanded={more} onClick={() => setMore(!more)}>{more ? "Fewer" : `More (${last.flatMap((b) => b.props).length})`}</button></div>}
                {d.calculated.map((c) => (
                  <div key={c.name} className="prop-row" data-testid="calculated-row">
                    <div className="prop-name">{c.name} <Badge>formula</Badge></div>
                    <div className="stack tight">{isSeries(c.value) ? <SeriesLine name={c.name} of={c.value} /> : <span className="prop-val">{show(c.value)}</span>}<span className="mono xs muted">{c.formula}</span>{c.linked.length > 0 && <span className="xs muted">Read {c.linked.map((l) => `${num(l.records)} linked ${l.type} ${l.records === 1 ? "record" : "records"}`).join(" and ")}</span>}</div>
                  </div>
                ))}
              </div>
            )}
            {origin && <OriginsModal ws={ws} record={origin} onClose={() => setOrigin(null)} />}
            {tab === "time" && <OverTime ws={ws} oid={oid} periods={periods} today={time.data?.today ?? ""} past={!limited} />}
            {tab === "links" && (
              <div className="stack"><DetailedOnObject ws={ws} items={d.detailed_links} />
              <div className="panel">
                {d.links.length === 0 ? <Empty title="No links" /> : (
                  <div className="table-wrap"><table className="data">
                    <thead><tr><th>Direction</th><th>Relationship</th><th>Other object</th><th>Type</th><th>Via</th><th className="num">Evidence</th>{canEdit && <th />}</tr></thead>
                    <tbody>
                      {d.links.map((l) => (
                        <tr key={l.id} className="clickable" onClick={() => nav(`/w/${ws}/objects/${l.other.id}`)}>
                          <td className="muted small">{l.direction === "out" ? "outgoing" : "incoming"}</td>
                          <td>{l.link_type}</td>
                          <td><Link to={`/w/${ws}/objects/${l.other.id}`} onClick={(e) => e.stopPropagation()}>{l.other.title}</Link></td>
                          <td><TypeChip name={l.other.type} /></td>
                          <td className="mono xs">{l.via ?? "–"}</td>
                          <td className="num">{l.evidence?.length ?? 0}</td>
                          {canEdit && <td><button className="btn sm ghost icon" aria-label={`Remove the link to ${l.other.title}`} title="Remove this link" disabled={busy} onClick={(e) => { e.stopPropagation(); run(() => post(`/workspaces/${ws}/links/${l.id}/remove`), "Link removed. You can undo it under History and undo.").then((r) => { if (r) state.reload(); }); }}><X size={13} /></button></td>}
                        </tr>
                      ))}
                    </tbody>
                  </table></div>
                )}
              </div></div>
            )}
            {tab === "sources" && (
              <div className="panel">
                {d.source_files.length === 0 ? <Empty title="No source files"><p>This object has only manual or referenced values.</p></Empty> : (
                  <table className="data">
                    <thead><tr><th>File</th><th>Format</th><th className="num">Active assertions</th><th>Status</th><th>Uploaded</th></tr></thead>
                    <tbody>
                      {d.source_files.map((f) => (
                        <tr key={f.id}>
                          <td>{limited ? f.filename : <Link to={`/w/${ws}/datasets?file=${f.id}`}>{f.filename}</Link>}</td>
                          <td className="mono xs">{f.format}</td>
                          <td className="num">{f.assertions}</td>
                          <td><Badge>{f.status.toLowerCase()}</Badge></td>
                          <td className="nowrap muted">{stamp(f.created_at)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </div>
            )}
            {tab === "history" && (
              <div className="stack">
              <div className="panel"><div className="panel-head"><h2>Actions and edits</h2></div><RunHistory ws={ws} oid={oid} canEdit={canEdit} onChanged={state.reload} tick={o.version} /></div>
              <div className="grid-2">
                <div className="panel">
                  <div className="panel-head"><h2>Versions</h2></div>
                  {d.versions.length === 0 ? <Empty title="No versions" /> : (
                    <table className="data">
                      <thead><tr><th>Version</th><th>Reason</th><th>Changed</th><th>When</th></tr></thead>
                      <tbody>
                        {[...d.versions].reverse().map((v) => (
                          <tr key={v.version}>
                            <td>v{v.version}</td>
                            <td className="small">{v.reason ?? "–"}</td>
                            <td className="small mono xs">{Array.isArray(v.changed) ? v.changed.join(", ") : v.changed ? Object.keys(v.changed).join(", ") : "–"}</td>
                            <td className="nowrap muted xs">{stamp(v.created_at)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  )}
                </div>
                <div className="panel">
                  <div className="panel-head"><h2>Merges</h2></div>
                  {[...d.merged_from, ...d.merges].length === 0 ? <Empty title="No merges involve this object" /> : (
                    <table className="data">
                      <thead><tr><th>Merge</th><th>By</th><th>When</th><th /></tr></thead>
                      <tbody>
                        {[...d.merged_from, ...d.merges].filter((m, i, a) => a.findIndex((x) => x.id === m.id) === i).map((m) => (
                          <tr key={m.id}>
                            <td className="small">{"survivor_id" in m && m.survivor_id !== oid ? <>Merged into <Link to={`/w/${ws}/objects/${m.survivor_id}`}>survivor</Link></> : <>Absorbed <Link to={`/w/${ws}/objects/${m.merged_id}`}>{m.merged_id}</Link></>}{m.undone_at && <> <Badge>undone</Badge></>}</td>
                            <td className="small">{m.actor ?? "–"}</td>
                            <td className="nowrap muted xs">{stamp(m.created_at)}</td>
                            <td>{canEdit && !m.undone_at && <button className="btn sm" disabled={busy} onClick={() => run(() => post(`/workspaces/${ws}/merges/${m.id}/undo`), "Merge undone").then(state.reload)}><Undo2 size={13} /> Undo</button>}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  )}
                </div>
              </div>
              </div>
            )}
            {choosing && (
              <Modal title="Choose an action" onClose={() => setChoosing(false)}>
                <div className="stack tight">{available.map((a) => <button key={a.id} className="btn" style={{ justifyContent: "flex-start" }} onClick={() => { setChoosing(false); setAction(a); }}>{a.title}</button>)}</div>
              </Modal>
            )}
            {action && <RunAction ws={ws} oid={oid} action={action} onDone={state.reload} onClose={() => setAction(null)} />}
            {editing && holdsFiles(kinds.get(editing)) && <EditFile ws={ws} oid={oid} several={kinds.get(editing) !== "file"} property={editing} value={o.properties?.[editing]} onDone={state.reload} onClose={() => setEditing(undefined)} />}
            {editing !== undefined && !holdsFiles(kinds.get(editing ?? "")) && <EditProperty ws={ws} oid={oid} kinds={kinds} now={o.properties ?? {}} props={propNames.filter((p) => !holdsFiles(kinds.get(p)))} initial={editing ?? undefined} onDone={state.reload} onClose={() => setEditing(undefined)} />}
            {changing && groups.has(changing) && <EditTogether ws={ws} oid={oid} name={changing} properties={d.type.properties.filter((p) => !holdsFiles(p.type) && groups.get(changing)!.includes(p.name)).sort((a, b) => a.group!.at - b.group!.at)} values={o.properties ?? {}} onDone={state.reload} onClose={() => setChanging(null)} />}
            {merging && (
              <Modal title={`Merge another ${o.type} into this one`} onClose={() => setMerging(false)}>
                <p className="small muted">The other object's evidence and links move here. You can undo the merge from the history tab.</p>
                <PickObject ws={ws} typeId={o.type_id} exclude={oid} label={`Find a ${o.type}`} onPick={(n) => {
                  run(() => post(`/workspaces/${ws}/objects/${oid}/merge`, { other_id: n.id }), `Merged ${n.title}`).then((r) => { if (r) { setMerging(false); state.reload(); } });
                }} />
              </Modal>
            )}
            {linking && (
              <Modal title="Create a relationship" onClose={() => setLinking(false)}>
                <Field label="Relationship name"><input className="input" value={linkName} onChange={(e) => setLinkName(e.target.value)} /></Field>
                <p className="small muted"><ArrowLeftRight size={12} /> From {o.title} to the object you pick.</p>
                <PickObject ws={ws} exclude={oid} label="Find the target object" onPick={(n) => {
                  run(() => post(`/workspaces/${ws}/links`, { source_id: oid, target_id: n.id, name: linkName }), `Linked to ${n.title}`).then((r) => { if (r) { setLinking(false); state.reload(); } });
                }} />
              </Modal>
            )}
          </>
        );
      }}
    </Async>
  );
}
