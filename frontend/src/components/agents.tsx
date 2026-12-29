import { useState } from "react";
import { Plus } from "lucide-react";
import { del, post } from "../api";
import { num, stamp } from "../format";
import { Async, Badge, Empty, Field, Modal, useAction, useApi } from "./ui";

export type Part = "types" | "actions" | "functions" | "metrics";
export type Chosen = Record<Part, string[]>;
type Parts = Record<Part, { id?: string; name: string; title?: string }[]>;
export const NOTHING: Chosen = { types: [], actions: [], functions: [], metrics: [] };
const PARTS: [Part, string][] = [["types", "Types"], ["actions", "Actions"], ["functions", "Functions"], ["metrics", "Metrics"]];

/** What a program or a web page may use. Nothing is chosen at first, so that each part is a decision. */
export function Choose({ ws, chosen, onChange, people }: { ws: string; chosen: Chosen; onChange: (c: Chosen) => void; people?: boolean }) {
  const state = useApi<Parts>(`/workspaces/${ws}/library${people ? "?for_people=true" : ""}`, [ws, people]);
  return (
    <Async state={state}>
      {(d) => <div style={{ maxHeight: 260, overflowY: "auto" }}>{PARTS.filter(([p]) => d[p].length > 0).map(([p, title]) => (
        <fieldset key={p} style={{ border: 0, padding: 0, margin: "0 0 10px" }}>
          <legend className="small" style={{ fontWeight: 500 }}>{title}</legend>
          {d[p].map((x) => { const key = x.id ?? x.name; return (
            <label key={key} className="check" style={{ marginRight: 14 }}><input type="checkbox" checked={chosen[p].includes(key)}
              onChange={(e) => onChange({ ...chosen, [p]: e.target.checked ? [...chosen[p], key] : chosen[p].filter((k) => k !== key) })} /> {x.title ?? x.name}</label>); })}
        </fieldset>))}</div>}
    </Async>
  );
}

interface Token { id: string; name: string; hint: string; scopes: string[]; status: "active" | "expired" | "revoked"; expires_at: string; last_used_at: string | null; calls: number; created_by: string | null; signed_in_from: string | null; only: Chosen | null }
const TONE = { active: "ok", expired: "warn", revoked: "" } as const;

/** Owners give AI agents access to this workspace here. The API enforces the owner role too. */
export function AgentsPanel({ ws }: { ws: string }) {
  const state = useApi<{ items: Token[]; sign_in_url: string | null }>(`/workspaces/${ws}/agent-tokens`, [ws]);
  const [adding, setAdding] = useState(false);
  const [token, setToken] = useState<string | null>(null);
  const [form, setForm] = useState({ name: "", propose: false, days: "30" });
  const [only, setOnly] = useState<Chosen | null>(null);
  const { run, busy } = useAction();
  const url = `${window.location.origin}/api/dg/mcp`;
  const add = () => run(() => post<{ token: string }>(`/workspaces/${ws}/agent-tokens`, {
    name: form.name, scopes: form.propose ? ["read", "propose"] : ["read"], expires_in_days: Number(form.days), only,
  })).then((r) => { if (r) { setToken(r.token); setAdding(false); setForm({ name: "", propose: false, days: "30" }); setOnly(null); state.reload(); } });
  return (
    <div className="panel" data-testid="agents">
      <div className="panel-head">
        <div><h2>AI agents and programs</h2><p className="small muted">Let an assistant that supports MCP, such as Claude Code or Cursor, or a program of your own use this workspace. Neither can change the graph by itself: a person approves every change.</p></div>
        <button className="btn primary" onClick={() => setAdding(true)}><Plus size={14} /> Add token</button>
      </div>
      <div className="small" style={{ padding: "12px 16px" }}>Library for developers, with a class for each of your types:{" "}
        <a href={`/api/dg/workspaces/${ws}/library/python`} download>Python</a>,{" "}
        <a href={`/api/dg/workspaces/${ws}/library/typescript`} download>TypeScript</a>,{" "}
        <a href={`/api/dg/workspaces/${ws}/library/java`} download>Java</a>. Download it again when your types change.</div>
      {state.data?.sign_in_url && <div style={{ padding: "0 16px 12px" }}><Field label="Address for apps that sign in, such as a custom connector in Claude. You then choose what the app may do.">
        <input className="input mono" readOnly value={state.data.sign_in_url} onFocus={(e) => e.target.select()} /></Field></div>}
      <Async state={state}>
        {(d) => d.items.length === 0 ? <Empty title="Nothing connected yet" /> : (
          <div className="table-wrap"><table className="data">
            <thead><tr><th>Name</th><th>Can</th><th>Status</th><th>Expires</th><th>Last used</th><th className="num">Calls</th><th /></tr></thead>
            <tbody>{d.items.map((t) => (
              <tr key={t.id}>
                <td><span style={{ fontWeight: 500 }}>{t.name}</span><div className="xs muted">{t.signed_in_from ? <>Signed in from {t.signed_in_from}</> : <>Ends in <span className="mono">{t.hint}</span></>}{t.created_by && <>, added by {t.created_by}</>}</div></td>
                <td className="small">{t.scopes.includes("propose") ? "Read and propose changes" : "Read"}{t.only && <div className="xs muted">Only {t.only.types.length} {t.only.types.length === 1 ? "type" : "types"}, with a library for them:{" "}
                  <a href={`/api/dg/workspaces/${ws}/library/python?token=${t.id}`} download>Python</a>,{" "}<a href={`/api/dg/workspaces/${ws}/library/typescript?token=${t.id}`} download>TypeScript</a>,{" "}
                  <a href={`/api/dg/workspaces/${ws}/library/java?token=${t.id}`} download>Java</a></div>}</td>
                <td><Badge tone={TONE[t.status]}>{t.status}</Badge></td>
                <td className="nowrap xs muted">{stamp(t.expires_at)}</td><td className="nowrap xs muted">{t.last_used_at ? stamp(t.last_used_at) : "Never"}</td>
                <td className="num">{num(t.calls)}</td>
                <td>{t.status === "active" && <button className="btn sm" aria-label={`Revoke ${t.name}`} disabled={busy} onClick={() => run(() => del(`/workspaces/${ws}/agent-tokens/${t.id}`), "Access revoked").then(state.reload)}>Revoke</button>}</td>
              </tr>
            ))}</tbody>
          </table></div>
        )}
      </Async>
      {adding && (
        <Modal title="Add token" onClose={() => setAdding(false)} footer={<><button className="btn" onClick={() => setAdding(false)}>Cancel</button><button className="btn primary" disabled={busy || !form.name.trim() || (only !== null && only.types.length === 0)} onClick={add}>Create token</button></>}>
          <Field label="Name of the agent or program"><input className="input" maxLength={60} value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></Field>
          <Field label="Expires after"><select className="input" value={form.days} onChange={(e) => setForm({ ...form, days: e.target.value })}><option value="7">7 days</option><option value="30">30 days</option><option value="90">90 days</option><option value="365">1 year</option></select></Field>
          <label className="check"><input type="checkbox" checked={form.propose} onChange={(e) => setForm({ ...form, propose: e.target.checked })} /> May propose changes for a person to approve</label>
          <label className="check"><input type="checkbox" checked={only !== null} onChange={(e) => setOnly(e.target.checked ? NOTHING : null)} /> For a program, and only for the parts I choose</label>
          {only && <Choose ws={ws} chosen={only} onChange={setOnly} />}
          <p className="small muted">{only ? "It opens nothing else, and the address for AI agents (MCP) refuses it. An action, function or metric still works as it was made, also where it reads other types." : "It can read everything in this workspace that has no label and is not hidden."} The token stops working if you leave the workspace or stop being an owner.</p>
        </Modal>
      )}
      {token && (
        <Modal title="Copy the token now" onClose={() => setToken(null)} footer={<button className="btn primary" onClick={() => setToken(null)}>I have copied it</button>}>
          <p className="small">Anyone with this token can read {token.startsWith("dgpt_") ? "the parts you chose" : "the workspace"} until it expires. It is shown only once.</p>
          <Field label="Token"><input className="input mono" readOnly value={token} onFocus={(e) => e.target.select()} /></Field>
          {!token.startsWith("dgpt_") && <Field label="Address"><input className="input mono" readOnly value={url} onFocus={(e) => e.target.select()} /></Field>}
          <Field label="For a program with the library, keep it outside the code"><input className="input mono" readOnly value={`DATAGRAM_TOKEN=${token}  DATAGRAM_URL=${window.location.origin}`} onFocus={(e) => e.target.select()} /></Field>
          {!token.startsWith("dgpt_") && <Field label="Or add it to Claude Code with this command"><textarea className="input mono" readOnly rows={3} value={`claude mcp add --transport http datagram ${url} --header "Authorization: Bearer ${token}"`} onFocus={(e) => e.target.select()} /></Field>}
        </Modal>
      )}
    </div>
  );
}
