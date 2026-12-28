import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { Moon, Plus, Sun } from "lucide-react";
import { post } from "../api";
import { Mark } from "../components/Mark";
import { PasswordButton } from "../components/password";
import { useTheme } from "../components/Shell";
import { Pip } from "../components/Pip";
import { Badge, Empty, Field, Modal, useAction } from "../components/ui";
import { num, when } from "../format";
import { useSession } from "../state";

export function NewWorkspaceButton({ primary = true }: { primary?: boolean }) {
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const { refreshWorkspaces } = useSession();
  const { run, busy } = useAction();
  const nav = useNavigate();
  const create = async (e?: React.FormEvent) => {
    e?.preventDefault();
    const r = await run(() => post<{ id: string }>("/workspaces", { name, description }), "Workspace created");
    if (r) {
      await refreshWorkspaces();
      setOpen(false);
      nav(`/w/${r.id}/uploads`);
    }
  };
  return (
    <>
      <button className={`btn ${primary ? "primary" : ""}`} onClick={() => setOpen(true)}>
        <Plus /> New workspace
      </button>
      {open && (
        <Modal
          title="New workspace"
          onClose={() => setOpen(false)}
          footer={
            <>
              <button className="btn" onClick={() => setOpen(false)}>Cancel</button>
              <button className="btn primary" disabled={!name.trim() || busy} onClick={() => create()}>Create workspace</button>
            </>
          }
        >
          <form onSubmit={create} className="stack">
            <Field label="Name">
              <input className="input" value={name} onChange={(e) => setName(e.target.value)} placeholder="Customer operations" required />
            </Field>
            <Field label="Description (optional)">
              <textarea className="input" rows={3} value={description} onChange={(e) => setDescription(e.target.value)} />
            </Field>
            <p className="small muted">Each workspace keeps its own files, ontology and graph. External AI stays off until an owner turns it on.</p>
          </form>
        </Modal>
      )}
    </>
  );
}

export function Workspaces() {
  const { workspaces, refreshWorkspaces, user, logout } = useSession();
  const [theme, toggle] = useTheme();
  const [loaded, setLoaded] = useState(false);
  useEffect(() => {
    document.title = "Workspaces · DataGram";
    refreshWorkspaces().finally(() => setLoaded(true));
  }, [refreshWorkspaces]);
  return (
    <div style={{ minHeight: "100%" }}>
      <header className="topbar">
        <Mark />
        <strong>DataGram</strong>
        <span className="grow" />
        <span className="small muted truncate">{user.email}</span>
        <button className="btn icon ghost" onClick={toggle} aria-label="Toggle theme">{theme === "dark" ? <Sun size={17} /> : <Moon size={17} />}</button>
        <PasswordButton className="btn sm" />
        <button className="btn sm" onClick={logout}>Sign out</button>
      </header>
      <main className="content" style={{ maxWidth: 1080, margin: "0 auto" }}>
        <div className="page-head">
          <div>
            <h1>Workspaces</h1>
            <p>A workspace holds one body of evidence: its uploads, the ontology learned from them and the resulting graph.</p>
          </div>
          <NewWorkspaceButton />
        </div>
        <div className="panel">
          {loaded && !workspaces.length ? (
            <Empty title="No workspaces yet">
              <p>Create one, then drop your files into it.</p>
              <NewWorkspaceButton />
            </Empty>
          ) : (
            <div className="table-wrap">
              <table className="data">
                <thead>
                  <tr><th>Name</th><th>Your role</th><th className="num">Files</th><th className="num">Objects</th><th className="num">Links</th><th>External AI</th><th>Created</th></tr>
                </thead>
                <tbody>
                  {workspaces.map((w) => (
                    <tr key={w.id}>
                      <td>
                        <Link to={`/w/${w.id}/overview`} style={{ fontWeight: 500 }}>{w.name}</Link>
                        {w.description && <div className="xs muted">{w.description}</div>}
                      </td>
                      <td><Badge>{w.role}</Badge></td>
                      <td className="num">{w.files === null ? "–" : num(w.files)}</td>
                      <td className="num">{w.objects === null ? "–" : num(w.objects)}</td>
                      <td className="num">{w.links === null ? "–" : num(w.links)}</td>
                      <td>{w.settings?.external_ai ? <Badge tone="warn">Allowed</Badge> : <Badge>Off</Badge>}</td>
                      <td className="nowrap muted">{when(w.created_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </main>
      <Pip />
    </div>
  );
}
