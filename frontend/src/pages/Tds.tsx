import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { Copy, Download, FileUp, Mail, Trash2 } from "lucide-react";
import { API, ApiError, del, post, postFile, put } from "../api";
import { PageHead } from "../components/Shell";
import { Async, Badge, describeLocation, Empty, Field, Modal, Tabs, useAction, useApi } from "../components/ui";
import { stamp } from "../format";
import { useSession } from "../state";
import { day, KIND, many, money, secret, type Kind, type Preview } from "../tds";
import { ManyClients } from "./TdsMany";

type State = "missing" | "not_final" | "refresh" | "unread" | "early" | "no_statement" | "found";
type Step = "remind" | "write" | "check" | "wait" | "too_late";
interface Credit { tan: string; name: string; section: string; section_name: string; date: string; status: string; tds: number; deposited: number; problem: string; file: string; at: Record<string, unknown>; less: { file: string; at: Record<string, unknown> }[] }
interface Item {
  date: string; tds: number; invoice: string; from: "books" | "short_payment"; why: string; state: State; reason: string; quarter: number;
  report_due: string; fix_by: string; credits: Credit[]; evidence: { file: string; at: Record<string, unknown> | null }[];
}
interface Party extends Record<State, number> {
  customer: string; key: string; year: string; ask: number; extra_sum: number; too_late: number; fix_by: string | null; items: Item[]; extra: Credit[];
  deductors: { tan: string; how: "person" | "name" }[]; maybe: { tan: string; name: string }[]; asked: { asked_at: string; amount: number; by: string | null }[]; next: Step | ""; next_on: string | null; put_right: number;
}
interface Unknown { tan: string; name: string; tds: number; lines: number; years: string[]; problem: string; maybe: { customer: string; equal_sums: number; shared_words: number }[] }
interface ReadFile { id: string; kind: Kind; year: string; source_file: string; origin: string; made_on: string | null; lines: number; tds: number; unread: number }
interface Report {
  parties: Party[]; unknown: Unknown[]; ignored: { tan: string; name: string }[]; customers: string[]; files: ReadFile[]; invoices: number;
  totals: Record<State | "ask" | "extra_sum", number>;
}
interface Client extends Record<State | "ask" | "extra_sum", number> {
  id: string; name: string; customers: number; not_asked: number; unknown: number; fix_by: string | null; statement: string | null; example: boolean; put_right: number;
}
interface Todo { ws: string; client: string; can_edit: boolean; customer: string; year: string; ask: number; fix_by: string | null; next: Step; next_on: string | null; asked_at: string | null; times: number }

const STATE: Record<State, [string, string]> = {
  missing: ["Not reported", "bad"], not_final: ["Reported, not final", "warn"], refresh: ["Get a newer statement", "warn"],
  unread: ["Lines cannot be read", "warn"], early: ["Not due yet", ""], no_statement: ["No statement read", ""], found: ["Found", "ok"],
};
const STEP: Record<Step, [string, string]> = {
  remind: ["Send a reminder", "bad"], write: ["Write a letter", "warn"], check: ["Get a newer statement", "warn"], wait: ["Wait", ""], too_late: ["Too late to correct", ""],
};
/** The quarter's window closes within about four months. */
const soon = (d: string | null) => !!d && new Date(d).getTime() - Date.now() < 120 * 86_400_000;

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
        const sum = (k: State | "ask" | "extra_sum") => rows.reduce((s, p) => s + p[k], 0);
        const ask = rows.filter((p) => p.ask > 0);
        const nearest = ask.map((p) => p.fix_by).filter((x): x is string => !!x).sort()[0] ?? null;
        const hasStatement = d.files.some((f) => f.kind === "statement");
        const example = d.files.length > 0 && d.files.every((f) => f.origin === "synthetic");
        return (
          <div className="stack loose">
            {example && <div className="cashflow-demo-note"><Badge tone="info">Example</Badge><span>A made-up company. Its files were read by the same steps as real ones.</span></div>}
            <FilesPanel files={d.files} invoices={d.invoices} example={example} ws={ws} canEdit={canEdit} busy={busy} onChoose={choose}
              onRemove={(f) => change(() => del(`${base}/files/${f.id}`), "Removed")}
              onDemo={() => change(() => post(`${base}/demo`), "Example loaded")} />
            {(hasStatement || d.parties.length > 0) && <>
              <div className="metrics" data-testid="tds-totals">
                <div className={`metric ${sum("ask") ? "bad" : ""}`}><div className="v">{money(sum("ask"))}</div><div className="l">To ask customers for</div><div className="d">{many(ask.length, "customer")}{nearest ? `, first by ${day(nearest)}` : ""}</div></div>
                <div className="metric"><div className="v">{money(sum("found"))}</div><div className="l">Found in the statement</div><div className="d">Ready to claim</div></div>
                <div className="metric"><div className="v">{money(sum("refresh") + sum("unread") + sum("early") + sum("no_statement"))}</div><div className="l">Too early to say</div><div className="d">Not due yet, or a newer or complete statement is needed</div></div>
                <div className="metric"><div className="v">{money(sum("extra_sum"))}</div><div className="l">Not in your books</div><div className="d">Customers reported it, your books do not show it</div></div>
              </div>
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

function PasswordModal({ file, wrong, busy, onClose, onOpen }: { file: File; wrong: boolean; busy: boolean; onClose: () => void; onOpen: (password: string) => void }) {
  const [password, setPassword] = useState("");
  return (
    <Modal title="Password of the zip file" onClose={onClose} footer={<>
      <button className="btn" onClick={onClose}>Cancel</button>
      <button className="btn primary" type="submit" form="tds-password" disabled={busy || !password}>Open</button>
    </>}>
      <form id="tds-password" className="stack" onSubmit={(e) => { e.preventDefault(); if (password) onOpen(password); }}>
        <p><strong>{file.name}</strong></p>
        {wrong && <div className="note-box">This password does not open the file.</div>}
        <Field label="Password"><input className="input" autoFocus autoComplete="off" value={password} onChange={(e) => setPassword(e.target.value.trim())} /></Field>
        <p className="small muted">For a file from the tax site it is usually the date of birth, or for a company the date of incorporation, as eight digits: 1 April 2010 is 01042010. It opens the file once and is not kept.</p>
      </form>
    </Modal>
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

function UploadModal({ kind, preview: p, example, busy, onClose, onSave }: { kind: Kind; preview: Preview; example: boolean; busy: boolean; onClose: () => void; onSave: (madeOn: string) => void }) {
  const [madeOn, setMadeOn] = useState("");
  const needsDay = kind === "statement" && !p.made_on;
  const today = new Date().toLocaleDateString("en-CA");
  return (
    <Modal title={KIND[kind]} onClose={onClose} footer={<>
      <button className="btn" onClick={onClose}>Cancel</button>
      <button className="btn primary" disabled={busy || p.years.length === 0 || (needsDay && !madeOn)} onClick={() => onSave(madeOn)}>{p.unread_count ? `Use it without ${many(p.unread_count, "line")}` : "Use this file"}</button>
    </>}>
      <p><strong>{p.filename}</strong></p>
      {p.owner && <p>It is the statement of <strong>{p.owner}</strong>. Check that this is the right company.</p>}
      <p>{many(p.lines, "line")} of {many(p.customers, "customer")} with TDS of {money(p.tds)}{p.years.length ? `, for ${p.years.join(", ")}` : ""}{p.made_on ? `, made on ${day(p.made_on)}` : ""}.</p>
      {p.notes.map((n) => <p key={n} className="small muted">{n}.</p>)}
      {needsDay && <>
        <Field label="On which day was it downloaded?"><input className="input" type="date" max={today} value={madeOn} onChange={(e) => setMadeOn(e.target.value)} /></Field>
        <p className="small muted">The file does not say it. The day decides which reports could be in it.</p>
      </>}
      {example && <p className="small">The example goes when you use this file.</p>}
      {!example && p.replaces.map((r) => <p key={r.year} className="small">It takes the place of {r.source_file} for {r.year} ({many(r.lines, "line")}).</p>)}
      {p.unread_count > 0 && <div className="note-box"><p>{many(p.unread_count, "line")} cannot be read:</p><ul>{p.unread.map((u) => <li key={u}>{u}</li>)}</ul>{kind === "statement" && <p>If you use it without them, nothing of these years counts as not reported, because it may be in those lines.</p>}</div>}
      <p className="small muted">The PAN and the address in the file are not kept.</p>
    </Modal>
  );
}

function UnknownPanel({ items, customers, canEdit, busy, onLink }: { items: Unknown[]; customers: string[]; canEdit: boolean; busy: boolean; onLink: (tan: string, customer: string) => void }) {
  const [chosen, setChosen] = useState<Record<string, string>>({});
  return (
    <section className="panel" data-testid="tds-unknown">
      <div className="panel-head"><div><h2>Who are these?</h2><span className="small muted">The statement names them, and your books have no customer of that name. Say who they are before you write to anyone.</span></div></div>
      <div className="table-wrap"><table className="data">
        <thead><tr><th>Name in the statement</th><th className="num">TDS</th><th>May be</th>{canEdit && <th>Your customer</th>}</tr></thead>
        <tbody>{items.map((u) => {
          const value = chosen[u.tan] ?? (u.maybe[0]?.equal_sums ? u.maybe[0].customer : "");
          return <tr key={u.tan}>
            <td>{u.name}<div className="xs muted">{u.tan}, {u.years.join(", ")}</div></td>
            <td className="num">{money(u.tds)}</td>
            <td className="small">{u.maybe.length === 0 ? "–" : u.maybe.map((m) => <div key={m.customer}>{m.customer}<span className="muted"> ({m.equal_sums ? many(m.equal_sums, "equal sum") : "similar name"})</span></div>)}</td>
            {canEdit && <td><div className="row wrap">
              <select className="input" style={{ maxWidth: 220 }} aria-label={`Customer for ${u.name}`} value={value} onChange={(e) => setChosen({ ...chosen, [u.tan]: e.target.value })}>
                <option value="">Choose</option>{customers.map((c) => <option key={c}>{c}</option>)}
              </select>
              <button className="btn sm" disabled={busy || !value} onClick={() => onLink(u.tan, value)}>Same customer</button>
              <button className="btn ghost sm" disabled={busy} onClick={() => onLink(u.tan, "")}>Not a customer</button>
            </div></td>}
          </tr>;
        })}</tbody>
      </table></div>
    </section>
  );
}

function PartyRows({ p, open, canEdit, onOpen, onAsk, onUnlink }: { p: Party; open: boolean; canEdit: boolean; onOpen: () => void; onAsk: () => void; onUnlink: (tan: string) => void }) {
  const early = p.refresh + p.unread + p.early + p.no_statement;
  return <>
    <tr>
      <td><button className="btn ghost sm" aria-expanded={open} onClick={onOpen}>{open ? "▾" : "▸"} {p.customer}</button></td>
      <td>{p.year}</td>
      <td className="num"><strong>{p.ask ? money(p.ask) : "–"}</strong></td>
      <td className="nowrap">{p.fix_by ? <Badge tone={soon(p.fix_by) ? "bad" : ""}>{day(p.fix_by)}</Badge> : ""}{p.too_late > 0 && <Badge tone="bad">{many(p.too_late, "sum")} too late</Badge>}</td>
      <td className="num">{p.found ? money(p.found) : "–"}</td><td className="num">{early ? money(early) : "–"}</td><td className="num">{p.extra_sum ? money(p.extra_sum) : "–"}</td>
      <td className="nowrap"><NextStep next={p.next} on={p.next_on} canEdit={canEdit} onAsk={onAsk} />{p.put_right > 0 && <Badge tone="ok">{money(p.put_right)} put right</Badge>}</td>
    </tr>
    {open && <tr><td colSpan={8}>
      <div className="stack">
        {p.maybe.length > 0 && <div className="note-box">The statement shows an equal sum from {p.maybe.map((m) => m.name).join(" and ")}. Check above whether this is the same customer before you write.</div>}
        <table className="data">
          <thead><tr><th>Result</th><th>Invoice</th><th>Date</th><th className="num">TDS</th><th>Why</th><th>Where it is from</th></tr></thead>
          <tbody>
            {p.items.map((i, n) => <tr key={n}>
              <td><Badge tone={STATE[i.state][1]}>{STATE[i.state][0]}</Badge></td>
              <td>{i.invoice || "–"}</td><td className="nowrap">{day(i.date)} (Q{i.quarter})</td><td className="num">{money(i.tds)}</td>
              <td className="small">{i.reason && <div>{i.reason}.</div>}{i.from === "short_payment" && <div>Not in the books as TDS. The payment was short by {i.why}.</div>}{(i.state === "missing" || i.state === "not_final") && <div className="muted">Can be corrected until {day(i.fix_by)}.</div>}</td>
              <td className="xs muted">{[...i.evidence, ...i.credits.flatMap((c) => [c, ...c.less])].map((e, k) => <div key={k}>{e.file}{e.at ? `, ${describeLocation(e.at)}` : ""}</div>)}</td>
            </tr>)}
            {p.extra.map((c, n) => <tr key={`x${n}`}>
              <td><Badge tone="info">Not in your books</Badge></td><td>–</td><td className="nowrap">{day(c.date)}</td><td className="num">{money(c.tds)}</td>
              <td className="small">{c.section_name}. The customer reported this{c.problem ? `, but ${c.problem}. It cannot be claimed yet` : ". Check that the income and the TDS are booked, then claim it"}.</td>
              <td className="xs muted">{c.file}, {describeLocation(c.at)}</td>
            </tr>)}
          </tbody>
        </table>
        <div className="row wrap small muted">
          {p.deductors.map((t) => <span key={t.tan}>TAN {t.tan}, {t.how === "name" ? "same name" : "chosen by a person"}{t.how === "person" && canEdit && <button className="btn ghost sm" onClick={() => onUnlink(t.tan)}>Undo</button>}</span>)}
          {p.asked.map((a, n) => <span key={n}>Asked for {money(a.amount)} on {stamp(a.asked_at)}{a.by ? ` by ${a.by}` : ""}</span>)}
          {p.asked.length > 0 && p.ask > 0 && canEdit && <button className="btn sm" onClick={onAsk}><Mail /> Write again</button>}
        </div>
      </div>
    </td></tr>}
  </>;
}

function NextStep({ next, on, canEdit, onAsk }: { next: Step | ""; on: string | null; canEdit: boolean; onAsk: () => void }) {
  if (!next) return null;
  if (canEdit && (next === "write" || next === "remind")) return <button className="btn sm" onClick={onAsk}><Mail /> {next === "write" ? "Write letter" : "Send a reminder"}</button>;
  return <Badge tone={STEP[next][1]}>{next === "wait" ? `Wait until ${day(on)}` : STEP[next][0]}</Badge>;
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
