import { useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { KeyRound, Trash2, UserPlus } from "lucide-react";
import { del, patch, post, put } from "../api";
import { DirectoryPanel } from "../components/directory";
import { LabelsPanel } from "../components/labels";
import { WorkPanel } from "../components/working";
import { GroupSees, MemberSees, type Group, type Sees } from "../components/limited";
import { PageHead } from "../components/Shell";
import { Async, Badge, Field, Modal, Tabs, useAction, useApi, useToast } from "../components/ui";
import { stamp, when } from "../format";
import { useSession } from "../state";
import { AuditTable } from "./Activity";

interface Member { id: string; email: string; name: string; role: string; sees: Sees[] | null; measures: string[]; group: { id: string; name: string } | null; from_directory: boolean }
interface UserRow { id: string; email: string; name: string; is_admin: boolean; is_active: boolean; created_at: string; last_login_at: string | null }
export interface PipStatus {
  mode: "guide" | "claude"; source: "none" | "server" | "workspace"; model: string | null;
  workspace_key: { set: boolean; readable: boolean; ends_with: string | null; set_at: string | null }; server_key: boolean;
  tips: { text: string; action: { label: string; to: string } | null }[];
}

function PipKey({ ws }: { ws: string }) {
  const status = useApi<PipStatus>(`/assistant/status?workspace_id=${ws}&page=settings`, [ws]);
  const [key, setKey] = useState("");
  const { run, busy } = useAction();
  const valid = /^sk-ant-[A-Za-z0-9_-]{13,}$/.test(key.trim());
  return (
    <section className="panel" aria-label="Pip's Claude key">
      <div className="panel-head"><h2 className="row"><KeyRound size={15} /> Pip's Claude key</h2>
        {status.data && <Badge tone={status.data.mode === "claude" ? "info" : ""}>{status.data.mode === "claude" ? `Claude (${status.data.source} key)` : "Guide mode"}</Badge>}
      </div>
      <div className="panel-body stack">
        <p className="small muted">
          With a key, Pip answers with Claude; without one it gives scripted guidance. The key is encrypted on the server and never shown again after you save it.
          {status.data?.server_key ? " A server key is configured and is used when this workspace has no key of its own." : " No server key is configured."}
        </p>
        {status.data?.workspace_key.set && (
          <div className="row wrap small">
            {status.data.workspace_key.readable
              ? <Badge tone="ok">Saved, ends with …{status.data.workspace_key.ends_with}</Badge>
              : <Badge tone="bad">Saved key cannot be decrypted; save it again</Badge>}
            {status.data.workspace_key.set_at && <span className="faint xs">set {stamp(status.data.workspace_key.set_at)}</span>}
            <button className="btn sm danger" disabled={busy} onClick={() => run(() => del(`/workspaces/${ws}/assistant/key`), "Key removed").then(status.reload)}>Remove key</button>
          </div>
        )}
        <form className="row wrap" onSubmit={(e) => {
          e.preventDefault();
          run(() => put(`/workspaces/${ws}/assistant/key`, { api_key: key.trim() }), "Key saved").then((r) => { setKey(""); if (r) status.reload(); });
        }}>
          <input className="input grow" style={{ maxWidth: 380 }} type="password" autoComplete="off" placeholder="sk-ant-…" value={key} onChange={(e) => setKey(e.target.value)} aria-label="Anthropic API key" />
          <button className="btn primary" disabled={busy || !valid}>{status.data?.workspace_key.set ? "Replace key" : "Save key"}</button>
        </form>
        {key && !valid && <p className="xs" style={{ color: "var(--warn)" }}>Anthropic keys start with sk-ant-.</p>}
      </div>
    </section>
  );
}

function WorkspaceSettings({ ws }: { ws: string }) {
  const { workspaces, refreshWorkspaces } = useSession();
  const w = workspaces.find((x) => x.id === ws);
  const isOwner = w?.role === "owner";
  const [name, setName] = useState(w?.name ?? "");
  const [desc, setDesc] = useState(w?.description ?? "");
  useEffect(() => { setName(w?.name ?? ""); setDesc(w?.description ?? ""); }, [w?.name, w?.description]);
  const members = useApi<{ items: Member[] }>(`/workspaces/${ws}/members`, [ws]);
  const [limiting, setLimiting] = useState<Member | null>(null);
  const groups = useApi<{ items: Group[] }>(isOwner ? `/workspaces/${ws}/groups` : null, [ws, isOwner]);
  const [grouping, setGrouping] = useState<Group | null>(null);
  const [memGroup, setMemGroup] = useState("");
  const again = () => { members.reload(); groups.reload(); };
  // A rule of the directory gives labels, and a deleted label leaves the rules, so each panel loads again after the other.
  const [rulesSaved, setRulesSaved] = useState(0);
  const [labelsSaved, setLabelsSaved] = useState(0);
  const [memEmail, setMemEmail] = useState("");
  const [memRole, setMemRole] = useState("editor");
  const [deleting, setDeleting] = useState(false);
  const toast = useToast();
  const [confirmName, setConfirmName] = useState("");
  const { run, busy } = useAction();
  const nav = useNavigate();
  const { health } = useSession();
  if (!w) return null;
  const setSetting = (k: string, v: boolean) => run(() => patch(`/workspaces/${ws}`, { settings: { [k]: v } }), "Setting saved").then(refreshWorkspaces);

  return (
    <div className="stack loose">
      {!isOwner && <div className="note-box">Only owners can change workspace settings. Your role is {w.role}.</div>}
      <section className="panel">
        <div className="panel-head"><h2>Workspace</h2></div>
        <form className="panel-body stack" onSubmit={(e) => { e.preventDefault(); run(() => patch(`/workspaces/${ws}`, { name, description: desc }), "Workspace updated").then(refreshWorkspaces); }}>
          <Field label="Name"><input className="input" value={name} disabled={!isOwner} onChange={(e) => setName(e.target.value)} /></Field>
          <Field label="Description"><textarea className="input" rows={2} value={desc} disabled={!isOwner} onChange={(e) => setDesc(e.target.value)} /></Field>
          <label className="check"><input type="checkbox" disabled={!isOwner || busy} checked={!!w.settings?.auto_apply_deterministic} onChange={(e) => setSetting("auto_apply_deterministic", e.target.checked)} /> Apply deterministic mappings automatically (unchecked: every proposal waits for approval)</label>
          <label className="check"><input type="checkbox" disabled={!isOwner || busy} checked={!!w.settings?.external_ai} onChange={(e) => setSetting("external_ai", e.target.checked)} />
            Allow external AI for this workspace{health?.ai.configured ? ` (provider: ${health.ai.provider})` : " (no provider is configured, so nothing would be sent)"}
          </label>
          <p className="xs muted">When allowed, Ask can send object titles and types from results to the provider. Uploaded documents and row values are never sent.</p>
          <label className="check"><input type="checkbox" disabled={!isOwner || busy} checked={!!w.settings?.functions_ask_model} onChange={(e) => setSetting("functions_ask_model", e.target.checked)} />
            Functions may ask Claude (ask_model). This sends the values that a function hands over, which can come from your records
          </label>
          <label className="check"><input type="checkbox" disabled={!isOwner || busy} checked={!!w.settings?.review_definitions} onChange={(e) => setSetting("review_definitions", e.target.checked)} />
            An owner approves what editors change in definitions (metrics, rules, formulas, interfaces, types, property names, link limits and mappings)
          </label>
          {isOwner && <div><button className="btn primary" disabled={busy || !name.trim()}>Save</button></div>}
        </form>
      </section>

      {isOwner && <PipKey ws={ws} />}

      <section className="panel">
        <div className="panel-head"><h2>Members</h2></div>
        <Async state={members}>
          {(d) => (
            <div className="table-wrap"><table className="data">
              <thead><tr><th>Person</th><th>Role</th><th /></tr></thead>
              <tbody>
                {d.items.map((m) => (
                  <tr key={m.id}>
                    <td>{m.name || m.email}<div className="xs muted">{m.email}</div></td>
                    <td><Badge>{m.role}</Badge>{m.sees && <> <Badge tone="warn">{m.group ? m.group.name : "sees some objects"}</Badge></>}{m.from_directory && <> <Badge tone="info">company directory</Badge></>}</td>
                    <td className="num nowrap">{isOwner && m.role !== "owner" && <button className="btn sm ghost" onClick={() => setLimiting(m)} aria-label={`Choose what ${m.email} sees`}>What they see</button>}{isOwner && <button className="btn sm ghost" disabled={busy} onClick={() => run(() => del(`/workspaces/${ws}/members/${m.id}`), "Member removed").then(again)} aria-label={`Remove ${m.email}`}>Remove</button>}</td>
                  </tr>
                ))}
              </tbody>
            </table></div>
          )}
        </Async>
        {isOwner && (
          <form className="panel-body row wrap" style={{ borderTop: "1px solid var(--line)" }} onSubmit={(e) => { e.preventDefault(); run(() => post(`/workspaces/${ws}/members`, { email: memEmail, role: memRole, group_id: memRole === "owner" ? null : memGroup || null }), "Member added").then((r) => { if (r) { setMemEmail(""); again(); } }); }}>
            <input className="input grow" style={{ maxWidth: 300 }} type="email" placeholder="Email of an existing account" value={memEmail} onChange={(e) => setMemEmail(e.target.value)} aria-label="Member email" required />
            <select className="input" value={memRole} onChange={(e) => setMemRole(e.target.value)} aria-label="Role">
              <option value="viewer">Viewer</option><option value="editor">Editor</option><option value="owner">Owner</option>
            </select>
            {memRole !== "owner" && (groups.data?.items.length ?? 0) > 0 && (
              <select className="input" value={memGroup} onChange={(e) => setMemGroup(e.target.value)} aria-label="Group">
                <option value="">Group (optional)</option>{groups.data?.items.map((g) => <option key={g.id} value={g.id ?? ""}>In {g.name}</option>)}
              </select>
            )}
            <button className="btn"><UserPlus /> Add or change role</button>
          </form>
        )}
        {isOwner && (
          <div className="panel-body row wrap" style={{ borderTop: "1px solid var(--line)" }}>
            <strong className="small">Groups</strong>
            {groups.data?.items.map((g) => <button key={g.id} className="btn sm" onClick={() => setGrouping(g)}>{g.name} <span className="xs faint">{g.members.length}</span></button>)}
            <button className="btn sm ghost" onClick={() => setGrouping({ id: null, name: "", sees: [], measures: [], members: [] })}>New group</button>
            <span className="small muted">People in a group see the same objects, to read.</span>
          </div>
        )}
        {grouping && <GroupSees ws={ws} group={grouping} people={(members.data?.items ?? []).filter((m) => m.role !== "owner")} onDone={again} onClose={() => setGrouping(null)} />}
        {limiting && <MemberSees ws={ws} member={limiting} onDone={again} onClose={() => setLimiting(null)} />}
      </section>

      {isOwner && <LabelsPanel key={`${members.data?.items.length} ${rulesSaved}`} ws={ws} people={members.data?.items ?? []} onSaved={() => setLabelsSaved((n) => n + 1)} />}
      {isOwner && <WorkPanel ws={ws} changed={labelsSaved} />}

      {isOwner && <DirectoryPanel key={`rules ${labelsSaved}`} ws={ws} onSaved={() => { again(); setRulesSaved((n) => n + 1); }} />}

      {isOwner && (
        <section className="panel" style={{ borderColor: "color-mix(in srgb, var(--bad) 40%, var(--line))" }}>
          <div className="panel-head"><h2>Delete workspace</h2></div>
          <div className="panel-body row between wrap">
            <p className="small muted" style={{ maxWidth: "60ch" }}>Deletes every file in storage, every record, object, link and review in this workspace. This cannot be undone.</p>
            <button className="btn danger" onClick={() => setDeleting(true)}><Trash2 /> Delete workspace</button>
          </div>
        </section>
      )}
      {deleting && (
        <Modal title="Delete this workspace?" onClose={() => setDeleting(false)} footer={
          <>
            <button className="btn" onClick={() => setDeleting(false)}>Cancel</button>
            <button className="btn danger solid" disabled={busy || confirmName !== w.name} onClick={() => run(() => del<{ files_left: number }>(`/workspaces/${ws}`)).then(async (r) => { if (r) { toast(r.files_left ? "Workspace closed. The storage did not answer for some files, so they are deleted later" : "Workspace deleted"); await refreshWorkspaces(); nav("/workspaces"); } })}>Delete permanently</button>
          </>
        }>
          <p className="small">Type <strong>{w.name}</strong> to confirm.</p>
          <input className="input" value={confirmName} onChange={(e) => setConfirmName(e.target.value)} aria-label="Workspace name to confirm" />
        </Modal>
      )}
    </div>
  );
}

function Users() {
  const state = useApi<{ items: UserRow[] }>(`/admin/users`, []);
  const { user: me } = useSession();
  const [form, setForm] = useState({ email: "", name: "", password: "", is_admin: false });
  const { run, busy } = useAction();
  return (
    <div className="stack loose">
      <section className="panel">
        <Async state={state}>
          {(d) => (
            <div className="table-wrap"><table className="data">
              <thead><tr><th>Person</th><th>Administrator</th><th>Active</th><th>Created</th><th>Last sign-in</th><th /></tr></thead>
              <tbody>
                {d.items.map((u) => (
                  <tr key={u.id}>
                    <td>{u.name}<div className="xs muted">{u.email}</div></td>
                    <td>{u.is_admin ? <Badge tone="info">Yes</Badge> : "No"}</td>
                    <td>{u.is_active ? <Badge tone="ok">Active</Badge> : <Badge>Disabled</Badge>}</td>
                    <td className="nowrap muted">{stamp(u.created_at)}</td>
                    <td className="nowrap muted">{when(u.last_login_at)}</td>
                    <td className="num">{u.id !== me.id && <button className="btn sm ghost" disabled={busy} aria-label={`Switch ${u.is_active ? "off" : "on"} ${u.email}`} onClick={() => run(() => patch(`/admin/users/${u.id}`, { is_active: !u.is_active }), u.is_active ? "Account switched off" : "Account switched on").then(state.reload)}>{u.is_active ? "Switch off" : "Switch on"}</button>}</td>
                  </tr>
                ))}
              </tbody>
            </table></div>
          )}
        </Async>
      </section>
      <section className="panel">
        <div className="panel-head"><h2>Create an account</h2></div>
        <form className="panel-body grid-2" onSubmit={(e) => { e.preventDefault(); run(() => post(`/admin/users`, form), "Account created").then((r) => { if (r) { setForm({ email: "", name: "", password: "", is_admin: false }); state.reload(); } }); }}>
          <Field label="Name"><input className="input" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} required /></Field>
          <Field label="Email"><input className="input" type="email" value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} required /></Field>
          <Field label="Initial password (10 or more characters)"><input className="input" type="password" autoComplete="new-password" minLength={10} value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} required /></Field>
          <div className="stack tight" style={{ justifyContent: "flex-end" }}>
            <label className="check"><input type="checkbox" checked={form.is_admin} onChange={(e) => setForm({ ...form, is_admin: e.target.checked })} /> Administrator</label>
            <div><button className="btn primary" disabled={busy}><UserPlus /> Create account</button></div>
          </div>
        </form>
      </section>
    </div>
  );
}

export function Admin() {
  const { ws = "" } = useParams();
  const { user } = useSession();
  const [tab, setTab] = useState<"settings" | "users" | "audit">("settings");
  return (
    <>
      <PageHead title="Administration" sub="Workspace settings and members, Pip's key, accounts and the audit log." />
      <Tabs label="Administration sections" value={tab} onChange={setTab} tabs={[
        { id: "settings", label: "Workspace settings" },
        ...(user.is_admin ? [{ id: "users" as const, label: "Accounts" }] : []),
        { id: "audit", label: "Audit log" },
      ]} />
      {tab === "settings" && <WorkspaceSettings ws={ws} />}
      {tab === "users" && user.is_admin && <Users />}
      {tab === "audit" && <AuditTable ws={ws} />}
    </>
  );
}
