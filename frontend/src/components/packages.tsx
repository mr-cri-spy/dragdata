import { useState } from "react";
import { Plus } from "lucide-react";
import { del, post } from "../api";
import { stamp } from "../format";
import { Choose, NOTHING, type Chosen } from "./agents";
import { Async, Badge, Empty, Field, Modal, useAction, useApi } from "./ui";

interface Change { text: string; breaks: boolean }
interface Next { number: string; changes: Change[]; source: string }
interface Version extends Omit<Next, "source"> { note: string; made_by: string | null; made_at: string; withdrawn_at: string | null }
interface Package { id: string; name: string; only: Chosen | null; python: string; npm: string; module: string; next: Next | null; versions: Version[] }
const FILES = [["python", "Python"], ["typescript", "npm"], ["java", "Java"]] as const;

function Changes({ of }: { of: Change[] }) {
  if (of.length === 0) return <p className="small muted">Only texts, or the way that DataGram writes the library.</p>;
  return <ul className="small" style={{ margin: "4px 0", paddingLeft: 18, maxHeight: 220, overflowY: "auto" }}>
    {of.map((c) => <li key={c.text}>{c.text}{c.breaks && <> <Badge tone="warn">Can stop a program</Badge></>}</li>)}</ul>;
}

/** Owners make numbered versions of the library here, and see how a developer installs one. */
export function PackagesPanel({ ws }: { ws: string }) {
  const state = useApi<{ items: Package[]; suggested: string }>(`/workspaces/${ws}/packages`, [ws]);
  const [name, setName] = useState<string | null>(null);
  const [only, setOnly] = useState<Chosen | null>(null);
  const [chosen, setMaking] = useState<string | null>(null);
  const [note, setNote] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const [away, setAway] = useState<{ p: Package; number: string } | null>(null);
  const { run, busy } = useAction();
  const here = `${window.location.host}/api/dg/v1/packages`;
  const shown = state.data?.items.find((p) => p.id === open);
  const making = state.data?.items.find((p) => p.id === chosen);
  const add = () => run(() => post(`/workspaces/${ws}/packages`, { name, only }), "Version 1.0.0 is ready").then((r) => { if (r) { setName(null); setOnly(null); state.reload(); } });
  const make = () => making?.next && run(() => post(`/workspaces/${ws}/packages/${making.id}/versions`, { number: making.next!.number, source: making.next!.source, note }), `Version ${making.next.number} is ready`)
    .then((r) => { if (r) { setMaking(null); setNote(""); } state.reload(); });  // after an error the dialog stays, with what is different by now
  const withdraw = () => away && run(() => del(`/workspaces/${ws}/packages/${away.p.id}/versions/${away.number}`), "Version withdrawn").then(() => { setAway(null); state.reload(); });
  return (
    <div className="panel" data-testid="packages">
      <div className="panel-head">
        <div><h2>Library packages</h2><p className="small muted">Numbered versions of the library for developers, which pip and npm install from here. A version never changes, so every computer gets the same one.</p></div>
        <button className="btn primary" disabled={!state.data} onClick={() => setName(state.data!.suggested)}><Plus size={14} /> Add package</button>
      </div>
      <Async state={state}>
        {(d) => d.items.length === 0 ? <Empty title="No packages yet" /> : <>{d.items.map((p) => (
          <div key={p.id} style={{ padding: "12px 16px", borderTop: "1px solid var(--line)" }}>
            <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
              <span style={{ fontWeight: 500 }}>{p.name}</span>
              <span className="xs muted">{p.only ? `Only ${p.only.types.length} ${p.only.types.length === 1 ? "type" : "types"}` : "The whole workspace"}</span>
              <span style={{ flex: 1 }} />
              <button className="btn sm" onClick={() => setOpen(p.id)}>How to install {p.name}</button>
              {p.next ? <button className="btn sm primary" onClick={() => setMaking(p.id)}>Make version {p.next.number}</button> : <span className="xs muted">Up to date</span>}
            </div>
            <div className="table-wrap" style={{ marginTop: 10 }}><table className="data">
              <thead><tr><th>Version</th><th>What is different</th><th>Made</th><th>Files</th><th /></tr></thead>
              <tbody>{p.versions.map((v) => (
                <tr key={v.number}>
                  <td className="mono">{v.number}</td>
                  <td className="small">{v.note && <div>{v.note}</div>}{v.changes.length === 0 ? <span className="muted">{v.number === "1.0.0" ? "The first version" : "Only texts"}</span>
                    : <details><summary>{v.changes.length} {v.changes.length === 1 ? "change" : "changes"}{v.changes.some((c) => c.breaks) && ", some can stop a program"}</summary><Changes of={v.changes} /></details>}</td>
                  <td className="nowrap xs muted">{stamp(v.made_at)}{v.made_by && <>, by {v.made_by}</>}</td>
                  <td className="small nowrap">{v.withdrawn_at ? <Badge>withdrawn</Badge> : FILES.map(([k, title], i) => <span key={k}>{i > 0 && ", "}<a href={`/api/dg/workspaces/${ws}/packages/${p.id}/versions/${v.number}/${k}`} download>{title}</a></span>)}</td>
                  <td>{!v.withdrawn_at && <button className="btn sm" aria-label={`Withdraw ${p.name} ${v.number}`} disabled={busy} onClick={() => setAway({ p, number: v.number })}>Withdraw</button>}</td>
                </tr>))}</tbody>
            </table></div>
          </div>))}</>}
      </Async>
      {name !== null && (
        <Modal title="Add package" onClose={() => { setName(null); setOnly(null); }} footer={<><button className="btn" onClick={() => { setName(null); setOnly(null); }}>Cancel</button><button className="btn primary" disabled={busy || !/^[a-z][a-z0-9]*(-[a-z0-9]+)*$/.test(name) || name.length < 2 || (only !== null && only.types.length === 0)} onClick={add}>Make version 1.0.0</button></>}>
          <Field label="Name, in small letters, digits and hyphens. It cannot be changed later."><input className="input mono" maxLength={50} value={name} onChange={(e) => setName(e.target.value)} /></Field>
          <p className="small muted">Python programs then use <span className="mono">datagram-{name}</span>, and Node programs <span className="mono">@datagram/{name}</span>.</p>
          <label className="check"><input type="checkbox" checked={only !== null} onChange={(e) => setOnly(e.target.checked ? NOTHING : null)} /> Only for the parts I choose</label>
          {only && <Choose ws={ws} chosen={only} onChange={setOnly} />}
          <p className="small muted">A token installs a version only while it can read everything that is named in it. For a token with chosen parts, make a package with those parts or fewer.</p>
        </Modal>)}
      {making?.next && (
        <Modal title={`Make version ${making.next.number}`} onClose={() => setMaking(null)} footer={<><button className="btn" onClick={() => setMaking(null)}>Cancel</button><button className="btn primary" disabled={busy} onClick={make}>Make version {making.next.number}</button></>}>
          <p className="small">Different since {making.versions[0]?.number}:</p><Changes of={making.next.changes} />
          <Field label="Note for developers (optional)"><input className="input" maxLength={300} value={note} onChange={(e) => setNote(e.target.value)} /></Field>
        </Modal>)}
      {away && (
        <Modal title={`Withdraw ${away.p.name} ${away.number}?`} onClose={() => setAway(null)} footer={<><button className="btn" onClick={() => setAway(null)}>Cancel</button><button className="btn danger" disabled={busy} onClick={withdraw}>Withdraw</button></>}>
          <p className="small">Its files are deleted, which cannot be undone, and nobody can install it any more. Programs that already have it go on working.</p>
        </Modal>)}
      {shown && (
        <Modal title={`Install ${shown.name}`} onClose={() => setOpen(null)} footer={<button className="btn primary" onClick={() => setOpen(null)}>Close</button>}>
          <p className="small">With a token from AI agents and programs in the variable <span className="mono">DATAGRAM_TOKEN</span>:</p>
          <Field label="Python"><textarea className="input mono" readOnly rows={3} value={`pip install ${shown.python} --index-url ${window.location.protocol}//__token__:$DATAGRAM_TOKEN@${here}/python/simple/`} onFocus={(e) => e.target.select()} /></Field>
          <Field label="Node, in the file .npmrc"><textarea className="input mono" readOnly rows={4} value={`@datagram:registry=${window.location.protocol}//${here}/npm/\n//${here}/npm/:_authToken=\${DATAGRAM_TOKEN}`} onFocus={(e) => e.target.select()} /></Field>
          <Field label="and then"><input className="input mono" readOnly value={`npm install ${shown.npm}`} onFocus={(e) => e.target.select()} /></Field>
          <p className="small muted">For Java, the file is a project for Maven, which <span className="mono">mvn install</span> puts among your own packages as <span className="mono">datagram:{shown.name}</span>.</p>
        </Modal>)}
    </div>
  );
}
