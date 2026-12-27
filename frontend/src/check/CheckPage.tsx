import { useEffect, useRef, useState } from "react";
import { Copy, Download, FileUp, Mail, ShieldCheck, Trash2 } from "lucide-react";
import { Mark } from "../components/Mark";
import { PartyRows, PasswordModal, Totals, UnknownPanel, UploadModal, type Party, type Report } from "../components/tds";
import { Badge, Empty, ErrorBox, Field, Modal, useAction } from "../components/ui";
import { day, KIND, money, type Kind, type Preview } from "../tds";
import { CheckError, Engine, type Status } from "./engine";

type Checked = Report & { owner: string };
interface Chosen { kind: Kind; file: File; password: string }
const today = () => new Date().toLocaleDateString("en-CA");

function save(name: string, content: BlobPart, type: string) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([content], { type }));
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 10_000);
}

/** TDS recovery for one company, without an account. The files are read in this browser and are sent nowhere. */
export function CheckPage() {
  const engine = useRef<Engine>(null);
  const [status, setStatus] = useState<Status>({ state: "loading", said: "Starting" });
  const [report, setReport] = useState<Checked | null>(null);
  const [locked, setLocked] = useState<(Chosen & { wrong: boolean }) | null>(null);
  const [looked, setLooked] = useState<(Chosen & { preview: Preview & { other_owner: string } }) | null>(null);
  const [refused, setRefused] = useState<(Chosen & { said: string }) | null>(null);
  const [layout, setLayout] = useState<string | null>(null);
  const [last, setLast] = useState<Chosen | null>(null);
  const [asking, setAsking] = useState<Party | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [tries, setTries] = useState(0);
  const { run, busy } = useAction();
  useEffect(() => {
    setStatus({ state: "loading", said: "Starting" });
    const e = new Engine(setStatus);
    engine.current = e;
    return () => e.stop();
  }, [tries]);

  const ask = <T,>(name: string, args: object = {}, file?: File) => engine.current!.ask<T>(name, args, file);
  const show = async () => setReport(await ask<Checked>("report", { today: today() }));
  const change = (name: string, args: object = {}) => run(async () => { await ask(name, args); await show(); return true; });

  const choose = (kind: Kind, file: File, password = "") => run(async () => {
    const chosen = { kind, file, password };
    setRefused(null);
    setLast(chosen);
    try {
      const preview = await ask<Preview & { other_owner: string }>("look", { kind, filename: file.name, password }, file);
      setLocked(null);
      setLooked({ ...chosen, preview });
    } catch (e) {
      if (e instanceof CheckError && e.code === "PASSWORD") return setLocked({ ...chosen, wrong: !!password });
      setLocked(null);
      setRefused({ ...chosen, said: (e as Error).message });
    }
  });
  const hide = (c: Chosen) => run(async () => setLayout(await ask<string>("layout", { kind: c.kind, filename: c.file.name, password: c.password }, c.file)));

  const ready = status.state === "ready";
  const files = report?.files ?? [];
  const example = files.length > 0 && files.every((f) => f.origin === "synthetic");
  const has = (k: Kind) => files.some((f) => f.kind === k);
  return (
    <main className="content stack loose" style={{ margin: "0 auto", maxWidth: 1180 }}>
      <header className="page-head"><div>
        <div className="row" style={{ gap: 10, marginBottom: 16 }}><Mark size={26} /><strong>DataGram</strong><Badge>Free TDS check</Badge></div>
        <h1>Find TDS that customers kept back but that you cannot claim yet</h1>
        <p>Choose the Form 26AS and the TDS ledger of one company. You see which customers to write to, for how much, and until when they can correct it.</p>
      </div></header>

      <section className="panel" data-testid="check-status"><div className="panel-body row" style={{ alignItems: "flex-start" }}>
        <ShieldCheck size={20} aria-hidden style={{ flex: "none", color: "var(--accent)" }} />
        <div className="stack tight">
          <strong>Your files stay on this computer</strong>
          <span className="small muted">They are read inside your browser and are not uploaded. You can check this: when the page is ready, switch off your internet, and then choose your files. Closing the page forgets everything.</span>
          <span className="small" role="status">{ready ? <Badge tone="ok">Ready, also without internet</Badge> : status.state === "loading" ? <span className="muted">{status.said}…</span> : ""}</span>
          {status.state === "broken" && <ErrorBox error={`${status.said}. A recent Chrome, Edge, Firefox or Safari is needed.`} onRetry={() => { setReport(null); setTries(tries + 1); }} />}
        </div>
      </div></section>

      <section className="panel">
        <div className="panel-head">
          <h2>{report?.owner ? `Files of ${report.owner}` : "Files"}</h2>
          <div className="row wrap">
            {files.length === 0 && <button className="btn" disabled={!ready || busy} onClick={() => change("example", { today: today() })}>Show an example</button>}
            <Pick kind="statement" text="1. Form 26AS" primary={!has("statement") || example} disabled={!ready || busy} onChoose={choose} />
            <Pick kind="books" text="2. TDS ledger" primary={has("statement") && !has("books")} disabled={!ready || busy} onChoose={choose} />
          </div>
        </div>
        {files.length > 0 && <div className="table-wrap"><table className="data">
          <thead><tr><th>File</th><th>Kind</th><th>Tax year</th><th>As of</th><th className="num">Lines</th><th className="num">TDS</th><th /></tr></thead>
          <tbody>{files.map((f) => <tr key={f.id}>
            <td>{f.source_file}</td><td>{KIND[f.kind]}</td><td>{f.year}</td><td className="nowrap">{f.kind === "statement" ? day(f.made_on) : ""}</td>
            <td className="num">{f.lines}{f.unread > 0 && <div className="xs muted">{f.unread} left out</div>}</td><td className="num">{money(f.tds)}</td>
            <td className="num"><button className="btn ghost icon sm" disabled={busy} aria-label={`Remove ${f.source_file} of ${f.year}`} onClick={() => change("drop", { id: f.id })}><Trash2 /></button></td>
          </tr>)}</tbody>
        </table></div>}
        <div className="panel-body small muted stack tight">
          {example && <p>This is a made-up company. It goes when you choose a file of your own.</p>}
          <p><strong>Form 26AS</strong> (Form 168 from tax year 2026-27): download it as text from the tax site. Choose the zip file as it is. Several years can be added one after the other.</p>
          <p><strong>TDS ledger:</strong> the TDS receivable ledger from Tally or another program, as Excel or CSV, with a date, a customer and an amount.</p>
          {last && !refused && <p>Was a file read wrongly? <button className="btn ghost sm" disabled={busy} onClick={() => hide(last)}>Show the layout of {last.file.name}</button></p>}
        </div>
        {refused && <div className="panel-body stack"><ErrorBox error={`${refused.file.name}: ${refused.said}`} />
          <p className="small">You can help us to read this kind of file. The layout shows the headings and hides names and numbers. <button className="btn sm" disabled={busy} onClick={() => hide(refused)}>Show the layout</button></p></div>}
      </section>

      {report && files.length > 0 && <>
        {!has("books") && <div className="note-box">Now add the TDS ledger. Without it, only what the customers reported is known.</div>}
        {!has("statement") && <div className="note-box">Now add the Form 26AS, to see what is missing in it.</div>}
        <Totals rows={report.parties} />
        {report.unknown.length > 0 && has("books") && <UnknownPanel items={report.unknown} customers={report.customers} canEdit busy={busy} onLink={(tan, customer) => change("link", { tan, customer })} />}
        <section className="panel">
          <div className="panel-head"><h2>Customers</h2>
            <button className="btn" disabled={busy} onClick={() => run(async () => save("tds-check.xlsx", Uint8Array.from(atob(await ask<string>("paper", { today: today() })), (c) => c.charCodeAt(0)), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))}><Download /> Working paper</button>
          </div>
          {report.parties.length === 0 ? <Empty title="No customer yet">Add the TDS ledger to see the customers.</Empty> : <div className="table-wrap"><table className="data">
            <thead><tr><th>Customer</th><th>Tax year</th><th className="num">Ask for</th><th>Correct by</th><th className="num">Found</th><th className="num">Too early</th><th className="num">Not in books</th><th>Next</th></tr></thead>
            <tbody>{report.parties.map((p) => {
              const id = `${p.key}|${p.year}`;
              return <PartyRows key={id} p={p} open={open === id} canEdit onOpen={() => setOpen(open === id ? null : id)} onAsk={() => setAsking(p)} onUnlink={(tan) => change("link", { tan })} />;
            })}</tbody>
          </table></div>}
        </section>
        {report.ignored.length > 0 && <p className="small muted">Not customers: {report.ignored.map((i) => <span key={i.tan}>{i.name} ({i.tan}) <button className="btn ghost sm" disabled={busy} onClick={() => change("link", { tan: i.tan })}>Undo</button> </span>)}</p>}
        <p className="xs muted">This is a comparison of files and not tax advice. The last day to correct follows the two-year rule of the Income-tax Act 2025. Check it before you rely on it.</p>
      </>}

      {locked && <PasswordModal {...locked} busy={busy} onClose={() => setLocked(null)} onOpen={(password) => choose(locked.kind, locked.file, password)} />}
      {looked && <UploadModal {...looked} example={example} busy={busy} onClose={() => setLooked(null)}
        onSave={(madeOn) => change("take", { today: today(), made_on: madeOn }).then((r) => { if (r) setLooked(null); })}>
        {looked.preview.other_owner && !example && <div className="note-box">The statement that is here already is of {looked.preview.other_owner}. This page checks one company at a time.</div>}
        {looked.preview.unread_count > 0 && <p className="small"><button className="btn sm" disabled={busy} onClick={() => hide(looked)}>Show the layout of this file</button> It hides names and numbers, and helps us to read the lines that are left out.</p>}
      </UploadModal>}
      {asking && <Letter party={asking} load={() => ask("letter", { key: asking.key, year: asking.year, today: today() })} onClose={() => setAsking(null)} />}
      {layout !== null && <LayoutModal text={layout} onClose={() => setLayout(null)} />}
    </main>
  );
}

function Pick({ kind, text, primary, disabled, onChoose }: { kind: Kind; text: string; primary: boolean; disabled: boolean; onChoose: (k: Kind, f: File) => void }) {
  const input = useRef<HTMLInputElement>(null);
  return <>
    <button className={primary ? "btn primary" : "btn"} disabled={disabled} onClick={() => input.current?.click()}><FileUp /> {text}</button>
    <input ref={input} type="file" accept=".zip,.txt,.csv,.tsv,.xlsx,.xlsm" style={{ display: "none" }} aria-label={text} data-testid={`check-${kind}`}
      onChange={(e) => { const f = e.target.files?.[0]; if (f) onChoose(kind, f); e.target.value = ""; }} />
  </>;
}

function Letter({ party, load, onClose }: { party: Party; load: () => Promise<{ subject: string; message: string; maybe: { name: string }[] }>; onClose: () => void }) {
  const [now, setNow] = useState<Awaited<ReturnType<typeof load>> | null>(null);
  const [error, setError] = useState("");
  const { run } = useAction();
  useEffect(() => {
    load().then(setNow, (e: Error) => setError(e.message));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const mail = now && `mailto:?subject=${encodeURIComponent(now.subject)}&body=${encodeURIComponent(now.message.replace(/\n/g, "\r\n"))}`;
  return (
    <Modal title={`Letter to ${party.customer}`} wide onClose={onClose} footer={now && <>
      <button className="btn" onClick={() => run(() => navigator.clipboard.writeText(`${now.subject}\n\n${now.message}`), "Copied")}><Copy /> Copy</button>
      <a className="btn primary" href={mail!}><Mail /> Open in email</a>
    </>}>
      {error && <ErrorBox error={error} />}
      {now && <>
        {now.maybe.length > 0 && <div className="note-box">The statement shows an equal sum from {now.maybe.map((m) => m.name).join(" and ")}. Check whether this is the same customer before you write.</div>}
        <Field label="Subject"><input className="input" value={now.subject} onChange={(e) => setNow({ ...now, subject: e.target.value })} /></Field>
        <Field label="Message"><textarea className="input" rows={16} value={now.message} onChange={(e) => setNow({ ...now, message: e.target.value })} /></Field>
        {mail!.length > 1900 && <p className="small">This letter is long, and some mail programs cut long ones off. If yours does, use Copy.</p>}
      </>}
    </Modal>
  );
}

function LayoutModal({ text, onClose }: { text: string; onClose: () => void }) {
  const { run } = useAction();
  return (
    <Modal title="Layout of the file" wide onClose={onClose} footer={<>
      <button className="btn" onClick={() => save("file-layout.txt", text, "text/plain")}><Download /> Save</button>
      <button className="btn primary" onClick={() => run(() => navigator.clipboard.writeText(text), "Copied")}><Copy /> Copy</button>
    </>}>
      <p>Every name is <code>Aaa</code> and every digit is <code>9</code>. Only words that tax files use for their headings are kept. Read it before you send it. It goes nowhere by itself: copy it, and send it to the person who gave you this page.</p>
      <textarea className="input mono" rows={18} readOnly value={text} aria-label="Layout" style={{ whiteSpace: "pre", overflow: "auto" }} />
    </Modal>
  );
}
