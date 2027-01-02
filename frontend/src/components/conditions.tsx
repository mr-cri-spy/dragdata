import type { ReactNode } from "react";
import { PLACEHOLDER, SHAPE } from "../format";

export const OPS: [string, string][] = [["eq", "is"], ["ne", "is not"], ["gt", "is more than"], ["gte", "is at least"], ["lt", "is less than"], ["lte", "is at most"], ["is_set", "has a value"], ["is_empty", "is empty"], ["near", "is within"], ["inside", "is inside"], ["touches", "touches"], ["like", "looks like"], ["not_like", "does not look like"]];

/** A condition as the server keeps it. */
export interface Condition { property?: string | null; parameter?: string | null; lookup?: string | null; person?: "email" | "role" | "team" | null; op: string; value?: unknown; with_parameter?: string | null; with_property?: string | null }
/** Holds when all of `also` do as well. */
export interface Case extends Condition { also?: Condition[] }

/**
 * One while it is written. `subject` is a property, "input:name", "look:id", "who:email", "who:role" or "who:team". `beside` says what it
 * is compared with: "" for the typed `value`, or "input:name" or "prop:name".
 */
export interface Cond { subject: string; op: string; beside: string; value: string }
export const NONE: Cond = { subject: "", op: "eq", beside: "", value: "" };
/** An input that a condition can read. `choices` when its value is one of a few. */
export interface Readable { name: string; label: string; choices?: [string, string][] }

const ROLES: [string, string][] = [["owner", "Owner"], ["editor", "Editor"]];
const TEAM = "who:team";  // the value is the ID of a folder
const IN_TEAM: [string, string][] = [["in", "is in the team of"], ["not_in", "is not in the team of"]];
const blank = (op: string) => op.startsWith("is_");

export function condBody(c: Cond, lookName: (id: string) => string): Condition {
  const [kind, rest] = [c.subject.split(":")[0], c.subject.slice(c.subject.indexOf(":") + 1)];
  const reads = kind === "input" ? { parameter: rest } : kind === "look" ? { lookup: lookName(rest) } : kind === "who" ? { person: rest as "email" | "role" | "team" } : { property: c.subject.replace(/^prop:/, "") };
  return { ...reads, op: c.op, ...(c.subject === TEAM ? { value: [c.value] } : right(c)) };
}

/** What it is compared with. */
export const right = (c: Cond) => blank(c.op) ? {} : c.beside.startsWith("input:") ? { with_parameter: c.beside.slice(6) } : c.beside.startsWith("prop:") ? { with_property: c.beside.slice(5) } : { value: c.value };

export const condReady = (c: Cond) => !!c.subject && (blank(c.op) || !!c.beside || !!c.value.trim());

/** Subject, comparison and what it is compared with, as three or four fields in a row. */
export function ConditionFields({ c, set, own, subjects, inputs, looks, who, teams = [], first, about }: {
  c: Cond; set: (change: Partial<Cond>) => void;
  own: string[];  // the properties of the action's record: what it can be compared with
  subjects: string[];  // the properties it can read
  inputs: Readable[]; looks?: ReactNode; who?: boolean; teams?: [string, string][];  // the folders, by ID, whose team can be asked about
  first: string; about: string;  // the first option, and what the fields are called for a screen reader
}) {
  // A shape such as A9 is written, also for an input whose value is one of a few.
  const choices = c.op.endsWith("like") ? undefined : c.subject === "who:role" ? ROLES : c.subject === TEAM ? teams : inputs.find((x) => `input:${x.name}` === c.subject)?.choices;
  return (
    <>
      <select className="input" style={{ width: 160 }} aria-label={about} value={c.subject} onChange={(e) => set({ subject: e.target.value, value: "", beside: "", ...(e.target.value === TEAM ? { op: "in" } : c.subject === TEAM ? { op: "eq" } : {}) })}>
        <option value="">{first}</option>
        {subjects.map((p) => <option key={p} value={`prop:${p}`}>{p}</option>)}
        {(c.subject.startsWith("input:") || first !== "Its property…") && inputs.map((x) => <option key={x.name} value={`input:${x.name}`}>The {x.label} filled in</option>)}
        {looks}
        {who && <><option value="who:role">The role of who asks</option><option value="who:email">The email of who asks</option>{teams.length > 0 && <option value={TEAM}>Who asks</option>}</>}
      </select>
      {c.subject && <select className="input" style={{ width: c.subject === TEAM ? 180 : 130 }} aria-label={`${about}: comparison`} value={c.op} onChange={(e) => set({ op: e.target.value, ...(PLACEHOLDER[e.target.value] ? { beside: "" } : {}), ...(e.target.value.endsWith("like") !== c.op.endsWith("like") ? { value: "" } : {}) })}>{(c.subject === TEAM ? IN_TEAM : OPS).map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select>}
      {c.subject && !blank(c.op) && !PLACEHOLDER[c.op] && (inputs.length > 0 || own.length > 0) && !["who:role", TEAM].includes(c.subject) && <select className="input" style={{ width: 150 }} aria-label={`${about}: compared with`} value={c.beside} onChange={(e) => set({ beside: e.target.value })}>
        <option value="">This value</option>
        {inputs.filter((x) => `input:${x.name}` !== c.subject).map((x) => <option key={x.name} value={`input:${x.name}`}>The {x.label} filled in</option>)}
        {own.filter((p) => first === "Its property…" || `prop:${p}` !== c.subject).map((p) => <option key={p} value={`prop:${p}`}>The record's {p}</option>)}
      </select>}
      {c.subject && !blank(c.op) && !c.beside && (choices ? <select className="input" style={{ width: 120 }} aria-label={`${about}: value`} value={c.value} onChange={(e) => set({ value: e.target.value })}><option value="">Choose…</option>{choices.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select>
        : <input className="input" style={{ width: PLACEHOLDER[c.op] ? 210 : 110 }} placeholder={PLACEHOLDER[c.op]} aria-label={`${about}: value`} value={c.value} onChange={(e) => set({ value: e.target.value })} />)}
      {c.subject && c.op.endsWith("like") && <span className="xs muted">{SHAPE}</span>}
    </>
  );
}

/** In words, for a message the person did not write. */
export function condWords(c: Cond, lookLabel: (id: string) => string, teams: [string, string][] = []) {
  if (c.subject === TEAM) return `you are ${c.op === "in" ? "" : "not "}in the team of ${teams.find((t) => t[0] === c.value)?.[1] ?? "a folder"}`;
  const name = (s: string) => s.startsWith("look:") ? lookLabel(s.slice(5)) : s === "who:role" ? "your role" : s === "who:email" ? "your email address" : s.replace(/^prop:/, "its ").replace(/^input:/, "").replace(/_/g, " ");
  return `${name(c.subject)} ${OPS.find((o) => o[0] === c.op)?.[1]} ${blank(c.op) ? "" : c.beside ? name(c.beside) : c.value}`.trim();
}
