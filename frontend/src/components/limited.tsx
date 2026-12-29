import { useState } from "react";
import { Link, NavLink, useLocation, useNavigate, useSearchParams } from "react-router-dom";
import { Moon, Sun } from "lucide-react";
import { del, put, type NodeView } from "../api";
import { num, show } from "../format";
import { Admin } from "../pages/Admin";
import { Dashboards } from "../pages/Dashboards";
import { EntityPage } from "../pages/Entity";
import { Explore } from "../pages/Explore";
import { GraphPage } from "../pages/Graph";
import { useSession } from "../state";
import { Value, type Format } from "../values";
import { Mark } from "./Mark";
import { PasswordButton } from "./password";
import { Reasons } from "./reasons";
import { Working } from "./working";
import { PageHead, useTheme } from "./Shell";
import { Async, Empty, Field, Modal, TypeChip, useAction, useApi } from "./ui";

/** ``hidden`` when a label keeps the owner who looks from the values. */
export interface Sees { object_type_id: string; property: string | null; values: string[]; hidden?: boolean }

// ====================================================================== what a limited member gets
/** A limited member has their records and nothing else, so they get their own small frame. Its pages show only those too.
 * Someone whom a label keeps from a kind of record gets it as well, and an owner then still has Administration. */
export function LimitedArea({ ws }: { ws: string }) {
  const { user, workspaces, logout } = useSession();
  const [theme, toggle] = useTheme();
  const nav = useNavigate();
  const owner = workspaces.find((w) => w.id === ws)?.role === "owner";
  const boards = useApi<{ items: unknown[] }>(`/workspaces/${ws}/dashboards`, [ws]);
  const at = useLocation().pathname, on = (page: string) => at.startsWith(`/w/${ws}/${page}`);
  return (
    <div style={{ minHeight: "100%" }}>
      <header className="topbar">
        <Mark />
        {workspaces.length > 1 ? (
          <select className="input" style={{ maxWidth: 220 }} value={ws} aria-label="Workspace" onChange={(e) => nav(`/w/${e.target.value}/overview`)}>
            {workspaces.map((w) => <option key={w.id} value={w.id}>{w.name}</option>)}
          </select>
        ) : <strong className="truncate">{workspaces[0]?.name}</strong>}
        <nav className="row" aria-label="Pages">{([["overview", "Records"], ["explore", "Explore"], ["graph", "Graph"], ...(boards.data?.items.length ? [["dashboards", "Dashboards"]] as const : []), ...(owner ? [["admin", "Administration"]] as const : [])] as const).map(([page, title]) => <NavLink key={page} to={`/w/${ws}/${page}`} className={({ isActive }) => `btn sm${isActive ? "" : " ghost"}`}>{title}</NavLink>)}</nav>
        <span className="grow" />
        <span className="small muted truncate hide-sm">{user.email}</span>
        <Working key={`work-${ws}`} ws={ws} />
        <Reasons key={ws} ws={ws} />
        <button className="btn icon ghost" onClick={toggle} aria-label="Toggle theme">{theme === "dark" ? <Sun size={17} /> : <Moon size={17} />}</button>
        <PasswordButton className="btn sm" />
        <button className="btn sm" onClick={logout}>Sign out</button>
      </header>
      <main className="content" id="main" style={{ maxWidth: on("explore") || on("graph") || on("admin") || on("dashboards") ? 1400 : 1080, margin: "0 auto" }}>
        {on("admin") && owner ? <Admin /> : on("explore") ? <Explore /> : on("graph") ? <GraphPage /> : on("dashboards") ? <Dashboards /> : on("objects/") ? <><p className="small"><Link to={`/w/${ws}/overview`}>All your records</Link></p><EntityPage /></> : <Records ws={ws} />}
      </main>
    </div>
  );
}

interface Part { group: string | null; value: number | string | null }
interface Given { name: string; title: string; kind: "metric" | "rule"; percent: boolean; group_every?: string | null; format?: Format; problem: string | null; result: { value: number | string | null; objects_used: number; warning: string | null; groups?: Part[]; columns?: Part[]; columns_hidden?: number; cells?: (number | string | null)[][]; objects: NodeView[] } | null }
const amount = (v: number | string | null, percent: boolean) => v === null ? "–" : typeof v !== "number" && !(percent && Number.isFinite(Number(v))) ? v : percent ? `${(Number(v) * 100).toLocaleString(undefined, { maximumFractionDigits: 2 })}%` : v.toLocaleString(undefined, { maximumFractionDigits: 2 });

/** The metrics and rules an owner chose, over this member's records only. */
function Numbers({ ws }: { ws: string }) {
  const state = useApi<{ items: Given[] }>(`/workspaces/${ws}/measures`, [ws]);
  if (state.error) return <div className="note-box" style={{ marginBottom: 16 }}>Your numbers could not be loaded: {state.error}</div>;
  if (!state.data?.items.length) return null;
  return (
    <section className="panel" aria-label="Your numbers" style={{ marginBottom: 16 }}>
      <div className="panel-head"><h2>Your numbers</h2></div>
      <div className="panel-body stack">
        {state.data.items.map((m) => (
          <details key={m.name}>
            <summary style={{ cursor: "pointer" }}>{m.title}: <strong>{m.result ? <Value v={m.result.value} f={m.format} plain={() => amount(m.result!.value, m.percent)} /> : "–"}</strong></summary>
            <div className="stack tight small" style={{ padding: "8px 0 0 18px" }}>
              {m.problem && <span className="muted">{m.problem}.</span>}
              {m.result?.warning && <span className="muted">{m.result.warning}.</span>}
              {m.result?.groups && <div className="table-wrap"><table className="data">{m.result.columns && <thead><tr><th />{m.result.columns.map((c) => <th key={String(c.group)} className="num">{c.group ?? "No value"}</th>)}<th className="num">All</th></tr></thead>}<tbody>{m.result.groups.map((g, i) => <tr key={String(g.group)}><td>{g.group ?? (m.group_every ? "No date" : "No value")}</td>{m.result!.cells?.[i]?.map((v, k) => <td key={k} className="num"><Value v={v} f={m.format} plain={() => amount(v, m.percent)} /></td>)}<td className="num"><Value v={g.value} f={m.format} plain={() => amount(g.value, m.percent)} /></td></tr>)}</tbody></table></div>}
              {!!m.result?.columns_hidden && <span className="muted">{m.result.columns_hidden} more {m.result.columns_hidden === 1 ? "column" : "columns"}, counted in All.</span>}
              {m.result && <span className="muted">From {num(m.result.objects_used)} of your records{m.result.objects_used > m.result.objects.length && `, showing the first ${m.result.objects.length}`}.</span>}
              {m.result && <div className="row wrap">{m.result.objects.map((o) => <Link key={o.id} to={`/w/${ws}/objects/${o.id}`}>{o.title}</Link>)}</div>}
            </div>
          </details>
        ))}
      </div>
    </section>
  );
}

const SIZE = 50;
function Records({ ws }: { ws: string }) {
  const [params, setParams] = useSearchParams();
  const q = params.get("q") ?? "", type = params.get("type") ?? "", page = Number(params.get("page")) || 1;
  const [input, setInput] = useState(q);
  const about = useApi<{ sees: { id: string; name: string }[] }>(`/workspaces/${ws}`, [ws]);
  const query = new URLSearchParams({ size: String(SIZE), page: String(page), ...(q && { q }), ...(type && { type_id: type }) });
  const state = useApi<{ total: number; items: (NodeView & { properties: Record<string, unknown> })[] }>(`/workspaces/${ws}/objects?${query}`);
  const go = (next: Record<string, string>) => setParams(Object.fromEntries(Object.entries({ q, type, page: "", ...next }).filter(([, v]) => v)));
  return (
    <>
      <PageHead title="Your records" sub="You see a part of this workspace, as its owners decided. You can read it here." />
      <Numbers ws={ws} />
      <section className="panel">
        <form className="panel-body row wrap" role="search" onSubmit={(e) => { e.preventDefault(); go({ q: input.trim() }); }}>
          <input className="input grow" style={{ maxWidth: 380 }} value={input} onChange={(e) => setInput(e.target.value)} placeholder="Search your records" aria-label="Search your records" />
          <select className="input" value={type} onChange={(e) => go({ type: e.target.value })} aria-label="Type">
            <option value="">All types</option>
            {about.data?.sees.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
          </select>
          <button className="btn">Search</button>
        </form>
        <Async state={state}>
          {(d) => d.items.length === 0 ? <Empty title={q ? `Nothing matches “${q}”` : "No records yet"} /> : (
            <>
              <div className="table-wrap"><table className="data">
                <thead><tr><th>Name</th><th>Type</th><th>Values</th></tr></thead>
                <tbody>
                  {d.items.map((o) => (
                    <tr key={o.id}>
                      <td><Link to={`/w/${ws}/objects/${o.id}`}>{o.title}</Link>{o.key && <div className="mono xs faint">{o.key}</div>}</td>
                      <td><TypeChip name={o.type} /></td>
                      <td className="small muted truncate" style={{ maxWidth: 480 }}>{Object.entries(o.properties).filter(([, v]) => v !== o.title && v !== null).slice(0, 4).map(([k, v]) => `${k}: ${show(v)}`).join(", ")}</td>
                    </tr>
                  ))}
                </tbody>
              </table></div>
              <div className="panel-body row between wrap">
                <span className="small muted">{num(d.total)} record{d.total === 1 ? "" : "s"}</span>
                {d.total > SIZE && (
                  <span className="row">
                    <button className="btn sm" disabled={page <= 1} onClick={() => go({ page: String(page - 1) })}>Previous</button>
                    <button className="btn sm" disabled={page * SIZE >= d.total} onClick={() => go({ page: String(page + 1) })}>Next</button>
                  </span>
                )}
              </div>
            </>
          )}
        </Async>
      </section>
    </>
  );
}

// ====================================================================== what an owner sets
interface TypeRow { id: string; name: string; object_count: number; properties: { name: string }[] }

type Close = { ws: string; onDone: () => void; onClose: () => void };
const unfinished = (sees: Sees[] | null) => sees?.some((s) => s.hidden) ? "A label hides from you what this was chosen by" : sees?.some((s) => s.property !== null && s.values.length === 0) ? "Choose at least one value" : false;
const Foot = ({ why, busy, onClose, onSave }: { why: string | false; busy: boolean; onClose: () => void; onSave: () => void }) => (
  <>
    {why && <span className="small muted grow">{why}</span>}
    <button className="btn" onClick={onClose}>Cancel</button>
    <button className="btn primary" disabled={busy || !!why} onClick={onSave}>Save</button>
  </>
);

export function MemberSees({ ws, member, onDone, onClose }: Close & { member: { id: string; email: string; sees: Sees[] | null; measures: string[]; group: { name: string } | null } }) {
  const [sees, setSees] = useState<Sees[] | null>(member.sees);
  const [given, setGiven] = useState<string[]>(member.measures);
  const { run, busy } = useAction();
  const save = () => run(() => put(`/workspaces/${ws}/members/${member.id}/limit`, { sees, measures: given }), "Saved").then((r) => { if (r) { onDone(); onClose(); } });
  return (
    <Modal wide title={`What ${member.email} sees`} onClose={onClose} footer={<Foot why={unfinished(sees)} busy={busy} onClose={onClose} onSave={save} />}>
      <div className="stack">
        {member.group && <div className="note-box">They are in the group {member.group.name}. Saving here takes them out of it.</div>}
        <label className="check"><input type="radio" name="sees" checked={sees === null} onChange={() => setSees(null)} /> Everything their role allows</label>
        <label className="check"><input type="radio" name="sees" checked={sees !== null} onChange={() => setSees(member.sees ?? [])} /> Only some objects, to read</label>
        {sees !== null && <Choose ws={ws} sees={sees} setSees={(f) => setSees((all) => f(all ?? []))} given={given} setGiven={setGiven} />}
      </div>
    </Modal>
  );
}

export interface Group { id: string | null; name: string; sees: Sees[]; measures: string[]; members: string[] }

/** One limit for several people. */
export function GroupSees({ ws, group, people, onDone, onClose }: Close & { group: Group; people: { id: string; email: string; group: { id: string; name: string } | null }[] }) {
  const [name, setName] = useState(group.name);
  const [members, setMembers] = useState(group.members);
  const [sees, setSees] = useState(group.sees);
  const [given, setGiven] = useState(group.measures);
  const { run, busy } = useAction();
  const done = (r: unknown) => { if (r) { onDone(); onClose(); } };
  const save = () => run(() => put(`/workspaces/${ws}/groups`, { id: group.id, name, sees, measures: given, members }), "Group saved").then(done);
  return (
    <Modal wide title={group.id ? group.name : "New group"} onClose={onClose} footer={<Foot why={!name.trim() ? "Give the group a name" : unfinished(sees)} busy={busy} onClose={onClose} onSave={save} />}>
      <div className="stack">
        <Field label="Name"><input className="input" value={name} maxLength={120} placeholder="Pune sales" onChange={(e) => setName(e.target.value)} /></Field>
        <div className="stack tight">
          <h3>People</h3>
          {people.length === 0 && <p className="small muted">Add viewers or editors to the workspace first. Owners see everything.</p>}
          <div className="row wrap" style={{ maxHeight: 180, overflowY: "auto" }}>
            {people.map((p) => <label key={p.id} className="check"><input type="checkbox" checked={members.includes(p.id)} onChange={(e) => setMembers(e.target.checked ? [...members, p.id] : members.filter((m) => m !== p.id))} /> {p.email}{p.group && p.group.id !== group.id && <span className="xs faint">now in {p.group.name}</span>}</label>)}
          </div>
          {group.members.some((m) => !members.includes(m)) && <p className="small muted">People you take out keep what they see now, until you change it for them.</p>}
        </div>
        <h3>What they see</h3>
        <Choose ws={ws} sees={sees} setSees={setSees} given={given} setGiven={setGiven} />
        {group.id && <div><button className="btn sm danger" disabled={busy} onClick={() => run(() => del(`/workspaces/${ws}/groups/${group.id}`), "Group deleted").then(done)}>Delete group</button> <span className="small muted">Its people keep what they see now.</span></div>}
      </div>
    </Modal>
  );
}

/** The objects and the numbers that a limited member, or a group of them, gets. */
function Choose({ ws, sees, setSees, given, setGiven }: { ws: string; sees: Sees[]; setSees: (f: (all: Sees[]) => Sees[]) => void; given: string[]; setGiven: (v: string[]) => void }) {
  const types = useApi<{ object_types: TypeRow[] }>(`/workspaces/${ws}/ontology`, [ws]);
  const measures = useApi<{ items: { name: string; title: string; counts_links: boolean }[] }>(`/workspaces/${ws}/measures`, [ws]);
  const set = (id: string, next: Partial<Sees> | null) => setSees((all) => {
    const rest = all.filter((s) => s.object_type_id !== id);
    if (!next) return rest;
    const old = all.find((s) => s.object_type_id === id) ?? { object_type_id: id, property: null, values: [] };
    return [...rest, { ...old, ...next }];
  });
  return (
    <>
      <p className="small muted">They can list, explore and follow the links between these objects, and get the numbers you tick, but no source files, exports, CashFlow or Ask. A value on an object they see can still name another one, such as the customer on an invoice.</p>
      <Async state={types}>
        {(d) => d.object_types.length === 0 ? <Empty title="No object types yet" /> : (
          <div className="stack tight">
            {[...d.object_types].sort((a, b) => a.name.localeCompare(b.name)).map((t) => {
              const mine = sees.find((s) => s.object_type_id === t.id);
              return (
                <div key={t.id} className="subtle-box stack tight">
                  <div className="row between wrap">
                    <label className="check"><input type="checkbox" checked={!!mine} onChange={(e) => set(t.id, e.target.checked ? {} : null)} /> <TypeChip name={t.name} /> <span className="xs faint">{num(t.object_count)}</span></label>
                    {mine && (
                      <select className="input" value={mine.property ?? ""} aria-label={`Which ${t.name} objects`} onChange={(e) => set(t.id, { property: e.target.value || null, values: [], hidden: undefined })}>
                        <option value="">All of them</option>
                        {t.properties.map((p) => <option key={p.name} value={p.name}>By {p.name}</option>)}
                      </select>
                    )}
                  </div>
                  {mine?.hidden && <p className="small muted">A label hides the chosen values from you. Someone who sees them can change this.</p>}
                  {mine?.property && !mine.hidden && <Values ws={ws} type={t.id} property={mine.property} chosen={mine.values} onChange={(values) => set(t.id, { values })} />}
                </div>
              );
            })}
          </div>
        )}
      </Async>
      {(measures.data?.items.length ?? 0) > 0 && (
        <div className="stack tight">
          <h3>Numbers they get</h3>
          <p className="small muted">Each is worked out from the objects they see, and nothing else.</p>
          <div className="row wrap">
            {measures.data?.items.map((m) => {
              const links = m.counts_links, on = given.includes(m.name);
              return <label key={m.name} className="check" title={links ? "It counts links, and those can lead to objects they do not see" : undefined}><input type="checkbox" disabled={links && !on} checked={on} onChange={(e) => setGiven(e.target.checked ? [...given, m.name] : given.filter((n) => n !== m.name))} /> {m.title}{links && on && <span className="xs" style={{ color: "var(--bad)" }}>counts links now, untick it</span>}</label>;
            })}
          </div>
        </div>
      )}
    </>
  );
}

function Values({ ws, type, property, chosen, onChange }: { ws: string; type: string; property: string; chosen: string[]; onChange: (v: string[]) => void }) {
  const state = useApi<{ items: { value: string; count: number }[] }>(`/workspaces/${ws}/ontology/types/${type}/values?property=${encodeURIComponent(property)}`);
  const [find, setFind] = useState("");
  return (
    <Async state={state} rows={1}>
      {(d) => {
        // A chosen value that no object has now stays on the list, so it can be taken off.
        const all = [...chosen.filter((c) => !d.items.some((i) => i.value === c)).map((value) => ({ value, count: 0 })), ...d.items];
        const shown = all.filter((i) => i.value.toLowerCase().includes(find.toLowerCase()));
        return all.length === 0 ? <p className="small muted">No object has a value here.</p> : (
          <div className="stack tight">
            {all.length > 12 && <Field label={`Find a value of ${property}`}><input className="input" value={find} onChange={(e) => setFind(e.target.value)} /></Field>}
            <div className="row wrap" style={{ maxHeight: 180, overflowY: "auto" }}>
              {shown.map((i) => (
                <label key={i.value} className="check"><input type="checkbox" checked={chosen.includes(i.value)} onChange={(e) => onChange(e.target.checked ? [...chosen, i.value] : chosen.filter((c) => c !== i.value))} /> {i.value} <span className="xs faint">{num(i.count)}</span></label>
              ))}
            </div>
          </div>
        );
      }}
    </Async>
  );
}
