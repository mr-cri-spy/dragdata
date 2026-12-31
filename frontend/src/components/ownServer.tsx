import { useRef, useState } from "react";
import { Server } from "lucide-react";
import { post } from "../api";
import { Badge, Field, Modal, useAction } from "./ui";

interface Offered { name: string; about: string; inputs: { name: string; kind: string }[]; gives: string; problem: string | null; state: "new" | "same" | "changed" | "elsewhere" | "taken" }
const STATES: Record<Offered["state"], [string, "" | "ok" | "warn"]> = {
  new: ["New", ""], same: ["Already here", "ok"], changed: ["Changed on the server", "warn"], elsewhere: ["Here from another address", "warn"], taken: ["The name is taken here", "warn"],
};
const KEPT: [number, string][] = [[0, "Do not keep it, ask each time"], [1, "1 minute"], [10, "10 minutes"], [60, "1 hour"], [1440, "1 day"]];
const can = (f: Offered) => f.state !== "taken" && !f.problem;

/** Functions with libraries, which run on a server of the owner's own. Rendered for owners only; the API enforces it too. */
export function OwnServerButton({ ws, onAdded }: { ws: string; onAdded: () => void }) {
  const [open, setOpen] = useState(false);
  return <>
    <button className="btn" onClick={() => setOpen(true)}><Server size={14} /> Functions on your server</button>
    {open && <Dialog ws={ws} onClose={() => setOpen(false)} onAdded={() => { setOpen(false); onAdded(); }} />}
  </>;
}

function Dialog({ ws, onClose, onAdded }: { ws: string; onClose: () => void; onAdded: () => void }) {
  const [url, setUrl] = useState("https://");
  const [secret, setSecret] = useState("");
  const [found, setFound] = useState<Offered[] | null>(null);
  const [chosen, setChosen] = useState<string[]>([]);
  const [keep, setKeep] = useState("");
  const [programs, setPrograms] = useState("");
  const { run, busy } = useAction();
  const turn = useRef(0); // a list counts only for the address and key it was asked with
  const forget = () => { turn.current += 1; setFound(null); setChosen([]); };
  const server = () => ({ url: url.trim(), secret: secret || null });
  const look = () => {
    const mine = ++turn.current;
    run(() => post<{ items: Offered[] }>(`/workspaces/${ws}/function-server/look`, server())).then((r) => {
      if (!r || mine !== turn.current) return;
      setFound(r.items);
      setChosen(r.items.filter((f) => can(f) && (f.state === "changed" || f.state === "same")).map((f) => f.name));
    });
  };
  const add = () => run(() => post(`/workspaces/${ws}/function-server/add`, { ...server(), names: chosen, keep_minutes: keep === "" ? null : Number(keep), for_programs: programs === "" ? null : programs === "yes" }),
    chosen.length === 1 ? "Function saved" : `${chosen.length} functions saved`).then((r) => { if (r) onAdded(); });
  return (
    <Modal title="Functions on your server" onClose={onClose} footer={<><button className="btn" onClick={onClose}>Cancel</button><button className="btn" disabled={busy || url.trim().length < 9} onClick={look}>See its functions</button><button className="btn primary" disabled={busy || !chosen.length} onClick={add}>{chosen.length ? `Save ${chosen.length}` : "Save"}</button></>}>
      <p className="small muted">A function that needs a Python library, such as a trained model, runs on a server that you choose. Put <a href={`/api/dg/workspaces/${ws}/function-server/file`} download>this file</a> next to it; the first lines say how. DataGram then asks your server each time.</p>
      <Field label="Address of your server (HTTPS, on the public internet)"><input className="input mono" value={url} onChange={(e) => { setUrl(e.target.value); forget(); }} /></Field>
      <Field label="Its key"><input className="input" type="password" autoComplete="off" value={secret} onChange={(e) => { setSecret(e.target.value); forget(); }} /><span className="xs muted">Leave it empty if you added functions from this address before.</span></Field>
      <div aria-live="polite" className="stack">{found && (found.length === 0 ? <p className="small">This server has no functions yet.</p> : <>
        <fieldset className="stack tight" style={{ border: 0, padding: 0, margin: 0 }}>
          <legend className="small muted">Which ones to use here</legend>
          {found.map((f) => (
            <label key={f.name} className="check" style={{ alignItems: "flex-start" }}>
              <input type="checkbox" disabled={!can(f)} checked={chosen.includes(f.name)} onChange={(e) => setChosen(e.target.checked ? [...chosen, f.name] : chosen.filter((n) => n !== f.name))} />
              <span style={{ minWidth: 0, overflowWrap: "anywhere" }}><span className="mono small">{f.name}({f.inputs.map((i) => `${i.name}: ${i.kind}`).join(", ")}) → {f.gives}</span> {!f.problem && <Badge tone={STATES[f.state][1]}>{STATES[f.state][0]}</Badge>}
                {f.about && <span className="xs muted" style={{ display: "block" }}>{f.about}</span>}
                {f.problem && <span className="xs" style={{ display: "block" }}>It cannot be used here: {f.problem}</span>}</span>
            </label>))}
        </fieldset>
        <Field label="Keep an answer for"><select className="input" value={keep} onChange={(e) => setKeep(e.target.value)}><option value="">As it is (10 minutes for a new one)</option>{KEPT.map(([m, l]) => <option key={m} value={m}>{l}</option>)}</select></Field>
        <Field label="Who can use them"><select className="input" value={programs} onChange={(e) => setPrograms(e.target.value)}><option value="">As it is (members only for a new one)</option><option value="no">Members of this workspace</option><option value="yes">Members, and agents and programs with a token</option></select></Field>
      </>)}</div>
    </Modal>
  );
}
