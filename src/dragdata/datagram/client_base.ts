/**
 * A library for one DataGram workspace, with an object for each of its types. DataGram wrote it: do not edit it, but load
 * it again when the types change. It needs nothing but `fetch`, so Node 18 or later is enough.
 *
 *     import { DataGram } from "./datagram_client";
 *
 *     const dg = new DataGram({ token: process.env.DATAGRAM_TOKEN! });
 *
 * Use it on a server. Whoever has the token can read the workspace, so it must never reach a browser, and DataGram refuses
 * requests from other web pages.
 *
 * Amounts are texts, such as "81066.00", because a JavaScript number cannot hold every one of them exactly. Days are texts
 * such as "2026-12-29".
 */

/** What DataGram refused, and why. `status` is the HTTP status, or 0 if there was no answer. */
export class DataGramError extends Error {
  readonly status: number;
  constructor(message: string, status = 0) {
    super(message);
    this.name = "DataGramError";
    this.status = status;
  }
}

/** A day counted from today, in a condition: `days(-30)` is thirty days ago. */
export interface Days { readonly fromToday: number }
export const days = (fromToday: number): Days => ({ fromToday });

export type Condition = { readonly [part: string]: unknown };
type Kind = string;

/** What every record has. A property is null where the record has no value, or one that is not what its type says, such as
 * "to follow" for an amount: those are in `$unreadable`, as they were written. */
export interface Row {
  readonly $id: string;
  readonly $title: string;
  readonly $type: string;
  readonly $typeId: string;
  readonly $unreadable: { readonly [property: string]: string };
  /** Properties that whoever asks may not see. They are null here, whatever their value is. */
  readonly $hidden: readonly string[];
}

/** A file that a record holds, such as a signed contract. `DataGram.read` gives what is in it. */
export interface AttachedFile {
  readonly name: string;
  /** Null if the property names a file that was never attached. */
  readonly fileId: string | null;
  readonly objectId: string;
  readonly typeId: string;
}

/** A file to give to an action, 10 MB at most. For one that a person chose on a page: `new NewFile(file.name, file)`. */
export class NewFile {
  readonly name: string;
  readonly content: Blob;
  constructor(name: string, content: Blob) { this.name = name; this.content = content; }
}

/** A record of a type, whichever of its properties were read. */
export type Ref<T extends Row> = Pick<T, keyof Row>;

abstract class Asked<V> {
  protected abstract about(): Condition;

  /** Any comparison that DataGram knows, such as `near` for a place. */
  cond(op: string, value?: unknown): Condition {
    if (isDays(value)) return { ...this.about(), op, days_from_today: value.fromToday };
    return op === "is_set" || op === "is_empty" ? { ...this.about(), op } : { ...this.about(), op, value };
  }
  eq(value: V | Days): Condition { return this.cond("eq", value); }
  ne(value: V | Days): Condition { return this.cond("ne", value); }
  gt(value: V | Days): Condition { return this.cond("gt", value); }
  gte(value: V | Days): Condition { return this.cond("gte", value); }
  lt(value: V | Days): Condition { return this.cond("lt", value); }
  lte(value: V | Days): Condition { return this.cond("lte", value); }
  oneOf(...values: V[]): Condition { return this.cond("in", values); }
  noneOf(...values: V[]): Condition { return this.cond("not_in", values); }
}

/** A property of a type, for conditions, sorting and sums. */
export class Prop<V> extends Asked<V> {
  readonly property: string;
  readonly kind: Kind;
  constructor(property: string, kind: Kind) { super(); this.property = property; this.kind = kind; }
  protected about(): Condition { return { property: this.property }; }
  isSet(): Condition { return this.cond("is_set"); }
  isEmpty(): Condition { return this.cond("is_empty"); }
  like(shape: string): Condition { return this.cond("like", shape); }
}

const WORKED = Symbol("worked out");

/** A value that DataGram works out for each record of one question, with a formula as on the Ontology page:
 *
 *     const overdue = Worked.number("overdue", "total(Invoice, amount, due < today())");
 *     for await (const c of dg.objects(Customer).workOut(overdue).where(overdue.gt("1000"))) console.log(c.$title, overdue.of(c));
 */
export class Worked<V> extends Prop<V> {
  readonly formula: string;
  constructor(name: string, formula: string, kind: Kind) { super(name, kind); this.formula = formula; }
  static number(name: string, formula: string): Worked<string | number> { return new Worked<string | number>(name, formula, "decimal"); }
  static day(name: string, formula: string): Worked<string> { return new Worked<string>(name, formula, "date"); }
  static text(name: string, formula: string): Worked<string> { return new Worked<string>(name, formula, "text"); }
  static yesNo(name: string, formula: string): Worked<boolean> { return new Worked<boolean>(name, formula, "boolean"); }

  /** The value of a record that was read with it, a number as text. Null if it cannot be known, or if whoever asks may not see it. */
  of(record: Row): Exclude<V, number> | null {
    const known = (record as { [WORKED]?: { [name: string]: unknown } })[WORKED];
    if (!known || !(this.property in known)) throw new DataGramError(`${this.property} was not worked out for this record. Say workOut() before it is read`);
    return checked(known[this.property] ?? null, this.kind) as Exclude<V, number> | null;
  }
}

/** How many records of one link a record has. */
export class Count extends Asked<number> {
  private readonly linkId: string;
  constructor(linkId: string) { super(); this.linkId = linkId; }
  protected about(): Condition { return { link_type_id: this.linkId }; }
}

/** A link of a type, which leads to records of another one. */
export class Link<T extends Row> {
  readonly linkId: string;
  readonly typeId: string;
  readonly back: boolean;
  declare readonly _row?: T;
  constructor(linkId: string, typeId: string, back = false) { this.linkId = linkId; this.typeId = typeId; this.back = back; }
  /** How many there are, in a condition. Not for a link with details. */
  count(): Count { return new Count(this.linkId); }
}

type Props = { readonly [name: string]: Prop<any> };

/** What the library knows of a type. */
export interface ObjectType<T extends Row> {
  readonly typeId: string;
  readonly typeName: string;
  readonly key: string | null;
  readonly props: Props;
  readonly links: { readonly [name: string]: Link<any> };
  readonly _row?: T;
}
const define = <T extends Row>() => <D extends ObjectType<T>>(d: D): D & { readonly _row?: T } => d;

export interface Page<T> { readonly records: T[]; readonly next: string | null }

/** What is different among watched records. `records` are all of them now. A record is gone when it no longer meets the
 * conditions, was removed, or may no longer be seen. */
export interface Change<T> { readonly records: T[]; readonly added: T[]; readonly changed: T[]; readonly gone: T[] }

/** With `every` DataGram is asked only every so many seconds, 2 at least. Without it news comes at once. `onError` gets what ended the watching. Without it that is
 * thrown where nobody catches it, so that it is not lost. */
export interface Watching { readonly every?: number; readonly onError?: (error: DataGramError) => void }

/** One group of a sum. `name` is null for the records without a value to split by. */
export interface Group<V> { readonly name: string | null; readonly value: V | null; readonly records: number }

/** The groups that DataGram shows, 50 at most, and how many more there are. */
export interface Groups<V> { readonly groups: Group<V>[]; readonly hidden: number; readonly warning: string | null }

/** The value of a metric now. `leftOut` says how many records it could not use, and why. */
export interface Metric {
  readonly value: string | null;
  readonly records: number;
  readonly leftOut: { readonly [why: string]: number };
  readonly warning: string | null;
  readonly groups: Groups<string>;
}

/** An action that was asked for. It is `waiting` until a person decides, or `applied` if it was done at once. `possible` is the
 * answer to a check, and `collected` means that `together` sends it. */
export interface Run { readonly id: string | null; readonly action: string; readonly status: string; readonly objectId: string | null }

/** `why` is read by the person who decides. The same `key` never asks twice. With `checkOnly` nothing is kept. */
export interface Ask { readonly why: string; readonly key?: string; readonly checkOnly?: boolean }

export type Every = "hour" | "day" | "week" | "month" | "quarter" | "year";
export interface Split { readonly every?: Every; readonly yearStarts?: number; readonly bands?: number[]; readonly width?: number }

interface Collected { readonly action: string; readonly object_id: string | null; readonly given: object; readonly why: string; readonly key: string | null }
interface Step { object_type_id: string; link?: string; back?: true; conditions?: Condition[]; details?: Condition[] }
interface Joined { readonly op: "union" | "intersect" | "subtract"; readonly sets: object[] }
interface Way {
  readonly steps: Step[];
  readonly ids?: string[] | undefined;
  readonly among?: Joined | undefined;
  readonly names?: string[];
  readonly sort?: { sort: string; descending: boolean };
  readonly fixed?: boolean;
  readonly split?: { [part: string]: unknown };
  readonly worked?: WorkedOut[] | undefined;
}
interface WorkedOut { readonly object_type_id: string; readonly name: string; readonly formula: string; readonly type: string }

/** Some records of a type. Nothing is read until they are looped over, counted or added up, and each call gives a new set,
 * so one can be kept and narrowed down in several ways. */
export class Records<T extends Row> implements AsyncIterable<T> {
  private readonly client: Client;
  private readonly type: ObjectType<any>;
  private readonly way: Way;
  constructor(client: Client, type: ObjectType<any>, way: Way) { this.client = client; this.type = type; this.way = way; }

  private changed(more: Partial<Way>): Records<T> { return new Records(this.client, this.type, { ...this.way, ...more }); }
  private query(more: object): object { return { steps: this.way.steps, ...(this.way.ids && { ids: this.way.ids }), ...(this.way.among && { among: this.way.among }), ...(this.way.worked && { worked_out: this.way.worked }), ...more }; }

  /** Those that meet every one of the conditions. */
  where(...conditions: Condition[]): Records<T> {
    if (conditions.length === 0) return this;
    const last = this.way.steps[this.way.steps.length - 1]!;
    return this.changed({ steps: [...this.way.steps.slice(0, -1), { ...last, conditions: [...(last.conditions ?? []), ...conditions] }] });
  }

  /** What these are linked to, each record once. `details` are conditions on what is in between, for a link with details. */
  to<S extends Row>(link: Link<S>, ...details: Condition[]): Records<S> {
    const step: Step = { object_type_id: link.typeId, link: link.linkId, ...(link.back && { back: true as const }), ...(details.length > 0 && { details }) };
    return new Records<S>(this.client, this.client.type(link.typeId), { steps: [...this.way.steps, step], ids: this.way.ids, among: this.way.among, worked: this.way.worked });
  }

  /** Those that are in this set or in any of the others, each record once. At most 20 sets can be joined. */
  union(...others: Records<Row & Pick<T, "$type">>[]): Records<T> { return this.join("union", others); }

  /** Those that are in this set and in all of the others. */
  intersect(...others: Records<Row & Pick<T, "$type">>[]): Records<T> { return this.join("intersect", others); }

  /** Those that are in this set and in none of the others. */
  subtract(...others: Records<Row & Pick<T, "$type">>[]): Records<T> { return this.join("subtract", others); }

  private join(op: Joined["op"], others: Records<any>[]): Records<T> {
    if (others.length === 0) return this;
    const { steps, ids, among } = this.way, only = steps[0]!;
    const plain = steps.length === 1 && !only.conditions?.length && !ids;
    const soFar = plain && among?.op === op ? among.sets : [this.query({})];
    return this.changed({ steps: [{ object_type_id: this.type.typeId }], ids: undefined, among: { op, sets: [...soFar, ...others.map((o) => o.query({}))] } });
  }

  /** Work these out for each record, 10 at most in one question. Then conditions, sorting, sums and groups can use them too, and
   * `value.of(record)` gives them. For the records of one type, not of an interface. */
  workOut(...values: Worked<any>[]): Records<T> {
    const made = values.map((v) => ({ object_type_id: this.type.typeId, name: v.property, formula: v.formula, type: v.kind }));
    return this.changed({ worked: [...(this.way.worked ?? []), ...made] });
  }

  /** Read only these properties, which is quicker. */
  select<K extends Exclude<keyof T, keyof Row> & string>(...names: K[]): Records<Pick<T, K | keyof Row>> {
    return new Records<Pick<T, K | keyof Row>>(this.client, this.type, { ...this.way, names });
  }

  /** Records without a value come last. In a long list each page then takes as long as the whole. */
  orderBy(prop: Prop<any>, descending = false): Records<T> { return this.changed({ sort: { sort: prop.property, descending } }); }

  /** Read them as they all are when the reading starts, whatever changes meanwhile. At most 100,000 records, within 10 minutes.
   * In a sort order this is also quicker, because the list is sorted once. */
  fixed(): Records<T> { return this.changed({ fixed: true }); }

  /** Up to `size` records, 1,000 at most, and what to give as `after` for the next ones. There are no more when `next` is
   * null. A page can have fewer records than you asked for and still not be the last one. */
  async page(size = 100, after: string | null = null): Promise<Page<T>> {
    const got = await this.client.call("POST", "objects", this.query({
      size, columns: this.columns(), ...(this.way.fixed && { fixed: true }), ...(after !== null && { after }), ...this.way.sort,
    })) as { objects: Found[]; next: string | null; hidden?: string[] };
    return { records: this.all(got.objects, got.hidden), next: got.next };
  }

  /** Tells `onChange` what there is now, all of it as `added`, and then each change to these records, 1,000 at most. Call what it
   * gives back to stop. News usually comes within a second. All lists that one client watches share one connection, up to 20 of them.
   * What changes and changes back at once is not seen. While DataGram cannot be reached the watching goes on, up to a minute
   * between two tries, and a tab in the background does not ask. */
  watch(onChange: (change: Change<T>) => void, how: Watching = {}): () => void {
    let on = true, before = new Map<string, [string, T]>();
    const stop = this.client.listen({
      ask: () => this.query({ columns: this.columns(), ...this.way.sort }), seen: null,
      got: (found, closed) => {
        const rows = this.all(found, closed);
        const now = new Map(rows.map((r, n) => [r.$id, [JSON.stringify([found[n], r.$hidden]), r] as [string, T]])), was = before;
        before = now;
        onChange({
          records: rows, added: rows.filter((r) => !was.has(r.$id)), gone: [...was.values()].map(([, r]) => r).filter((r) => !now.has(r.$id)),
          changed: rows.filter((r) => was.has(r.$id) && was.get(r.$id)![0] !== now.get(r.$id)![0]),
        });
      },
      ended: (e) => {
        if (!on) return;
        on = false;
        if (!how.onError || !(e instanceof DataGramError)) throw e;
        how.onError(e);
      },
    }, how.every);
    return () => { on = false; stop(); };
  }

  private worked(): string[] { return (this.way.worked ?? []).filter((w) => w.object_type_id === this.type.typeId).map((w) => w.name); }
  private columns(): string[] { return [...this.props().map(([, p]) => p.property), ...this.worked()]; }

  private props(): [string, Prop<any>][] {
    const all = Object.entries(this.type.props), names = this.way.names;
    return names ? all.filter(([n]) => names.includes(n)) : all;
  }

  private all(found: Found[], closed: string[] = []): T[] {
    const props = this.props(), hidden = props.filter(([, p]) => closed.includes(p.property)).map(([n]) => n);
    hidden.push(...this.worked().filter((n) => closed.includes(n)));
    return found.map((o) => this.made(o, props, hidden));
  }

  private made(o: Found, props: [string, Prop<any>][], $hidden: string[]): T {
    const row: { [name: string | symbol]: unknown } = { $id: o.id, $title: o.title, $type: this.type.typeName, $typeId: o.type_id, $unreadable: o.unreadable ?? {}, $hidden };
    for (const [name, p] of props) {
      const v = checked(o.values[p.property] ?? null, p.kind);
      row[name] = v === null ? null : p.kind === "file" ? attachedTo(o, v) : p.kind === "list of file" ? (v as unknown[]).map((x) => attachedTo(o, x)) : v;
    }
    const worked = this.worked();
    if (worked.length > 0) row[WORKED] = Object.fromEntries(worked.map((n) => [n, o.values[n] ?? null]));
    return row as unknown as T;
  }

  async *[Symbol.asyncIterator](): AsyncIterator<T> {
    let after: string | null = null;
    do {
      const got: Page<T> = await this.page(1000, after);
      yield* got.records;
      after = got.next;
    } while (after !== null);
  }

  /** The first `n` of them. */
  async take(n: number): Promise<T[]> {
    const out: T[] = [], these = n > 1000 ? this : this.changed({ fixed: false });
    let after: string | null = null;
    while (out.length < n) {
      const got: Page<T> = await these.page(Math.min(1000, n - out.length), after);
      out.push(...got.records);
      after = got.next;
      if (after === null) break;
    }
    return out;
  }

  async first(): Promise<T | null> { return (await this.take(1))[0] ?? null; }

  /** The one with this key, such as an invoice number. */
  async get(key: string | number): Promise<T | null> {
    if (this.type.key === null) throw new DataGramError(`${this.type.typeName} has no key that this token can see`);
    return this.where({ property: this.type.key, op: "eq", value: key }).first();
  }

  private async sums(aggregate: string, prop?: Prop<any>, more: object = {}): Promise<Summed> {
    return await this.client.call("POST", "aggregate", this.query({ aggregate, ...(prop && { property: prop.property }), ...this.way.split, ...more })) as Summed;
  }

  private async one(aggregate: string, prop?: Prop<any>, more: object = {}): Promise<unknown> {
    if (this.way.split) throw new DataGramError("These are split into groups. Use groups()");
    const got = await this.sums(aggregate, prop, more);
    if (got.warning) throw new DataGramError(`${got.warning}. Narrow the records down, or split them`);
    return got.value;
  }

  async count(): Promise<number> { return Number(await this.one("count")); }
  /** The total, or null if no record has a value. Amounts in more than one currency are refused. */
  async sum(prop: Prop<any>): Promise<string | null> { return text(await this.one("sum", prop)); }
  async avg(prop: Prop<any>): Promise<string | null> { return text(await this.one("avg", prop)); }
  async min<V>(prop: Prop<V>): Promise<V | null> { return result(await this.one("min", prop), prop.kind) as V | null; }
  async max<V>(prop: Prop<V>): Promise<V | null> { return result(await this.one("max", prop), prop.kind) as V | null; }
  /** The value that so many of a hundred are at or below. 50 is the median. */
  async percentile(prop: Prop<any>, percentile = 50): Promise<string | null> { return text(await this.one("percentile", prop, { percentile })); }
  /** How many different values there are. */
  async different(prop: Prop<any>): Promise<number> { return Number(await this.one("count_distinct", prop)); }

  /** Put them into groups: by a value, by dates (`{ every: "month" }`), by bands of a number or in steps of one width. */
  split(prop: Prop<any>, how: Split = {}): Records<T> {
    return this.changed({ split: {
      group_by: prop.property, ...(how.every && { group_every: how.every }), ...(how.yearStarts && { year_starts: how.yearStarts }),
      ...(how.bands && { group_bands: how.bands }), ...(how.width && { group_width: how.width }),
    } });
  }

  /** The groups of `split`, each with its count or with what `prop` adds up to. */
  async groups(aggregate: "count" | "sum" | "avg" | "min" | "max" | "count_distinct" = "count", prop?: Prop<any>): Promise<Groups<string>> {
    if (!this.way.split) throw new DataGramError("Say first what to split by, with split()");
    return grouped(await this.sums(aggregate, prop));
  }
}

interface Found { id: string; type_id: string; title: string; values: { [property: string]: unknown }; unreadable?: { [property: string]: string } }
interface Summed {
  value: unknown;
  objects_used: number;
  left_out: { [why: string]: number };
  warning: string | null;
  groups?: { group: string | null; value: unknown; objects: number }[];
  groups_hidden?: number;
}

/** A list that somebody watches. `seen` is the mark of its last answer. */
interface Followed {
  readonly ask: () => object;
  seen: string | null;
  readonly got: (found: Found[], hidden: string[] | undefined) => void;
  readonly ended: (error: unknown) => void;
}
interface Heard { mark: string; objects: Found[] | null; hidden?: string[]; problem?: string; status?: number }

/** Asks for news about some lists, with one question at a time. */
class Ear {
  private readonly client: Client;
  private readonly every: number;
  private readonly held: number; // seconds that an answer may take
  private lists: Followed[] = [];
  private running = false;
  private wait = 0; // milliseconds before the next question
  private lost = 0; // how often DataGram could not be reached
  private stopped: AbortController | undefined;
  private awake: (() => void) | undefined;
  constructor(client: Client, every: number, held: number) { this.client = client; this.every = every; this.held = held; }

  get size(): number { return this.lists.length; }

  add(one: Followed): () => void {
    this.lists.push(one);
    if (this.running) this.again(); else { this.running = true; void this.run(); }
    return () => { this.drop(one); if (this.lists.length === 0) this.again(); };
  }

  private drop(one: Followed): void { this.lists = this.lists.filter((x) => x !== one); }
  /** Ends what it waits for, because the lists are not the same any more. */
  private again(): void { this.stopped?.abort(); this.awake?.(); }

  private end(one: Followed, error: unknown): void {
    if (!this.lists.includes(one)) return;
    this.drop(one);
    void Promise.resolve().then(() => one.ended(error)); // what it throws is for nobody here to catch
  }

  private async run(): Promise<void> {
    await Promise.resolve(); // lists that are watched one after the other go into the same question
    while (this.lists.length > 0) {
      const lost = this.lost;
      await this.ask();
      // a list without an answer yet does not wait, except while DataGram cannot be reached
      if (this.wait > 0 && this.lists.length > 0 && (this.lost > lost || this.lists.every((x) => x.seen !== null))) {
        await new Promise<void>((done) => {
          const timer = setTimeout(done, this.wait);
          this.awake = () => { clearTimeout(timer); done(); };
        });
        this.awake = undefined;
      }
    }
    this.running = false;
  }

  /** One question, and how long to wait after it. */
  private async ask(): Promise<void> {
    const away = (globalThis as { document?: { hidden: boolean } }).document?.hidden;
    const these = away ? this.lists.filter((x) => x.seen === null) : [...this.lists];
    if (these.length === 0) { this.wait = this.every; return; }
    const stopped = this.stopped = new AbortController();
    let got: { lists: Heard[]; held?: boolean };
    try {
      got = await this.client.call("POST", "watch/many", {
        lists: these.map((x) => ({ ...x.ask(), ...(x.seen !== null && { seen: x.seen }) })), ...(this.held && { wait: this.held }),
      }, stopped.signal) as typeof got;
    } catch (e) {
      if (stopped.signal.aborted) this.wait = 0;
      else if (e instanceof DataGramError && (e.status === 0 || e.status === 429 || e.status >= 500)) {
        this.lost++;
        this.wait = Math.min(60_000, Math.max(this.every, this.wait) * 2);
      } else these.forEach((x) => this.end(x, e));
      return;
    } finally {
      this.stopped = undefined;
    }
    this.wait = got.held ? 0 : this.every;
    these.forEach((x, n) => {
      const said = got.lists[n]!;
      if (!this.lists.includes(x)) return; // it was stopped meanwhile
      if (said.problem !== undefined) return this.end(x, new DataGramError(said.problem, said.status!));
      if (said.objects === null) return;
      this.wait ||= 500;
      x.seen = said.mark;
      try { x.got(said.objects, said.hidden); } catch (e) { this.end(x, e); }
    });
  }
}

/** The connection to one workspace. */
export class Client {
  private readonly types: ObjectType<any>[];
  private readonly version: string;
  private readonly base: string;
  private readonly token: string | (() => Promise<string>);
  private readonly timeout: number;
  private readonly ears: Ear[] = [];
  private many: Collected[] | null = null;
  private readonly files = new WeakMap<NewFile, Map<string, string>>(); // that DataGram has, while it is not known whether an action took them

  constructor(options: { token: string | (() => Promise<string>); url?: string; timeout?: number }, url: string, version: string, types: ObjectType<any>[]) {
    this.types = types;
    this.version = version;
    const to = (options.url ?? url).replace(/\/+$/, "");
    const token = typeof options.token === "string" ? options.token.trim() : options.token;
    if (!token) throw new DataGramError("Give a token of the workspace");
    let at: URL;
    try { at = new URL(to); } catch { throw new DataGramError("Give the address of DataGram as url"); }
    if (at.protocol !== "https:" && !(at.protocol === "http:" && ["localhost", "127.0.0.1", "[::1]"].includes(at.hostname))) {
      throw new DataGramError("The address of DataGram starts with https://, so that nobody on the way can read the token");
    }
    this.base = `${to}/api/dg/v1/`;
    this.token = token;
    this.timeout = options.timeout ?? 60_000;
  }

  /** @internal */
  type(typeId: string): ObjectType<any> {
    const found = this.types.find((t) => t.typeId === typeId);
    if (!found) throw new DataGramError(`${typeId} is not a type of this library`);
    return found;
  }

  /** @internal */
  async call(method: "GET" | "POST", path: string, body?: object, end?: AbortSignal): Promise<unknown> {
    return sent(this.base + path, {
      method, headers: { ...await this.signed(), accept: "application/json", "content-type": "application/json" },
      ...(body && { body: JSON.stringify(body) }), ...(end && { signal: end }),
    }, this.timeout);
  }

  /** Lists that wait for news at once share one question, 20 at most. One with its own pace has its own.
   * @internal */
  listen(one: Followed, every?: number): () => void {
    if (every !== undefined) return new Ear(this, Math.max(2, every) * 1000, 0).add(one);
    let ear = this.ears.find((x) => x.size < 20);
    if (!ear) this.ears.push(ear = new Ear(this, 5000, Math.min(25, Math.floor(this.timeout / 2000))));
    return ear.add(one);
  }

  private async signed(): Promise<{ authorization: string }> {
    return { authorization: `Bearer ${typeof this.token === "string" ? this.token : await this.token()}` };
  }

  /** What is in a file that a record holds, 10 MB at most. It does not say what kind of file it is: show one on a page only if
   * you know what it is. */
  async read(file: AttachedFile): Promise<Blob> {
    if (file.fileId === null) throw new DataGramError(`${file.name} is only a name, no file was attached`);
    const path = ["objects", file.typeId, file.objectId, "files", file.fileId].map(encodeURIComponent).join("/");
    return taken(this.base + path, { headers: await this.signed() }, this.timeout, (answer) => answer.blob());
  }

  /** The records of a type, or those among them with these DataGram ids. */
  objects<T extends Row>(type: ObjectType<T>, ids?: string[]): Records<T> {
    return new Records<T>(this, type, { steps: [{ object_type_id: type.typeId }], ids });
  }

  /** The records that a link leads to from one record. */
  linked<S extends Row>(record: Row, link: Link<S>): Records<S> {
    return new Records<any>(this, this.type(record.$typeId), { steps: [{ object_type_id: record.$typeId }], ids: [record.$id] }).to(link);
  }

  /** What became of an action that was asked for: waiting, applied, rejected, undone or withdrawn. */
  async run(id: string): Promise<Run> { return ran(await this.call("GET", `runs/${encodeURIComponent(id)}`)); }

  /** Whether the types changed since this library was written. */
  async changed(): Promise<boolean> { return (await this.call("GET", "ontology") as { version: string }).version !== this.version; }

  /** @internal */
  async act(name: string, record: Row | null, given: object, ask: Ask): Promise<Run> {
    const one: Collected = { action: name, object_id: record?.$id ?? null, given, why: ask.why, key: ask.key ?? null };
    if (this.many === null) return (await this.send([one], ask.checkOnly ?? false, false))[0]!;
    if (ask.checkOnly) throw new DataGramError("Say checkOnly for all of them, as the second input of together");
    this.many.push(one);
    return { id: null, action: name, status: "collected", objectId: one.object_id };
  }

  /** Collects the actions that `ask` asks for, 20 at most, and then asks for all of them, or for none if one is refused. `ask` does
   * not wait for anything: `dg.together(() => { dg.actions.pay(a, {}, { why }); dg.actions.pay(b, {}, { why }); })`. */
  async together(ask: () => void, how: { readonly checkOnly?: boolean } = {}): Promise<Run[]> {
    if (this.many !== null) throw new DataGramError("One block of actions cannot be inside another");
    const many: Collected[] = this.many = [];
    try { ask(); } finally { this.many = null; }
    return many.length ? this.send(many, how.checkOnly ?? false, true) : [];
  }

  private async send(many: Collected[], checkOnly: boolean, together: boolean): Promise<Run[]> {
    const used: [NewFile, string][] = [];
    const forget = (): void => used.forEach(([file, at]) => this.files.get(file)?.delete(at));
    let got: unknown[];
    try {
      const asks: object[] = [];
      for (const [n, { given, ...rest }] of many.entries()) {
        const parameters = filled(given) as { [name: string]: unknown };
        for (const [k, v] of Object.entries(parameters)) {
          const values: unknown[] = [];
          for (const x of Array.isArray(v) ? v : [v]) {
            if (!(x instanceof NewFile)) { values.push(x); continue; }
            const at = JSON.stringify([n, rest.action, rest.object_id, k]), sentBefore = this.files.get(x) ?? new Map<string, string>();
            this.files.set(x, sentBefore);
            used.push([x, at]);
            // It is sent once, also if the program has to ask again after a lost connection.
            if (!sentBefore.has(at)) sentBefore.set(at, await this.give(rest.action, x));
            values.push(sentBefore.get(at));
          }
          parameters[k] = Array.isArray(v) ? values : values[0];
        }
        asks.push({ ...rest, parameters });
      }
      if (together) got = (await this.call("POST", "batch", { asks, check_only: checkOnly }) as { runs: unknown[] }).runs;
      else {
        const { action, ...one } = asks[0] as { action: string };
        got = [await this.call("POST", `actions/${action}`, { ...one, check_only: checkOnly })];
      }
    } catch (e) {
      if (e instanceof DataGramError && e.status !== 0 && e.status < 500) forget();
      throw e;
    }
    if (!checkOnly) forget();
    return got.map(ran);
  }

  private async give(action: string, file: NewFile): Promise<string> {
    const got = await sent(`${this.base}actions/${action}/files?filename=${encodeURIComponent(file.name)}`, {
      method: "POST", headers: { ...await this.signed(), accept: "application/json", "content-type": "application/octet-stream" }, body: file.content,
    }, this.timeout) as { value: string };
    return got.value;
  }

  /** @internal */
  async ask(name: string, given: object): Promise<unknown> {
    return (await this.call("POST", `functions/${encodeURIComponent(name)}`, { inputs: filled(given) }) as { value: unknown }).value;
  }

  /** @internal */
  async askRecords<T extends Row>(name: string, given: object, type: ObjectType<T>): Promise<T[]> {
    const got = await this.call("POST", `functions/${encodeURIComponent(name)}`, { inputs: filled(given) }) as { records: { id: string }[] };
    const ids = got.records.map((r) => r.id);
    const found = new Map<string, T>();
    for (let i = 0; i < ids.length; i += 1000) // so many can be asked for at once
      for await (const r of this.objects(type, ids.slice(i, i + 1000))) found.set(r.$id, r);
    return ids.flatMap((i) => found.get(i) ?? []);
  }

  /** @internal */
  async metric(name: string): Promise<Metric> {
    const got = await this.call("GET", `metrics/${name}`) as Summed;
    return { value: text(got.value), records: got.objects_used, leftOut: got.left_out, warning: got.warning, groups: grouped(got) };
  }
}

async function sent(url: string, how: RequestInit, timeout = 60_000): Promise<unknown> {
  return taken(url, how, timeout, (answer) => answer.json());
}

/** Ends after so long, or when `end` does. */
function until(timeout: number, end?: AbortSignal | null): AbortSignal {
  const late = AbortSignal.timeout(timeout);
  if (!end) return late;
  const either = new AbortController();
  for (const one of [late, end]) {
    if (one.aborted) either.abort(one.reason);
    one.addEventListener("abort", () => either.abort(one.reason), { once: true });
  }
  return either.signal;
}

async function taken<V>(url: string, how: RequestInit, timeout: number, read: (answer: Response) => Promise<V>): Promise<V> {
  let answer: Response;
  try { // a redirect would send the token to wherever it points
    answer = await fetch(url, { ...how, redirect: "error", credentials: "omit", signal: until(timeout, how.signal) });
    if (answer.ok) return await read(answer);
  } catch (e) {
    throw new DataGramError(`DataGram could not be reached: ${e instanceof Error ? e.message : String(e)}`);
  }
  throw new DataGramError(why(await answer.json().catch(() => null)) || `DataGram answered ${answer.status}`, answer.status);
}

function attachedTo(o: Found, v: unknown): AttachedFile {
  const said = /^(.+) \[(at_[0-9a-z]+)\]$/s.exec(String(v));
  return { name: said?.[1] ?? String(v), fileId: said?.[2] ?? null, objectId: o.id, typeId: o.type_id };
}

function isDays(v: unknown): v is Days { return typeof v === "object" && v !== null && "fromToday" in v; }
function text(v: unknown): string | null { return v === null || v === undefined ? null : String(v); }
function result(v: unknown, kind: Kind): unknown { return v === null || v === undefined ? null : kind === "integer" ? checked(Number(v), kind) : String(v); }

/** What a function gave. Its numbers are texts, like amounts. */
function answered(v: unknown, kind: Kind): unknown {
  if (v === null || v === undefined) return null;
  return Array.isArray(v) ? v.map((x) => answered(x, kind.replace("list of ", ""))) : kind === "decimal" ? String(v) : v;
}

/** A whole number that JavaScript has already rounded is worse than none, also inside a list or a group of fields. */
function checked(v: unknown, kind: Kind = ""): unknown {
  if ((kind === "integer" ? v !== null : Number.isInteger(v)) && !Number.isSafeInteger(v)) throw new DataGramError(`${String(v)} is too large for a JavaScript number`);
  if (typeof v === "object" && v !== null) Object.values(v).forEach((x) => checked(x));
  return v;
}

function grouped(got: Summed): Groups<string> {
  return { groups: (got.groups ?? []).map((g) => ({ name: g.group, value: text(g.value), records: g.objects })), hidden: got.groups_hidden ?? 0, warning: got.warning };
}

function filled(given: object): object {
  const one = (v: unknown): unknown => Array.isArray(v) ? v.map(one) : typeof v === "object" && v !== null && "$id" in v ? v.$id : v;
  return Object.fromEntries(Object.entries(given).filter(([, v]) => v !== null && v !== undefined).map(([k, v]) => [k, one(v)]));
}

function ran(said: unknown): Run {
  const r = said as { id: string | null; action: string; status: string; object_id: string | null };
  return { id: r.id, action: r.action, status: r.status, objectId: r.object_id };
}

function why(said: unknown): string {
  const answer = said as { detail?: unknown; error_description?: unknown } | null, detail = answer?.detail ?? answer?.error_description;
  return Array.isArray(detail) ? detail.map((d: { loc?: unknown[]; msg?: string }) => `${(d.loc ?? []).slice(1).join(".")}: ${d.msg ?? ""}`).join("; ") : typeof detail === "string" ? detail : "";
}
