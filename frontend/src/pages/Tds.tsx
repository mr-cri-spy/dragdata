import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { Copy, Download, FileUp, Mail, Trash2 } from "lucide-react";
import { API, ApiError, del, post, postFile, put } from "../api";
import { PageHead } from "../components/Shell";
import { NextStep, PartyRows, PasswordModal, soon, STEP, Totals, UnknownPanel, UploadModal, type Party, type ReadFile, type Report, type State, type Step } from "../components/tds";
import { Async, Badge, Empty, Field, Modal, Tabs, useAction, useApi } from "../components/ui";
import { stamp } from "../format";
import { useSession } from "../state";
import { day, KIND, many, money, secret, type Kind, type Preview } from "../tds";
import { ManyClients } from "./TdsMany";

interface Client extends Record<State | "ask" | "extra_sum", number> {
  id: string; name: string; customers: number; not_asked: number; unknown: number; fix_by: string | null; statement: string | null; example: boolean; put_right: number;
}
interface Todo { ws: string; client: string; can_edit: boolean; customer: string; year: string; ask: number; fix_by: string | null; next: Step; next_on: string | null; asked_at: string | null; times: number }

export function Tds() {
  const { ws = "" } = useParams();
  const [at, setTab] = useState<{ ws: string; tab: "company" | "clients" }>({ ws, tab: "company" });
  const tab = at.ws === ws ? at.tab : "company";
  return (
    <>
      <PageHead title="TDS Recovery" sub="Find the tax that customers kept back but that you cannot claim yet, and whom to ask for it." />
      <Tabs label="TDS Recovery" value={tab} onChange={(t) => setTab({ ws, tab: t })} tabs={[{ id: "company", label: "This company" }, { id: "clients", label: "All my clients" }]} />
      {tab === "company" ? <Company ws={ws} key={ws} /> : <Clients onOpen={() => setTab({ ws, tab: "company" })} />}
    </>
  );
}

function Company({ ws }: { ws: string }) {
  const { workspaces } = useSession();
  const canEdit = (workspaces.find((w) => w.id === ws)?.role ?? "viewer") !== "viewer";
  const base = `/workspaces/${ws}/cashflow/tds`;
  const report = useApi<Report>(base, [ws]);
  const [year, setYear] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const [asking, setAsking] = useState<Party | null>(null);
  const [upload, setUpload] = useState<{ kind: Kind; file: File; preview: Preview; password: string } | null>(null);
  const [locked, setLocked] = useState<{ kind: Kind; file: File; wrong: boolean } | null>(null);
  const { run, busy } = useAction();

  const choose = (kind: Kind, file: File, password = "") =>
    run(async () => {
      try {
        const preview = await postFile<Preview>(`${base}/files/preview?kind=${kind}&filename=${encodeURIComponent(file.name)}`, file, secret(password));
        setLocked(null);
        setUpload({ kind, file, preview, password });
      } catch (e) {
        if (!(e instanceof ApiError && e.status === 423)) throw e;
        setLocked({ kind, file, wrong: !!password });
      }
    });
  const change = (fn: () => Promise<unknown>, said: string) => run(fn, said).then((r) => { if (r) report.reload(); });

  return (
    <Async state={report}>
      {(d) => {
        const years = [...new Set([...d.files.map((f) => f.year), ...d.parties.map((p) => p.year)])].sort().reverse();
        const rows = d.parties.filter((p) => !year || p.year === year);
        const hasStatement = d.files.some((f) => f.kind === "statement");
        const example = d.files.length > 0 && d.files.every((f) => f.origin === "synthetic");
        return (
          <div className="stack loose">
            {example && <div className="cashflow-demo-note"><Badge tone="info">Example</Badge><span>A made-up company. Its files were read by the same steps as real ones.</span></div>}
            <FilesPanel files={d.files} invoices={d.invoices} example={example} ws={ws} canEdit={canEdit} busy={busy} onChoose={choose}
              onRemove={(f) => change(() => del(`${base}/files/${f.id}`), "Removed")}
              onDemo={() => change(() => post(`${base}/demo`), "Example loaded")} />
            {(hasStatement || d.parties.length > 0) && <>
              <Totals rows={rows} />
              {d.unknown.length > 0 && <UnknownPanel items={d.unknown} customers={d.customers} canEdit={canEdit} busy={busy}
                onLink={(tan, customer) => change(() => put(`${base}/deductors/${tan}`, { customer }), "Saved")} />}
              <section className="panel">
                <div className="panel-head">
                  <h2>Customers</h2>
                  <div className="row wrap">
                    <select className="input" aria-label="Tax year" value={year} onChange={(e) => setYear(e.target.value)}>
                      <option value="">All tax years</option>
                      {years.map((y) => <option key={y}>{y}</option>)}
                    </select>
                    <a className="btn" href={`${API}${base}/report.xlsx`} download="tds-recovery.xlsx"><Download /> Working paper</a>
                  </div>
                </div>
                {rows.length === 0 ? <Empty title="No TDS found yet">Add the TDS ledger of your books, or invoices and receipts on the <Link to={`/w/${ws}/cashflow`}>CashFlow page</Link>.</Empty> : (
                  <div className="table-wrap"><table className="data">
                    <thead><tr><th>Customer</th><th>Tax year</th><th className="num">Ask for</th><th>Correct by</th><th className="num">Found</th><th className="num">Too early</th><th className="num">Not in books</th><th>Next</th></tr></thead>
                    <tbody>{rows.map((p) => {
                      const id = `${p.key}|${p.year}`;
                      return <PartyRows key={id} p={p} open={open === id} canEdit={canEdit} onOpen={() => setOpen(open === id ? null : id)} onAsk={() => setAsking(p)}
                        onUnlink={(tan) => change(() => del(`${base}/deductors/${tan}`), "Undone")} />;
                    })}</tbody>
                  </table></div>
                )}
              </section>
              {d.ignored.length > 0 && <p className="small muted">Not customers: {d.ignored.map((i) => <span key={i.tan}>{i.name} ({i.tan}) {canEdit && <button className="btn ghost sm" disabled={busy} onClick={() => change(() => del(`${base}/deductors/${i.tan}`), "Undone")}>Undo</button>} </span>)}</p>}
              <p className="xs muted">This is a comparison of files and not tax advice. The last day to correct follows the two-year rule of the Income-tax Act 2025. Check it with your accountant before you rely on it.</p>
            </>}
            {upload && <UploadModal {...upload} onClose={() => setUpload(null)} busy={busy} example={example} onSave={(madeOn) => run(
              () => postFile(`${base}/files?${new URLSearchParams({ kind: upload.kind, filename: upload.file.name, skip_unread: String(upload.preview.unread_count > 0), over: upload.preview.replaces.map((r) => r.id).join(","), ...(madeOn && { made_on: madeOn }) })}`, upload.file, secret(upload.password)), "File read")
              .then((r) => { if (r) { setUpload(null); report.reload(); } })} />}
            {locked && <PasswordModal {...locked} busy={busy} onClose={() => setLocked(null)} onOpen={(password) => choose(locked.kind, locked.file, password)} />}
            {asking && <AskModal base={base} party={asking} onClose={() => setAsking(null)} onDone={() => { setAsking(null); report.reload(); }} />}
          </div>
        );
      }}
    </Async>
  );
}

function FilesPanel({ files, invoices, example, ws, canEdit, busy, onChoose, onRemove, onDemo }: {
  files: ReadFile[]; invoices: number; example: boolean; ws: string; canEdit: boolean; busy: boolean; onChoose: (k: Kind, f: File) => void; onRemove: (f: ReadFile) => void; onDemo: () => void;
}) {
  const input = useRef<HTMLInputElement>(null);
  const [kind, setKind] = useState<Kind>("statement");
  const pick = (k: Kind) => { setKind(k); input.current?.click(); };
  return (
    <section className="panel">
      <div className="panel-head">
        <h2>Files</h2>
        {canEdit && <div className="row wrap">
          {files.length === 0 && <button className="btn" disabled={busy} onClick={onDemo}>Load an example</button>}
          <button className="btn" disabled={busy} onClick={() => pick("books")}><FileUp /> Add TDS from the books</button>
          <button className="btn primary" disabled={busy} onClick={() => pick("statement")}><FileUp /> Add tax credit statement</button>
        </div>}
      </div>
      <input ref={input} type="file" accept=".zip,.txt,.csv,.tsv,.xlsx,.xlsm" style={{ display: "none" }} aria-label="Choose a file" data-testid="tds-file"
        onChange={(e) => { const f = e.target.files?.[0]; if (f) onChoose(kind, f); e.target.value = ""; }} />
      {files.length > 0 && <div className="table-wrap"><table className="data">
        <thead><tr><th>File</th><th>Kind</th><th>Tax year</th><th>As of</th><th className="num">Lines</th><th className="num">TDS</th><th /></tr></thead>
        <tbody>{files.map((f) => <tr key={f.id}>
          <td>{f.source_file}</td><td>{KIND[f.kind]}</td><td>{f.year}</td><td className="nowrap">{f.kind === "statement" ? day(f.made_on) : ""}</td>
          <td className="num">{f.lines}{f.unread > 0 && <div className="xs muted">{f.unread} left out</div>}</td><td className="num">{money(f.tds)}</td>
          <td className="num">{canEdit && <button className="btn ghost icon sm" disabled={busy} aria-label={`Remove ${f.source_file} of ${f.year}`} onClick={() => onRemove(f)}><Trash2 /></button>}</td>
        </tr>)}</tbody>
      </table></div>}
      <div className="panel-body small muted">
        <p><strong>Tax credit statement:</strong> Form 26AS, or Form 168 from tax year 2026-27. Download it as text from the tax site. The zip file can be added as it is.</p>
        <p><strong>TDS from the books:</strong> your TDS receivable ledger, for example from Tally, as Excel or CSV with a date, a customer and an amount.</p>
        <p>{example ? `Short payments on the ${many(invoices, "invoice")} of the example are used as well. The example is kept apart from your CashFlow data, and goes when you add or remove a file.` : invoices ? `Short payments on the ${many(invoices, "invoice")} of the CashFlow page are used as well.` : <>Invoices and receipts on the <Link to={`/w/${ws}/cashflow`}>CashFlow page</Link> also show TDS that nobody booked.</>}</p>
      </div>
    </section>
  );
}

function AskModal({ base, party, onClose, onDone }: { base: string; party: { customer: string; year: string }; onClose: () => void; onDone: () => void }) {
  const state = useApi<{ subject: string; message: string; email: string; signature: string; amount: number; letter_id: string; maybe: { tan: string; name: string }[] }>(`${base}/letter?customer=${encodeURIComponent(party.customer)}&year=${party.year}`, []);
  const [edited, setEdited] = useState<{ subject: string; message: string; email: string; signature: string } | null>(null);
  const { run, busy } = useAction();
  const now = edited ?? state.data;
  const text = now && now.message + (now.signature.trim() ? `\n${now.signature.trim()}` : "");
  const mail = useMemo(() => now && `mailto:${now.email.split(",").map((a) => encodeURIComponent(a.trim())).filter(Boolean).join(",")}?subject=${encodeURIComponent(now.subject)}&body=${encodeURIComponent(text!.replace(/\n/g, "\r\n"))}`, [now, text]);
  return (
    <Modal title={`Letter to ${party.customer}`} wide onClose={onClose} footer={<>
      <button className="btn" disabled={busy || !now} onClick={() => run(async () => { await navigator.clipboard.writeText(`${now!.subject}\n\n${text}`); return true; }, "Copied")}><Copy /> Copy</button>
      {mail && <a className="btn" href={mail}><Mail /> Open in email</a>}
      <button className="btn primary" disabled={busy || !now} onClick={() => run(() => post(`${base}/asked`, { customer: party.customer, year: party.year, note: now!.subject, amount: state.data!.amount, letter_id: state.data!.letter_id, 
        ...(now!.email !== state.data!.email && { email: now!.email }), ...(now!.signature !== state.data!.signature && { signature: now!.signature }) }), "Kept that you asked").then((r) => r && onDone())}>I have sent it</button>
    </>}>
      <Async state={state}>{(d) => now && <>
        {d.maybe.length > 0 && <div className="note-box">The statement shows an equal sum from {d.maybe.map((m) => m.name).join(" and ")}. Check whether this is the same customer before you write.</div>}
        <Field label="Email of the customer"><input className="input" type="email" multiple maxLength={500} placeholder="accounts@customer.example" value={now.email} onChange={(e) => setEdited({ ...now, email: e.target.value })} /></Field>
        <Field label="Subject"><input className="input" value={now.subject} onChange={(e) => setEdited({ ...now, subject: e.target.value })} /></Field>
        <Field label="Message"><textarea className="input" rows={16} value={now.message} onChange={(e) => setEdited({ ...now, message: e.target.value })} /></Field>
        <Field label="Your name and firm"><textarea className="input" rows={2} maxLength={500} value={now.signature} onChange={(e) => setEdited({ ...now, signature: e.target.value })} /></Field>
        {mail && mail.length > 1900 && <p className="small">This letter is long, and some mail programs cut long ones off. If yours does, use Copy.</p>}
        <p className="small muted">The PAN is not kept here. Add it if the customer needs it. DataGram sends nothing itself. “I have sent it” keeps the date, the email address for this customer, and your name for all your letters.</p>
      </>}</Async>
    </Modal>
  );
}

function Clients({ onOpen }: { onOpen: () => void }) {
  const state = useApi<{ items: Client[]; closed: number; waiting: number; todo: Todo[]; todo_count: number }>("/tds/clients", []);
  const { data: list, reload } = state;
  useEffect(() => { if (list?.waiting) reload(); }, [list, reload]);  // each answer works out some more of them
  const [adding, setAdding] = useState(false);
  return <div className="stack loose">
    <div className="row wrap"><button className="btn primary" onClick={() => setAdding(true)}><FileUp /> Add many clients</button>
      <span className="small muted">Choose the tax credit statements and TDS ledgers of all of them at once.</span></div>
    {adding && <ManyClients onClose={() => { setAdding(false); state.reload(); }} />}
    {state.data && state.error && <div className="note-box" role="alert">The list could not be brought up to date. {state.error} <button className="btn sm" onClick={reload}>Try again</button></div>}
    <Async state={{ ...state, error: state.data ? null : state.error }}>{(d) => d.items.length === 0 && d.closed > 0 ? (
      <Empty title="You may not see these clients">{many(d.closed, "client")} with TDS files cannot be shown, because you may see only a part of the records there.</Empty>
    ) : d.items.length === 0 ? (
      <Empty title="No client has a TDS file yet">Add their tax credit statements here, or one by one in a workspace of each client.</Empty>
    ) : (
      <div className="stack loose">
      {d.waiting > 0 && <div className="note-box" role="status">Working out {many(d.waiting, "more client")}. The sums below are not complete yet.</div>}
      {d.todo.length > 0 && <FollowUps rows={d.todo} count={d.todo_count} onOpen={onOpen} onSent={state.reload} />}
      <section className="panel" data-testid="tds-clients">
        <div className="panel-head"><div><h2>{money(d.items.reduce((s, c) => s + c.ask, 0))} to ask for</h2><span className="small muted">{many(d.items.length, "client")}, one workspace each</span></div></div>
        <div className="table-wrap"><table className="data">
          <thead><tr><th>Client</th><th className="num">Ask for</th><th>Correct by</th><th className="num">Customers</th><th className="num">Not asked yet</th><th className="num">Unknown names</th><th className="num">Found</th><th className="num">Put right</th><th>Statement of</th></tr></thead>
          <tbody>{d.items.map((c) => <tr key={c.id}>
            <td><Link to={`/w/${c.id}/tds`} onClick={onOpen}>{c.name}</Link> {c.example && <Badge tone="info">Example</Badge>}</td>
            <td className="num"><strong>{c.ask ? money(c.ask) : "–"}</strong></td>
            <td className="nowrap">{c.fix_by ? <Badge tone={soon(c.fix_by) ? "bad" : ""}>{day(c.fix_by)}</Badge> : ""}</td>
            <td className="num">{c.customers}</td><td className="num">{c.not_asked}</td><td className="num">{c.unknown}</td><td className="num">{money(c.found)}</td><td className="num">{c.put_right ? money(c.put_right) : "–"}</td>
            <td className="nowrap">{day(c.statement)}</td>
          </tr>)}</tbody>
        </table></div>
        {d.closed > 0 && <p className="panel-body small muted">{many(d.closed, "more client")} not shown, because you may see only a part of the records there.</p>}
      </section>
      </div>
    )}</Async>
  </div>;
}

/** Every customer of every client that owes an answer, the most urgent first. */
function FollowUps({ rows, count, onOpen, onSent }: { rows: Todo[]; count: number; onOpen: () => void; onSent: () => void }) {
  const [step, setStep] = useState<Step | "">("");
  const [asking, setAsking] = useState<Todo | null>(null);
  const shown = rows.filter((r) => !step || r.next === step);
  return (
    <section className="panel" data-testid="tds-todo">
      <div className="panel-head">
        <div><h2>What to do next</h2><span className="small muted">A customer has three weeks to answer. A reminder is due when a statement made after that still does not show the tax.</span></div>
        <select className="input" aria-label="Next step" value={step} onChange={(e) => setStep(e.target.value as Step | "")}>
          <option value="">All ({rows.length})</option>
          {(Object.keys(STEP) as Step[]).map((k) => [k, rows.filter((r) => r.next === k).length] as const).filter(([, n]) => n > 0).map(([k, n]) => <option key={k} value={k}>{STEP[k][0]} ({n})</option>)}
        </select>
      </div>
      <div className="table-wrap"><table className="data">
        <thead><tr><th>Client</th><th>Customer</th><th>Tax year</th><th className="num">Ask for</th><th>Correct by</th><th>Last asked</th><th>Next</th></tr></thead>
        <tbody>{shown.map((r) => <tr key={`${r.ws}|${r.customer}|${r.year}`}>
          <td><Link to={`/w/${r.ws}/tds`} onClick={onOpen}>{r.client}</Link></td><td>{r.customer}</td><td>{r.year}</td><td className="num"><strong>{money(r.ask)}</strong></td>
          <td className="nowrap">{r.fix_by ? <Badge tone={soon(r.fix_by) ? "bad" : ""}>{day(r.fix_by)}</Badge> : "–"}</td>
          <td className="nowrap small">{r.asked_at ? `${stamp(r.asked_at)}${r.times > 1 ? `, ${r.times} times` : ""}` : "–"}</td>
          <td className="nowrap"><NextStep next={r.next} on={r.next_on} canEdit={r.can_edit} onAsk={() => setAsking(r)} /></td>
        </tr>)}</tbody>
      </table></div>
      {count > rows.length && <p className="panel-body small muted">The first {rows.length} of {count.toLocaleString("en-IN")}.</p>}
      {asking && <AskModal base={`/workspaces/${asking.ws}/cashflow/tds`} party={asking} onClose={() => setAsking(null)} onDone={() => { setAsking(null); onSent(); }} />}
    </section>
  );
}
