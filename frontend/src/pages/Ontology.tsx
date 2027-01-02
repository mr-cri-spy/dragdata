import { DetailedLinksPanel, type DetailedLink } from "../components/detailed";
import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { Check, Eye, Info, Pencil, Plus, X } from "lucide-react";
import { draftOf, patch, post, put } from "../api";
import { PageHead } from "../components/Shell";
import { Async, Badge, Empty, Modal, StatusPill, Tabs, TypeChip, useAction, useApi } from "../components/ui";
import { Place, useFolders, type Folders } from "../components/folders";
import { FormatProperty } from "../components/format";
import { RenameProperty } from "../components/rename";
import { CodeFunctionsPanel } from "../components/code";
import { Formulas, type Formula, type FormulaFunction, type LinkedName } from "../components/formulas";
import { ActionTypesPanel, RunHistory } from "../components/actions";
import { DraftButton } from "../components/drafts";
import { UsageModal } from "../components/impact";
import { SharedPropertiesPanel, type SharedProperty } from "../components/shared";
import { MatchingForm } from "../components/matching";
import { ChooseKey, DeleteLink, DeleteType, FIXED, FindLinks, NewLink, NewType, PropertyForm } from "../components/modelling";
import { InterfacesPanel, type Interface } from "../components/interfaces";
import { GroupForm, groupsOf, type InGroup } from "../components/together";
import { num, stamp } from "../format";
import { useOnEvents, useSession } from "../state";
import type { Format } from "../values";
import { MappingTable, type Mapping } from "./Datasets";
import { exploreLink } from "./Explore";

type Role = "viewer" | "editor" | "owner";
const STYLE = { number: "1,234.5", plain: "1234.5", currency: "money", percent: "percent", ratio: "percent", day: "day", weekday: "day in full", month: "month", ago: "how long ago" };
const SEES: Record<Role, string> = { viewer: "Everyone", editor: "Editors and owners", owner: "Owners only" };

export interface ObjectType {
  id: string; name: string; concept: string; key_property: string | null; title_property: string | null; description: string | null;
  status: string; origin: string; properties: { name: string; type: string; description?: string; declared?: boolean; sources?: string[]; semantic?: string | null; was?: { name: string; until: string }[]; visible_to: Role; labels: string[]; format?: Format; group?: InGroup }[]; version: number; object_count: number; folder_id: string | null; may_change: boolean; formulas: Formula[]; linked: LinkedName[];
}
export interface LinkType { id: string; name: string; source_type_id: string; target_type_id: string; via_property: string | null; target_property: string | null; status: string; rationale: string | null; link_count: number; one_target: boolean; one_source: boolean; most_targets: number; most_sources: number; over_limit: number }
interface OntologyData { object_types: ObjectType[]; interfaces: Interface[]; shared_properties: SharedProperty[]; formula_functions: FormulaFunction[]; detailed_links: DetailedLink[]; link_types: LinkType[]; mappings: Mapping[]; versions: { version: number; change: Record<string, unknown>; actor: string | null; created_at: string }[] }
interface Action { id: string; name: string; required_role: string; allowed: boolean; audit_action: string; rollback: string; times_used: number }

function TypeCard({ t, shared, functions, ws, folders, editor, isOwner, onChanged }: { t: ObjectType; folders: Folders; shared: SharedProperty[]; functions: FormulaFunction[]; ws: string; editor: boolean; isOwner: boolean; onChanged: () => void }) {
  const { run, busy } = useAction();
  const canEdit = t.may_change;
  const [renaming, setRenaming] = useState(false);
  const [name, setName] = useState(t.name);
  const [property, setProperty] = useState<string | null>(null);
  const [showing, setShowing] = useState<ObjectType["properties"][number] | null>(null);
  const [describing, setDescribing] = useState<ObjectType["properties"][number] | "new" | null>(null);
  const [matching, setMatching] = useState(false);
  const [grouping, setGrouping] = useState<string | null>(null);  // the name of a group, or nothing for a new one
  const groups = groupsOf(t.properties);
  const own = canEdit && t.status !== "rejected" && !FIXED.includes(t.origin);
  const sharedAs = (name: string) => shared.find((s) => s.name === name && s.used_by.includes(t.id));
  const [asking, setAsking] = useState<"usage" | "reject" | null>(null);
  const save = (body: Record<string, unknown>, ok: string) => run(() => patch(`/workspaces/${ws}/ontology/types/${t.id}`, body), ok).then(onChanged);
  return (
    <section className="panel" aria-label={`Object type ${t.name}`} data-testid="object-type">
      <div className="panel-head">
        <div className="row wrap">
          {renaming ? (
            <form className="row" onSubmit={(e) => { e.preventDefault(); save({ name }, "Type renamed").then(() => setRenaming(false)); }}>
              <input className="input" value={name} onChange={(e) => setName(e.target.value)} aria-label="Type name" />
              <button className="btn sm primary" disabled={busy || !name.trim()}>Save</button>
              <button type="button" className="btn sm" onClick={() => setRenaming(false)}>Cancel</button>
            </form>
          ) : (
            <>
              <h3><TypeChip name={t.name} /></h3>
              <StatusPill state={t.status} />
              <span className="xs faint">v{t.version}, {t.origin}</span>
            </>
          )}
        </div>
        <span className="row small nowrap"><Link to={exploreLink(ws, { steps: [{ object_type_id: t.id, conditions: [] }] })}>Explore</Link><Link to={`/w/${ws}/graph?types=${t.id}`}>{num(t.object_count)} objects</Link></span>
      </div>
      <div className="panel-body stack tight">
        {t.description && <p className="small muted">{t.description}</p>}
        <div className="small"><Place name={t.name} at={t.folder_id} folders={folders} canEdit={editor} fixed={!!draftOf(ws)} onMove={(to) => run(() => post(`/workspaces/${ws}/folders/types`, { object_type_id: t.id, folder_id: to }), `${t.name} moved`).then(() => { folders.reload(); onChanged(); })} /></div>
        <dl className="kv">
          <dt>Identity key</dt><dd>{own ? <ChooseKey type={t} onChanged={onChanged} /> : <span className="mono xs">{t.key_property ?? "none (matched by title)"}</span>}</dd>
          <dt>Title property</dt>
          <dd>
            {canEdit ? (
              <select className="input" style={{ height: 26 }} value={t.title_property ?? ""} onChange={(e) => save({ title_property: e.target.value }, "Title property changed")} aria-label={`Title property for ${t.name}`}>
                {!t.title_property && <option value="">Not set</option>}
                {t.properties.map((p) => <option key={p.name} value={p.name}>{p.name}</option>)}
              </select>
            ) : <span className="mono xs">{t.title_property ?? "–"}</span>}
          </dd>
        </dl>
        <div className="table-wrap" style={{ border: "1px solid var(--line)", borderRadius: 4, maxHeight: 220 }}>
          <table className="data">
            <thead><tr><th>Property</th><th>Type</th><th>From columns</th><th>Who sees it</th></tr></thead>
            <tbody>
              {t.properties.map((p) => (
                <tr key={p.name}>
                  <td>
                    <span className="nowrap">{p.name}{canEdit && !sharedAs(p.name) && !FIXED.includes(t.origin) && <button className="btn sm ghost icon" aria-label={`Rename ${p.name}`} title="Rename" onClick={() => setProperty(p.name)}><Pencil size={12} /></button>}{canEdit && <button className="btn sm ghost icon" aria-label={`How ${p.name} is shown`} title="How it is shown" onClick={() => setShowing(p)}><Eye size={12} /></button>}{own && !sharedAs(p.name) && <button className="btn sm ghost icon" aria-label={`What ${p.name} is`} title="Kind and meaning" onClick={() => setDescribing(p)}><Info size={12} /></button>}</span>
                    {p.description && <div className="xs muted">{p.description}</div>}
                    {!!p.semantic?.length && <> <Badge tone="prov">{([] as string[]).concat(p.semantic).map((x) => x.replace("holds:", "")).join(", ")}</Badge></>}
                    {sharedAs(p.name) && <span title={sharedAs(p.name)?.description || "Changed under Shared properties, for every type that has it"}> <Badge tone="info">shared</Badge></span>}
                    {p.group && <span title={`Belongs together with ${groups.get(p.group.name)!.filter((x) => x !== p.name).join(", ")}`}> <Badge>{p.group.name}</Badge></span>}
                    {!!p.was?.length && <div className="xs muted">was {p.was[p.was.length - 1].name}</div>}
                  </td>
                  <td className="mono xs muted">{p.type}{p.format?.style && <div>{p.format.currency ?? (p.format.unit || STYLE[p.format.style])}</div>}{p.format?.colors && <div>coloured</div>}</td>
                  <td className="mono xs muted truncate" style={{ maxWidth: 180 }}>{(p.sources ?? []).join(", ") || "–"}</td>
                  <td>
                    {isOwner && ![t.key_property, t.title_property, "name"].includes(p.name) ? (
                      <select className="input" style={{ height: 26 }} value={p.visible_to} disabled={busy} aria-label={`Who sees ${p.name}`}
                        onChange={(e) => run(() => put(`/workspaces/${ws}/ontology/types/${t.id}/visibility`, { property: p.name, visible_to: e.target.value }), `${p.name}: ${SEES[e.target.value as Role].toLowerCase()}`).then(onChanged)}>
                        {(Object.keys(SEES) as Role[]).map((r) => <option key={r} value={r}>{SEES[r]}</option>)}
                      </select>
                    ) : <span className="xs muted">{SEES[p.visible_to]}</span>}
                    {p.labels.map((l) => <span key={l} title="Only owners and people who hold this label see it"> <Badge tone="warn">{l}</Badge></span>)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {own && <div className="row wrap"><button className="btn sm ghost" onClick={() => setDescribing("new")}><Plus size={13} /> Property</button>
          <button className="btn sm ghost" title="Properties that belong together, such as an address" onClick={() => setGrouping("")}><Plus size={13} /> Group</button>
          {[...groups.keys()].map((g) => <button key={g} className="btn sm ghost" aria-label={`Change the group ${g}`} onClick={() => setGrouping(g)}><Pencil size={12} /> {g}</button>)}</div>}
        {t.object_count === 0 && t.origin === "by hand" && <p className="xs muted">No records yet. Upload a file about it, or make an action that adds one.</p>}
        {t.properties.some((p) => p.visible_to !== "viewer" || p.labels.length > 0) && (
          <p className="xs muted">Agents, AI services and webhooks never receive a limited property. For text inside an uploaded document, put a security label on the file.</p>
        )}
        <Formulas type={t} functions={functions} canEdit={canEdit && t.status !== "rejected"} onChanged={onChanged} />
        {!renaming && (
          <div className="row wrap">
            <button className="btn sm" onClick={() => setAsking("usage")}>What uses this</button>
            {isOwner && t.status !== "rejected" && t.key_property !== "filename" && <button className="btn sm" onClick={() => setMatching(true)}>Finding duplicates</button>}
            {canEdit && t.status !== "approved" && <button className="btn sm" disabled={busy} onClick={() => save({ status: "approved" }, `${t.name} approved`)}><Check size={13} /> Approve</button>}
            {canEdit && t.status !== "rejected" && <button className="btn sm" disabled={busy} onClick={() => setAsking("reject")}><X size={13} /> Reject</button>}
            {canEdit && <button className="btn sm ghost" onClick={() => { setName(t.name); setRenaming(true); }}><Pencil size={13} /> Rename</button>}
            {own && t.object_count === 0 && t.origin === "by hand" && <DeleteType type={t} onDeleted={onChanged} />}
          </div>
        )}
        {property && <RenameProperty type={t} property={property} onClose={() => setProperty(null)} onRenamed={onChanged} />}
        {describing && <PropertyForm type={t} property={describing === "new" ? undefined : describing} onClose={() => setDescribing(null)} onSaved={() => { setDescribing(null); onChanged(); }} />}
        {grouping !== null && <GroupForm type={t} name={grouping || undefined} onClose={() => setGrouping(null)} onSaved={() => { setGrouping(null); onChanged(); }} onRefused={onChanged} />}
        {showing && <FormatProperty type={t} property={showing} shared={!!sharedAs(showing.name)} onClose={() => setShowing(null)} onSaved={onChanged} />}
        {matching && <MatchingForm type={t} onClose={() => setMatching(false)} />}
        {asking && <UsageModal type={t} onClose={() => setAsking(null)} onReject={asking === "reject" ? () => save({ status: "rejected" }, `${t.name} rejected`) : undefined} />}
      </div>
    </section>
  );
}

interface Over { total: number; items: { side: string; id: string; title: string; count: number; linked: { id: string; title: string }[] }[] }

/** The records that have more links than the limit allows. */
function OverLimit({ ws, link, onClose }: { ws: string; link: LinkType; onClose: () => void }) {
  const state = useApi<Over>(`/workspaces/${ws}/ontology/links/${link.id}/over`, [ws, link.id]);
  return (
    <Modal title={`Too many “${link.name}” links`} onClose={onClose} footer={<button className="btn" onClick={onClose}>Close</button>}>
      <Async state={state}>
        {(d) => d.items.length === 0 ? <p className="small">Every record keeps to the limit.</p> : (
          <div className="stack tight">
            <p className="small">Each of these should have one link and has more. Either a file is wrong, two records are the same thing, or the limit does not fit your data.</p>
            <div className="table-wrap"><table className="data">
              <thead><tr><th>Record</th><th className="num">Links</th><th>Linked to</th></tr></thead>
              <tbody>{d.items.map((r) => (
                <tr key={r.side + r.id}>
                  <td style={{ fontWeight: 500 }}><Link to={`/w/${ws}/objects/${r.id}`}>{r.title}</Link></td>
                  <td className="num">{num(r.count)}</td>
                  <td className="small">{r.linked.map((x, i) => <span key={x.id}>{i > 0 && ", "}<Link to={`/w/${ws}/objects/${x.id}`}>{x.title}</Link></span>)}{r.count > r.linked.length && ` and ${num(r.count - r.linked.length)} more`}</td>
                </tr>
              ))}</tbody>
            </table></div>
            {d.total > d.items.length && <p className="xs muted">Showing {num(d.items.length)} of {num(d.total)}.</p>}
          </div>
        )}
      </Async>
    </Modal>
  );
}

function LinkLimit({ ws, link, source, target, canEdit, onChanged }: { ws: string; link: LinkType; source: string; target: string; canEdit: boolean; onChanged: () => void }) {
  const { run, busy } = useAction();
  const [showing, setShowing] = useState(false);
  const words: Record<string, string> = {
    none: "Any number", one_target: `One ${target} for each ${source}`, one_source: `One ${source} for each ${target}`, both: "One to one",
  };
  const now = link.one_target && link.one_source ? "both" : link.one_target ? "one_target" : link.one_source ? "one_source" : "none";
  const fits = link.link_count === 0 || now !== "none" ? null : link.most_targets === 1 && link.most_sources === 1 ? "both" : link.most_targets === 1 ? "one_target" : link.most_sources === 1 ? "one_source" : null;
  return (
    <>
      {canEdit && link.status !== "rejected" ? (
        <select className="input" style={{ height: 26 }} value={now} disabled={busy} aria-label={`How many ${link.name} links`}
          onChange={(e) => { const v = e.target.value; run(() => put(`/workspaces/${ws}/ontology/links/${link.id}/limit`, { one_target: v === "one_target" || v === "both", one_source: v === "one_source" || v === "both" }), "Limit saved").then(onChanged); }}>
          {Object.entries(words).map(([k, w]) => <option key={k} value={k}>{w}</option>)}
        </select>
      ) : <span className="small">{words[now]}</span>}
      {fits && <div className="xs muted">So far: {words[fits].charAt(0).toLowerCase() + words[fits].slice(1)}</div>}
      {link.over_limit > 0 && <div><button className="btn sm ghost" onClick={() => setShowing(true)}><Badge tone="warn">{num(link.over_limit)} over the limit</Badge></button></div>}
      {showing && <OverLimit ws={ws} link={link} onClose={() => setShowing(false)} />}
    </>
  );
}

type OTab = "types" | "functions" | "interfaces" | "shared" | "links" | "mappings" | "versions" | "actions";
export function Ontology() {
  const { ws = "" } = useParams();
  const { workspaces } = useSession();
  const own = workspaces.find((w) => w.id === ws), role = own?.role ?? "viewer";
  const canEdit = role !== "viewer";
  const folders = useFolders(ws, own?.limited), adds = canEdit || folders.items.some((f) => f.may_change); // the team of a folder adds types to it
  const state = useApi<OntologyData>(`/workspaces/${ws}/ontology`, [ws]);
  const actions = useApi<{ role: string; items: Action[] }>(`/workspaces/${ws}/actions`, [ws]);
  useOnEvents(state.reload, 1500);
  const [tab, setTab] = useState<OTab>("types");
  const [adding, setAdding] = useState<"type" | "link" | null>(null);
  const added = () => { setAdding(null); state.reload(); };

  return (
    <>
      <PageHead title="Ontology" sub="Object types, link types and field mappings that DataGram proposed from your data or that you wrote down. Approve, correct or reject them; every change is versioned."
        actions={canEdit && <DraftButton ws={ws} />} />
      <Async state={state}>
        {(d) => {
          const mine = new Set(d.object_types.filter((t) => t.may_change).map((t) => t.id));
          const names = new Map(d.object_types.map((t) => [t.id, t.name]));
          return (
            <>
              <Tabs label="Ontology sections" value={tab} onChange={setTab} tabs={[
                { id: "types", label: `Object types (${d.object_types.length})` },
                { id: "interfaces", label: `Interfaces (${d.interfaces.length})` },
                { id: "shared", label: `Shared properties (${d.shared_properties.length})` },
                { id: "links", label: `Link types (${d.link_types.length})` },
                { id: "mappings", label: `Mappings (${d.mappings.length})` },
                { id: "functions", label: "Functions" },
                { id: "versions", label: "Version history" },
                { id: "actions", label: "Actions" },
              ]} />
              {adding === "type" && <NewType folders={folders} loose={canEdit} onClose={() => setAdding(null)} onSaved={added} />}
              {adding === "link" && <NewLink types={d.object_types} onClose={() => setAdding(null)} onSaved={added} />}
              {adds && tab === "types" && <div className="row" style={{ justifyContent: "flex-end", marginBottom: 12 }}><button className="btn primary" onClick={() => setAdding("type")}><Plus size={14} /> New object type</button></div>}
              {canEdit && tab === "links" && d.object_types.length > 0 && <div className="row" style={{ justifyContent: "flex-end", marginBottom: 12 }}><button className="btn primary" onClick={() => setAdding("link")}><Plus size={14} /> New link</button></div>}
              {tab === "types" && (d.object_types.length === 0 ? <div className="panel"><Empty title="No object types yet"><p>Upload files and DataGram will propose types from their columns. Or write the first one down yourself.</p></Empty></div> : (
                <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(360px, 1fr))", gap: 16 }}>
                  {d.object_types.map((t) => <TypeCard key={t.id} t={t} shared={d.shared_properties} functions={d.formula_functions} ws={ws} folders={folders} editor={canEdit} isOwner={role === "owner"} onChanged={state.reload} />)}
                </div>
              ))}
              {tab === "interfaces" && <InterfacesPanel ws={ws} items={d.interfaces} types={d.object_types} links={d.link_types} canEdit={canEdit} onChanged={state.reload} />}
              {tab === "shared" && <SharedPropertiesPanel ws={ws} items={d.shared_properties} types={d.object_types} canEdit={canEdit} onChanged={state.reload} />}
              {tab === "links" && (
                <div className="stack">{canEdit && d.object_types.length > 0 && <FindLinks ws={ws} onAdded={state.reload} />}<div className="panel">
                  {d.link_types.length === 0 ? <Empty title="No link types yet" /> : (
                    <div className="table-wrap"><table className="data">
                      <thead><tr><th>Link</th><th>From</th><th>To</th><th>Via</th><th className="num">Links</th><th>How many</th><th>Why</th><th>Status</th></tr></thead>
                      <tbody>
                        {d.link_types.map((l) => (
                          <tr key={l.id}>
                            <td style={{ fontWeight: 500 }}>{l.name}</td>
                            <td><TypeChip name={names.get(l.source_type_id)} /></td>
                            <td><TypeChip name={names.get(l.target_type_id)} /></td>
                            <td className="mono xs">{l.via_property?.startsWith("manual:") ? "by hand" : l.via_property?.replace(/^(column|values):/, "") ?? "–"}{l.target_property && ` = ${l.target_property}`}</td>
                            <td className="num">{num(l.link_count)}</td>
                            <td><LinkLimit ws={ws} link={l} source={names.get(l.source_type_id) ?? "record"} target={names.get(l.target_type_id) ?? "record"} canEdit={mine.has(l.source_type_id) && mine.has(l.target_type_id)} onChanged={state.reload} /></td>
                            <td className="small" style={{ maxWidth: 380 }}>{l.rationale ?? "–"}</td>
                            <td><span className="row nowrap"><StatusPill state={l.status} />{mine.has(l.source_type_id) && mine.has(l.target_type_id) && (l.link_count === 0 ? /^(manual|column|values):/ : /^values:/).test(l.via_property ?? "") && <DeleteLink link={l} onDeleted={state.reload} />}</span></td>
                          </tr>
                        ))}
                      </tbody>
                    </table></div>
                  )}
                </div>
                <DetailedLinksPanel ws={ws} items={d.detailed_links} types={d.object_types} links={d.link_types} canEdit={canEdit} isOwner={role === "owner"} onChanged={state.reload} /></div>
              )}
              {tab === "mappings" && <div className="panel"><MappingTable mappings={d.mappings} ws={ws} onChanged={state.reload} showDataset /></div>}
              {tab === "functions" && <CodeFunctionsPanel ws={ws} isOwner={role === "owner"} onChanged={state.reload} />}
              {tab === "versions" && (
                <div className="panel">
                  {d.versions.length === 0 ? <Empty title="No ontology changes recorded" /> : (
                    <div className="table-wrap"><table className="data">
                      <thead><tr><th>Version</th><th>Change</th><th>By</th><th>When</th></tr></thead>
                      <tbody>
                        {d.versions.map((v) => (
                          <tr key={v.version}>
                            <td className="nowrap">v{v.version}</td>
                            <td className="small">
                              <span className="mono xs">{String(v.change.op ?? "change")}</span>{" "}
                              {String(v.change.type ?? v.change.name ?? v.change.column ?? "")}
                              <details className="more"><summary>Details</summary><pre>{JSON.stringify(v.change, null, 2)}</pre></details>
                            </td>
                            <td className="small">{v.actor ?? "pipeline"}</td>
                            <td className="nowrap muted">{stamp(v.created_at)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table></div>
                  )}
                </div>
              )}
              {tab === "actions" && (
                <div className="stack">
                <ActionTypesPanel ws={ws} folders={folders} links={d.link_types} interfaces={d.interfaces} types={d.object_types.filter((t) => t.status !== "rejected")} onChanged={state.reload} />
                <div className="panel"><div className="panel-head"><h2>Recent changes</h2></div><RunHistory ws={ws} canEdit={canEdit} tick={d} /></div>
                <div className="panel">
                  <Async state={actions}>
                    {(a) => (
                      <>
                        <div className="panel-head"><span className="small muted">Built-in actions, with who may take them and how to undo them. Your role: <Badge>{a.role}</Badge></span></div>
                        <div className="table-wrap"><table className="data">
                          <thead><tr><th>Action</th><th>Needs role</th><th>You can</th><th>Audit record</th><th>Rollback</th><th className="num">Used</th></tr></thead>
                          <tbody>
                            {a.items.map((x) => (
                              <tr key={x.id}>
                                <td style={{ fontWeight: 500 }}>{x.name}</td>
                                <td><Badge>{x.required_role}</Badge></td>
                                <td>{x.allowed ? <Badge tone="ok">Yes</Badge> : <Badge>No</Badge>}</td>
                                <td className="mono xs">{x.audit_action}</td>
                                <td className="small">{x.rollback}</td>
                                <td className="num">{x.times_used}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table></div>
                      </>
                    )}
                  </Async>
                </div>
                </div>
              )}
            </>
          );
        }}
      </Async>
    </>
  );
}
