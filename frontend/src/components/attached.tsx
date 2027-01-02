/** Files attached to a record. The server keeps them as they are, and their words can be searched; a property holds the name with a number. */
import { useEffect, useRef, useState } from "react";
import { Download, Trash2 } from "lucide-react";
import { API, del, get, post, postFile, qs } from "../api";
import { bytes, stamp } from "../format";
import { Async, Badge, Field, Modal, useAction, useApi } from "./ui";

const VALUE = /^(.+) \[(at_[0-9a-z]{4,40})\]$/s;
interface Kept { id: string; property: string; filename: string; size_bytes: number; uploaded_by: string | null; created_at: string; deleted_at: string | null; current: boolean; words?: string }
const WORDS: Record<string, string> = { waiting: "Its words can be searched soon.", read: "Its words can be searched.", "no words": "It has no words to search, as with a scan.", failed: "It could not be read, so a search does not look in it.", other: "A search looks in PDF, Word and text files only, so not in this one." };

/** The name and the number of the file that a value names. */
export function fileOf(v: unknown): { name: string; id: string } | null {
  const m = typeof v === "string" ? VALUE.exec(v) : null;
  return m && { name: m[1], id: m[2] };
}

/** Whether a property of this kind holds files, one or several. */
export const holdsFiles = (kind?: string | null) => kind === "file" || kind === "list of file";
/** What such a property holds: files, and names that a file wrote before the property held any. */
export const entriesOf = (v: unknown): unknown[] => (Array.isArray(v) ? v : [v]).filter((x) => x !== null && x !== undefined && x !== "");
export const filesOf = (v: unknown) => entriesOf(v).map(fileOf).filter((f) => f !== null);

const open = (ws: string, oid: string, id: string) => get<{ url: string }>(`/workspaces/${ws}/objects/${oid}/attachments/${id}`).then((r) => { window.location.assign(r.url); return true; });

export function AttachedFile({ ws, oid, name, id }: { ws: string; oid: string; name: string; id: string }) {
  const { run, busy } = useAction();
  return <button className="btn sm" disabled={busy} title="Download" onClick={() => run(() => open(ws, oid, id))}><Download size={13} /> <span className="file-name">{name}</span></button>;
}

const NO_PICTURE = /\.(pdf|docx?|xlsx?|pptx?|csv|tsv|txt|md|xml|json|html?|zip|eml|msg)$/i;  // not worth asking for
/** The file of a record. A picture is shown as well, if the server says that it is one, up to 5 MB. Its name need not say so. */
export function AttachedHere(p: { ws: string; oid: string; name: string; id: string }) {
  const [gone, setGone] = useState(false);
  useEffect(() => setGone(false), [p.id]);
  return <span className="stack tight">
    {!NO_PICTURE.test(p.name) && !gone && <img className="attached-picture" src={`${API}/workspaces/${p.ws}/objects/${p.oid}/attachments/${p.id}/picture`} alt={p.name} loading="lazy" onError={() => setGone(true)} />}
    <span><AttachedFile {...p} /></span></span>;
}

/** A file that waits for approval with an action. */
export function WaitingFile({ ws, run: id, name, id: aid }: { ws: string; run: string; name: string; id: string }) {
  const { run, busy } = useAction();
  return <button className="btn sm" disabled={busy} title="Download" onClick={() => run(() => get<{ url: string }>(`/workspaces/${ws}/action-runs/${id}/files/${aid}`).then((r) => { window.location.assign(r.url); return true; }))}><Download size={13} /> <span className="file-name">{name}</span></button>;
}

/** An input for a file. It is uploaded at once, and `set` gets the value that the action takes. `hold` says that an upload is under way, so that the action does not run without its file. */
export function UploadFile({ ws, value, set, hold }: { ws: string; value: unknown; set: (v: unknown) => void; hold: (on: boolean) => void }) {
  const { run, busy } = useAction();
  const now = fileOf(value);
  const release = useRef(hold);
  useEffect(() => { release.current = hold; });
  const here = useRef(false);
  useEffect(() => { here.current = true; return () => { here.current = false; release.current(false); }; }, []);  // the input can go while its file is on the way, and that file is then not taken
  const send = (f?: File) => { set(undefined); if (!f) return; hold(true); run(() => postFile<{ value: string }>(`/workspaces/${ws}/action-files${qs({ filename: f.name })}`, f)).then((r) => { if (!here.current) return; if (r) set(r.value); hold(false); }); };
  return <><input type="file" className="input" disabled={busy} data-testid="action-file" onChange={(e) => send(e.target.files?.[0])} />
    <span className="small muted" aria-live="polite">{busy ? "Uploading…" : now ? `${now.name} is ready` : "It is kept as it is"}</span></>;
}

/** An input for several files. Each is uploaded at once and goes beside those chosen before. One that is refused leaves the others there. */
export function UploadFiles({ ws, value, set, hold }: { ws: string; value: unknown; set: (v: unknown) => void; hold: (on: boolean) => void }) {
  const { run, busy } = useAction();
  const [now, setNow] = useState("");
  const release = useRef(hold);
  useEffect(() => { release.current = hold; });
  const here = useRef(false);
  useEffect(() => { here.current = true; return () => { here.current = false; release.current(false); }; }, []);  // as for one file
  const values = entriesOf(value);
  const put = (next: unknown[]) => set(next.length ? next : undefined);
  const send = (files: File[]) => {
    if (!files.length) return;
    hold(true);
    let all = values;
    run(async () => {
      for (const f of files) {
        if (!here.current) return true;
        setNow(f.name);
        const r = await postFile<{ value: string }>(`/workspaces/${ws}/action-files${qs({ filename: f.name })}`, f);
        if (here.current) put(all = [...all, r.value]);
      }
      return true;
    }).then(() => { if (here.current) hold(false); });
  };
  return <div className="stack tight">
    {values.map((v) => { const f = fileOf(v); return <span key={String(v)} className="row small" data-testid="chosen-file"><span className="file-name">{f?.name ?? String(v)}</span>
      <button type="button" className="btn sm" disabled={busy} aria-label={`Remove ${f?.name ?? String(v)}`} onClick={() => put(values.filter((x) => x !== v))}>Remove</button></span>; })}
    <input type="file" multiple className="input" disabled={busy} data-testid="action-files" onChange={(e) => { const files = [...(e.target.files ?? [])]; e.target.value = ""; send(files); }} />
    <span className="small muted" aria-live="polite">{busy ? `Uploading ${now}…` : values.length ? `${values.length === 1 ? "1 file is" : `${values.length} files are`} ready. You can add more` : "You can choose several. They are kept as they are"}</span></div>;
}

/** Attach another file, take one off, and open or delete the ones it had. With `several`, a new one goes beside those that are there. */
export function EditFile({ ws, oid, property, value, several, onDone, onClose }: { ws: string; oid: string; property: string; value: unknown; several?: boolean; onDone: () => void; onClose: () => void }) {
  const at = `/workspaces/${ws}/objects/${oid}`;
  const kept = useApi<{ items: Kept[]; max_bytes: number }>(`${at}/attachments`, [ws, oid]);
  const [files, setFiles] = useState<File[]>([]), [note, setNote] = useState(""), [sure, setSure] = useState<string | null>(null);
  const input = useRef<HTMLInputElement>(null);
  const { run, busy } = useAction();
  const values = (Array.isArray(value) ? value : [value]).filter((v) => v !== null && v !== undefined && v !== "") as unknown[], has = values.length > 0;
  const big = !!kept.data && files.some((f) => f.size > kept.data!.max_bytes);
  const done = (r: unknown) => { if (r) { onDone(); onClose(); } };
  // One after the other, as each is added to those before it. When one is refused, the ones before it are there, so the page shows them.
  const attach = async () => { for (const f of files) try { await postFile(`${at}/attachments${qs({ property, filename: f.name, note })}`, f); } catch (e) { onDone(); setFiles((all) => all.slice(all.indexOf(f))); throw e; } return true; };
  const off = (i: number) => run(() => post(`${at}/properties`, several ? { property, without: String(values[i]), note } : { property, value: null, note }), "Taken off the record").then(done);
  return (
    <Modal title={`The ${several ? "files" : "file"} in ${property}`} onClose={onClose} footer={<>
      {has && !several && <button className="btn" style={{ marginRight: "auto" }} disabled={busy} onClick={() => off(0)}>Take off</button>}
      <button className="btn" onClick={onClose}>Cancel</button>
      <button className="btn primary" disabled={busy || files.length === 0 || big} onClick={() => run(attach, files.length > 1 ? "Files attached" : "File attached").then(done)}>{busy ? "Working…" : "Attach"}</button>
    </>}>
      {values.map((v, i) => { const now = fileOf(v); return <div key={now?.id ?? i} className="row between small" data-testid="file-now"><span>{several ? "" : "Now: "}{now?.name ?? String(v)} <span className="muted" data-testid="words">{now && WORDS[kept.data?.items.find((k) => k.id === now.id)?.words ?? ""]}</span></span>
        {several && <button className="btn sm" disabled={busy} aria-label={`Take off ${now?.name ?? String(v)}`} onClick={() => off(i)}>Take off</button>}</div>; })}
      <Field label={several ? "More files" : has ? "Another file" : "File"}><input ref={input} type="file" multiple={several} className="input" data-testid="attach-input" onChange={(e) => setFiles([...(e.target.files ?? [])])} /></Field>
      {big && <p className="small" style={{ color: "var(--warn)" }}>{files.length > 1 ? "One of these files" : "This file"} is too large. An attached file can have up to {bytes(kept.data!.max_bytes)}.</p>}
      <Field label="Reason (recorded in the audit log)"><input className="input" value={note} onChange={(e) => setNote(e.target.value)} /></Field>
      <Async state={kept}>{(k) => {
        const mine = k.items.filter((i) => i.property === property && !i.current);
        return mine.length === 0 ? <></> : <div className="stack tight" data-testid="earlier-files"><span className="small" style={{ fontWeight: 500 }}>Earlier files</span>{mine.map((i) => (
          <div key={i.id} className="row between wrap small"><span>{i.filename} <span className="xs muted">{bytes(i.size_bytes)}, {stamp(i.created_at)}</span></span>
            {i.deleted_at ? <Badge>Deleted</Badge> : <span className="row">
              <button className="btn sm ghost icon" aria-label={`Download ${i.filename}`} onClick={() => run(() => open(ws, oid, i.id))}><Download size={13} /></button>
              {sure === i.id ? <button className="btn sm" disabled={busy} onClick={() => run(() => del(`${at}/attachments/${i.id}`), "File deleted").then((r) => { if (r) { setSure(null); kept.reload(); } })}>Delete for good</button>
                : <button className="btn sm ghost icon" aria-label={`Delete ${i.filename}`} onClick={() => setSure(i.id)}><Trash2 size={13} /></button>}</span>}
          </div>))}</div>;
      }}</Async>
      <p className="xs muted">The file is kept as it is. A search finds the words in a PDF, Word or text file. DataGram does not check it for viruses or answer questions from it. Whoever sees this property can download it.</p>
    </Modal>
  );
}
