import { useEffect, useState } from "react";
import { post } from "../api";
import { Mark } from "../components/Mark";
import { Badge, ErrorBox, Field, Loading, useAction } from "../components/ui";
import { LAST_WS_KEY } from "../state";

const FIELDS = ["response_type", "client_id", "redirect_uri", "code_challenge", "code_challenge_method", "resource", "scope", "state"];
interface PageAsk { page: true; seen: string; name: string; returns_to: string; workspace: string; email: string; hours: number; types: string[]; actions: string[]; others: number }
interface Ask { name: string; host: string; returns_to: string; this_computer: boolean; scopes: string[]; workspaces: { id: string; name: string }[]; email: string }

/** An AI app sent the person here. They choose the workspace and what the app may do, or say no. */
export function Connect() {
  const [asked] = useState(() => {
    const q = new URLSearchParams(window.location.search);
    return Object.fromEntries(FIELDS.filter((f) => q.has(f)).map((f) => [f, q.get(f)]));
  });
  const [ask, setAsk] = useState<Ask | null>(null);
  const [page, setPage] = useState<PageAsk | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [ws, setWs] = useState("");
  const [propose, setPropose] = useState(false);
  const [days, setDays] = useState("30");
  const { run, busy } = useAction();
  useEffect(() => {
    document.title = "Connect an app · DataGram";
    post<Ask | PageAsk>("/oauth/request", asked).then((a) => {
      if ("page" in a) { document.title = `${a.name} · DataGram`; setPage(a); return; }
      setAsk(a);
      setPropose(a.scopes.includes("propose"));
      const last = localStorage.getItem(LAST_WS_KEY);
      setWs(a.workspaces.find((w) => w.id === last)?.id ?? a.workspaces[0]?.id ?? "");
    }).catch((e: Error) => setError(e.message));
  }, [asked]);
  const decide = (approve: boolean) => run(() => post<{ redirect_to: string }>("/oauth/decision", page ? { ...asked, approve, seen: page.seen } : {
    ...asked, approve, workspace_id: ws, scopes: propose ? ["read", "propose"] : ["read"], expires_in_days: Number(days),
  })).then((r) => { if (r) window.location.assign(r.redirect_to); });
  return (
    <main style={{ maxWidth: 520, margin: "0 auto", padding: "48px 16px" }}>
      <div className="row" style={{ gap: 10, marginBottom: 20 }}><Mark size={26} /><span style={{ fontSize: 17, fontWeight: 600 }}>DataGram</span></div>
      <div className="panel" data-testid="connect"><div className="stack" style={{ padding: 20 }}>
        {error ? <><h2>This app cannot be connected</h2><ErrorBox error={error} /><p className="small muted">Nothing was shared. Close this page, or try again from the app.</p></>
          : page ? <>
            <h2>Sign in to {page.name}?</h2>
            <p className="small">It is a web page of the workspace <strong>{page.workspace}</strong> at <strong className="mono">{page.returns_to}</strong>. An owner of the workspace registered it.</p>
            <p className="small">For {page.hours} hours it can read here what you may see of {page.types.join(", ") || "its records, which is nothing now"}.
              {page.actions.length > 0 && <> It can also do this in your name: {page.actions.join(", ")}.</>}
              {page.others > 0 && <> It can use {page.others} saved {page.others === 1 ? "function or metric" : "functions and metrics"} too.</>}</p>
            <div className="row">
              <button className="btn primary" disabled={busy} onClick={() => decide(true)}>Continue</button>
              <button className="btn" disabled={busy} onClick={() => decide(false)}>Cancel</button>
            </div>
            <p className="xs muted">Signed in as {page.email}. The page does not learn your password.</p>
          </>
          : !ask ? <Loading rows={4} label="Reading what the app asks for" /> : <>
            <h2>Let {ask.name} use a workspace?</h2>
            <p className="small">The app is published by <strong className="mono">{ask.host}</strong>, and you will go back to <strong className="mono">{ask.returns_to}</strong>. It chose its own name, so check that you know these addresses.</p>
            {ask.this_computer && <p className="small"><Badge tone="warn">Check</Badge> The app says it runs on this computer. DataGram cannot confirm which program it is. Go on only if you just started this yourself.</p>}
            {ask.workspaces.length === 0 ? <p className="small">You do not own a workspace. Only an owner can connect an app, so ask the owner of the workspace to do it.</p> : <>
              <Field label="Workspace"><select className="input" value={ws} onChange={(e) => setWs(e.target.value)}>{ask.workspaces.map((w) => <option key={w.id} value={w.id}>{w.name}</option>)}</select></Field>
              <label className="check"><input type="checkbox" checked disabled /> Read everything in this workspace that a viewer can see</label>
              {ask.scopes.includes("propose") && <label className="check"><input type="checkbox" checked={propose} onChange={(e) => setPropose(e.target.checked)} /> Propose changes. A person must approve each one</label>}
              <Field label="Ends after"><select className="input" value={days} onChange={(e) => setDays(e.target.value)}><option value="7">7 days</option><option value="30">30 days</option><option value="90">90 days</option><option value="365">1 year</option></select></Field>
            </>}
            <div className="row">
              {ask.workspaces.length > 0 && <button className="btn primary" disabled={busy || !ws} onClick={() => decide(true)}>Connect</button>}
              <button className="btn" disabled={busy} onClick={() => decide(false)}>Cancel</button>
            </div>
            <p className="xs muted">Signed in as {ask.email}.{ask.workspaces.length > 0 && " You can end this at any time on the Integrations page."}</p>
          </>}
      </div></div>
    </main>
  );
}
