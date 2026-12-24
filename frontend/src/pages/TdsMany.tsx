import { useRef, useState } from "react";
import { FileUp, X } from "lucide-react";
import { ApiError, post, postFile } from "../api";
import { Badge, Modal } from "../components/ui";
import { useSession } from "../state";
import { day, many, money, secret, type Preview } from "../tds";

type Found = Preview & { client: { id: string; name: string } | null; same_name: number };
interface Row {
  id: number; file: File; state: "reading" | "locked" | "ready" | "failed" | "saving" | "done"; password: string; said: string; preview: Preview | null;
  target: string; name: string; madeOn: string; skip: boolean;
}
const words = (e: unknown) => (e instanceof Error ? e.message : "This file could not be read");

/** The statements of many clients in one go: each file is read, shown with its client, and kept only after a person agreed. */
export function ManyClients({ onClose }: { onClose: () => void }) {
  const { workspaces, refreshWorkspaces } = useSession();
  const [rows, setRows] = useState<Row[]>([]);
  const [saving, setSaving] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const next = useRef(1);
  const mine = workspaces.filter((w) => w.role !== "viewer");
  const change = (id: number, to: Partial<Row>) => setRows((all) => all.map((r) => (r.id === id ? { ...r, ...to } : r)));

  const read = async (row: Row, password: string) => {
    change(row.id, { state: "reading", said: "" });
    try {
      const p = await postFile<Found>(`/tds/files/preview?filename=${encodeURIComponent(row.file.name)}`, row.file, secret(password));
      change(row.id, { state: "ready", password, preview: p, target: p.client?.id ?? "", name: p.owner, said: p.same_name > 1 ? "You have more than one client of this name. Choose one." : "" });
    } catch (e) {
      const locked = e instanceof ApiError && e.status === 423;
      change(row.id, { state: locked ? "locked" : "failed", said: locked ? (password ? "This password does not open it" : "") : words(e) });
    }
  };
  const add = async (files: File[]) => {
    const fresh = files.map((file): Row => ({ id: next.current++, file, state: "reading", password: "", said: "", preview: null, target: "", name: "", madeOn: "", skip: false }));
    setRows((all) => [...all, ...fresh]);
    for (const row of fresh) await read(row, "");  // one by one, which a small server can bear
  };
  /** Another client: what is replaced there has to be looked up before a person can agree to it. */
  const choose = async (row: Row, target: string) => {
    if (!target) return change(row.id, { target, said: "", preview: { ...row.preview!, replaces: [] } });
    change(row.id, { state: "reading", target, said: "" });
    try {
      const preview = await postFile<Preview>(`/workspaces/${target}/cashflow/tds/files/preview?kind=statement&filename=${encodeURIComponent(row.file.name)}`, row.file, secret(row.password));
      change(row.id, { state: "ready", preview });
    } catch (e) {
      change(row.id, { state: "ready", target: "", said: words(e), preview: { ...row.preview!, replaces: [] } });
    }
  };
  const complete = (r: Row) => r.state === "ready" && !!r.preview && r.preview.years.length > 0 && (!!r.target || !!r.name.trim())
    && (!!r.preview.made_on || !!r.madeOn) && (r.preview.unread_count === 0 || r.skip);
  const ready = rows.filter(complete);

  const save = async () => {
    setSaving(true);
    const made = new Map<string, string>();  // two years of one new client go to one workspace
    for (const row of ready) {
      change(row.id, { state: "saving", said: "" });
      let target = row.target;
      try {
        const name = row.name.trim();
        target ||= made.get(name.toLowerCase()) ?? (await post<{ id: string }>("/workspaces", { name, description: "" })).id;
        if (!row.target) made.set(name.toLowerCase(), target);
        const p = row.preview!;
        await postFile(`/workspaces/${target}/cashflow/tds/files?${new URLSearchParams({ kind: "statement", filename: row.file.name, skip_unread: String(row.skip),
          over: p.replaces.map((x) => x.id).join(","), ...(row.madeOn && { made_on: row.madeOn }) })}`, row.file, secret(row.password));
        change(row.id, { state: "done", target });
      } catch (e) {
        if (target && e instanceof ApiError && e.status === 409) await choose(row, target);  // shows what is there now
        change(row.id, { state: "ready", target, said: words(e) });  // a workspace that was made stays chosen for the next try
      }
    }
    await refreshWorkspaces().catch(() => {});
    setSaving(false);
  };

  return (
    <Modal title="Add many clients" wide onClose={() => { if (!saving) onClose(); }} footer={<>
      <button className="btn" disabled={saving} onClick={onClose}>{rows.some((r) => r.state === "done") ? "Close" : "Cancel"}</button>
      <button className="btn primary" disabled={saving || ready.length === 0} onClick={save}>{ready.length ? `Add ${many(ready.length, "statement")}` : "Add"}</button>
    </>}>
      <div className="row wrap">
        <button className="btn" disabled={saving} onClick={() => input.current?.click()}><FileUp /> Choose statements</button>
        <span className="small muted">Zip files from the tax site, or the text, Excel or CSV files. The PAN and the address in them are not kept.</span>
      </div>
      <input ref={input} type="file" multiple accept=".zip,.txt,.csv,.tsv,.xlsx,.xlsm" style={{ display: "none" }} aria-label="Choose statements"
        onChange={(e) => { const files = [...(e.target.files ?? [])]; e.target.value = ""; void add(files); }} />
      {rows.length > 0 && <div className="table-wrap"><table className="data" data-testid="tds-many">
        <thead><tr><th>File</th><th>What it says</th><th>Client</th><th /></tr></thead>
        <tbody>{rows.map((r) => <tr key={r.id}>
          <td className="small" style={{ wordBreak: "break-word" }}>{r.file.name}</td>
          <td className="small">
            {r.state === "reading" && <span className="muted">Reading</span>}
            {r.state === "locked" && <Password said={r.said} onOpen={(password) => read(r, password)} />}
            {r.state === "failed" && <span>{r.said}</span>}
            {r.preview && r.state !== "reading" && r.state !== "locked" && <>
              <div>{many(r.preview.lines, "line")}, TDS of {money(r.preview.tds)}{r.preview.years.length ? `, for ${r.preview.years.join(", ")}` : ". It says no tax year"}{r.preview.made_on ? `, made on ${day(r.preview.made_on)}` : ""}</div>
              {r.preview.notes.map((n) => <div key={n} className="muted">{n}.</div>)}
              {r.state !== "done" && r.preview.replaces.map((x) => <div key={x.id}>It takes the place of {x.source_file} for {x.year}.</div>)}
              {!r.preview.made_on && <label>Downloaded on <input className="input" type="date" max={new Date().toLocaleDateString("en-CA")} value={r.madeOn} onChange={(e) => change(r.id, { madeOn: e.target.value })} /></label>}
              {r.preview.unread_count > 0 && <label><input type="checkbox" checked={r.skip} onChange={(e) => change(r.id, { skip: e.target.checked })} /> Use it without {many(r.preview.unread_count, "line")} that cannot be read, such as {r.preview.unread[0]}</label>}
              {r.said && <div className="note-box">{r.said}</div>}
            </>}
          </td>
          <td>{r.preview && (r.state === "ready" || r.state === "saving") && <div className="stack">
            <select className="input" aria-label={`Client for ${r.file.name}`} disabled={saving} value={r.target} onChange={(e) => choose(r, e.target.value)}>
              <option value="">New client</option>{mine.map((w) => <option key={w.id} value={w.id}>{w.name}</option>)}
            </select>
            {!r.target && <input className="input" aria-label={`Name of the new client for ${r.file.name}`} maxLength={200} disabled={saving} value={r.name} placeholder="Name of the client" onChange={(e) => change(r.id, { name: e.target.value })} />}
          </div>}</td>
          <td className="num">{r.state === "done" ? <Badge tone="ok">Added</Badge> : r.state === "saving" ? <span className="small muted">Adding</span>
            : <button className="btn ghost icon sm" disabled={saving} aria-label={`Leave out ${r.file.name}`} onClick={() => setRows((all) => all.filter((x) => x.id !== r.id))}><X /></button>}</td>
        </tr>)}</tbody>
      </table></div>}
    </Modal>
  );
}

function Password({ said, onOpen }: { said: string; onOpen: (password: string) => void }) {
  const [password, setPassword] = useState("");
  return (
    <form className="stack" onSubmit={(e) => { e.preventDefault(); if (password) onOpen(password); }}>
      <div className="row"><input className="input" aria-label="Password" autoComplete="off" placeholder="Password, such as 01042010" value={password} onChange={(e) => setPassword(e.target.value.trim())} />
        <button className="btn sm" disabled={!password}>Open</button></div>
      <span className="muted">{said ? `${said}. ` : ""}Usually the date of birth or of incorporation.</span>
    </form>
  );
}
