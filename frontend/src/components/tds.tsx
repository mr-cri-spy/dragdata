// What the page of TDS recovery and the free check show in the same way.
import { useState, type ReactNode } from "react";
import { Mail } from "lucide-react";
import { stamp } from "../format";
import { day, KIND, many, money, type Kind, type Preview } from "../tds";
import { Badge, describeLocation, Field, Modal } from "./ui";

export type State = "missing" | "not_final" | "refresh" | "unread" | "early" | "no_statement" | "found";
export type Step = "remind" | "write" | "check" | "wait" | "too_late";
export interface Credit { tan: string; name: string; section: string; section_name: string; date: string; status: string; tds: number; deposited: number; problem: string; file: string; at: Record<string, unknown>; less: { file: string; at: Record<string, unknown> }[] }
export interface Item {
  date: string; tds: number; invoice: string; from: "books" | "short_payment"; why: string; state: State; reason: string; quarter: number;
  report_due: string; fix_by: string; credits: Credit[]; evidence: { file: string; at: Record<string, unknown> | null }[];
}
export interface Party extends Record<State, number> {
  customer: string; key: string; year: string; ask: number; extra_sum: number; too_late: number; fix_by: string | null; items: Item[]; extra: Credit[];
  deductors: { tan: string; how: "person" | "name" }[]; maybe: { tan: string; name: string }[]; asked: { asked_at: string; amount: number; by: string | null }[]; next: Step | ""; next_on: string | null; put_right: number;
}
export interface Unknown { tan: string; name: string; tds: number; lines: number; years: string[]; problem: string; maybe: { customer: string; equal_sums: number; shared_words: number }[] }
export interface ReadFile { id: string; kind: Kind; year: string; source_file: string; origin: string; made_on: string | null; lines: number; tds: number; unread: number }
export interface Report {
  parties: Party[]; unknown: Unknown[]; ignored: { tan: string; name: string }[]; customers: string[]; files: ReadFile[]; invoices: number;
  totals: Record<State | "ask" | "extra_sum", number>;
}
export const STATE: Record<State, [string, string]> = {
  missing: ["Not reported", "bad"], not_final: ["Reported, not final", "warn"], refresh: ["Get a newer statement", "warn"],
  unread: ["Lines cannot be read", "warn"], early: ["Not due yet", ""], no_statement: ["No statement read", ""], found: ["Found", "ok"],
};
export const STEP: Record<Step, [string, string]> = {
  remind: ["Send a reminder", "bad"], write: ["Write a letter", "warn"], check: ["Get a newer statement", "warn"], wait: ["Wait", ""], too_late: ["Too late to correct", ""],
};
/** The quarter's window closes within about four months. */
export const soon = (d: string | null) => !!d && new Date(d).getTime() - Date.now() < 120 * 86_400_000;

export function UnknownPanel({ items, customers, canEdit, busy, onLink }: { items: Unknown[]; customers: string[]; canEdit: boolean; busy: boolean; onLink: (tan: string, customer: string) => void }) {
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

export function PartyRows({ p, open, canEdit, onOpen, onAsk, onUnlink }: { p: Party; open: boolean; canEdit: boolean; onOpen: () => void; onAsk: () => void; onUnlink: (tan: string) => void }) {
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

export function NextStep({ next, on, canEdit, onAsk }: { next: Step | ""; on: string | null; canEdit: boolean; onAsk: () => void }) {
  if (!next) return null;
  if (canEdit && (next === "write" || next === "remind")) return <button className="btn sm" onClick={onAsk}><Mail /> {next === "write" ? "Write letter" : "Send a reminder"}</button>;
  return <Badge tone={STEP[next][1]}>{next === "wait" ? `Wait until ${day(on)}` : STEP[next][0]}</Badge>;
}

/** What matters of these customers in four numbers. */
export function Totals({ rows }: { rows: Party[] }) {
  const sum = (k: State | "ask" | "extra_sum") => rows.reduce((s, p) => s + p[k], 0);
  const ask = rows.filter((p) => p.ask > 0);
  const nearest = ask.map((p) => p.fix_by).filter((x): x is string => !!x).sort()[0] ?? null;
  return (
    <div className="metrics" data-testid="tds-totals">
      <div className={`metric ${sum("ask") ? "bad" : ""}`}><div className="v">{money(sum("ask"))}</div><div className="l">To ask customers for</div><div className="d">{many(ask.length, "customer")}{nearest ? `, first by ${day(nearest)}` : ""}</div></div>
      <div className="metric"><div className="v">{money(sum("found"))}</div><div className="l">Found in the statement</div><div className="d">Ready to claim</div></div>
      <div className="metric"><div className="v">{money(sum("refresh") + sum("unread") + sum("early") + sum("no_statement"))}</div><div className="l">Too early to say</div><div className="d">Not due yet, or a newer or complete statement is needed</div></div>
      <div className="metric"><div className="v">{money(sum("extra_sum"))}</div><div className="l">Not in your books</div><div className="d">Customers reported it, your books do not show it</div></div>
    </div>
  );
}

export function PasswordModal({ file, wrong, busy, onClose, onOpen }: { file: File; wrong: boolean; busy: boolean; onClose: () => void; onOpen: (password: string) => void }) {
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

export function UploadModal({ kind, preview: p, example, busy, onClose, onSave, children }: { kind: Kind; preview: Preview; example: boolean; busy: boolean; onClose: () => void; onSave: (madeOn: string) => void; children?: ReactNode }) {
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
      {children}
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
