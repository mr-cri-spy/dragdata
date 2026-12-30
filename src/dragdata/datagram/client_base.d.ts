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
export declare class DataGramError extends Error {
    readonly status: number;
    constructor(message: string, status?: number);
}
/** A day counted from today, in a condition: `days(-30)` is thirty days ago. */
export interface Days {
    readonly fromToday: number;
}
export declare const days: (fromToday: number) => Days;
export type Condition = {
    readonly [part: string]: unknown;
};
type Kind = string;
/** What every record has. A property is null where the record has no value, or one that is not what its type says, such as
 * "to follow" for an amount: those are in `$unreadable`, as they were written. */
export interface Row {
    readonly $id: string;
    readonly $title: string;
    readonly $type: string;
    readonly $typeId: string;
    readonly $unreadable: {
        readonly [property: string]: string;
    };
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
export declare class NewFile {
    readonly name: string;
    readonly content: Blob;
    constructor(name: string, content: Blob);
}
/** A record of a type, whichever of its properties were read. */
export type Ref<T extends Row> = Pick<T, keyof Row>;
declare abstract class Asked<V> {
    protected abstract about(): Condition;
    /** Any comparison that DataGram knows, such as `near` for a place. */
    cond(op: string, value?: unknown): Condition;
    eq(value: V | Days): Condition;
    ne(value: V | Days): Condition;
    gt(value: V | Days): Condition;
    gte(value: V | Days): Condition;
    lt(value: V | Days): Condition;
    lte(value: V | Days): Condition;
    oneOf(...values: V[]): Condition;
    noneOf(...values: V[]): Condition;
}
/** A property of a type, for conditions, sorting and sums. */
export declare class Prop<V> extends Asked<V> {
    readonly property: string;
    readonly kind: Kind;
    constructor(property: string, kind: Kind);
    protected about(): Condition;
    isSet(): Condition;
    isEmpty(): Condition;
    like(shape: string): Condition;
}
/** A value that DataGram works out for each record of one question, with a formula as on the Ontology page:
 *
 *     const overdue = Worked.number("overdue", "total(Invoice, amount, due < today())");
 *     for await (const c of dg.objects(Customer).workOut(overdue).where(overdue.gt("1000"))) console.log(c.$title, overdue.of(c));
 */
export declare class Worked<V> extends Prop<V> {
    readonly formula: string;
    constructor(name: string, formula: string, kind: Kind);
    static number(name: string, formula: string): Worked<string | number>;
    static day(name: string, formula: string): Worked<string>;
    static text(name: string, formula: string): Worked<string>;
    static yesNo(name: string, formula: string): Worked<boolean>;
    /** The value of a record that was read with it, a number as text. Null if it cannot be known, or if whoever asks may not see it. */
    of(record: Row): Exclude<V, number> | null;
}
/** How many records of one link a record has. */
export declare class Count extends Asked<number> {
    private readonly linkId;
    constructor(linkId: string);
    protected about(): Condition;
}
/** A link of a type, which leads to records of another one. */
export declare class Link<T extends Row> {
    readonly linkId: string;
    readonly typeId: string;
    readonly back: boolean;
    readonly _row?: T;
    constructor(linkId: string, typeId: string, back?: boolean);
    /** How many there are, in a condition. Not for a link with details. */
    count(): Count;
}
type Props = {
    readonly [name: string]: Prop<any>;
};
/** What the library knows of a type. */
export interface ObjectType<T extends Row> {
    readonly typeId: string;
    readonly typeName: string;
    readonly key: string | null;
    readonly props: Props;
    readonly links: {
        readonly [name: string]: Link<any>;
    };
    readonly _row?: T;
}
export interface Page<T> {
    readonly records: T[];
    readonly next: string | null;
}
/** What is different among watched records. `records` are all of them now. A record is gone when it no longer meets the
 * conditions, was removed, or may no longer be seen. */
export interface Change<T> {
    readonly records: T[];
    readonly added: T[];
    readonly changed: T[];
    readonly gone: T[];
}
/** With `every` DataGram is asked only every so many seconds, 2 at least. Without it news comes at once. `onError` gets what ended the watching. Without it that is
 * thrown where nobody catches it, so that it is not lost. */
export interface Watching {
    readonly every?: number;
    readonly onError?: (error: DataGramError) => void;
}
/** One group of a sum. `name` is null for the records without a value to split by. */
export interface Group<V> {
    readonly name: string | null;
    readonly value: V | null;
    readonly records: number;
}
/** The groups that DataGram shows, 50 at most, and how many more there are. */
export interface Groups<V> {
    readonly groups: Group<V>[];
    readonly hidden: number;
    readonly warning: string | null;
}
/** The value of a metric now. `leftOut` says how many records it could not use, and why. */
export interface Metric {
    readonly value: string | null;
    readonly records: number;
    readonly leftOut: {
        readonly [why: string]: number;
    };
    readonly warning: string | null;
    readonly groups: Groups<string>;
}
/** An action that was asked for. It is `waiting` until a person decides, or `applied` if it was done at once. `possible` is the
 * answer to a check, and `collected` means that `together` sends it. */
export interface Run {
    readonly id: string | null;
    readonly action: string;
    readonly status: string;
    readonly objectId: string | null;
}
/** `why` is read by the person who decides. The same `key` never asks twice. With `checkOnly` nothing is kept. */
export interface Ask {
    readonly why: string;
    readonly key?: string;
    readonly checkOnly?: boolean;
}
export type Every = "hour" | "day" | "week" | "month" | "quarter" | "year";
export interface Split {
    readonly every?: Every;
    readonly yearStarts?: number;
    readonly bands?: number[];
    readonly width?: number;
}
interface Step {
    object_type_id: string;
    link?: string;
    back?: true;
    conditions?: Condition[];
    details?: Condition[];
}
interface Joined {
    readonly op: "union" | "intersect" | "subtract";
    readonly sets: object[];
}
interface Way {
    readonly steps: Step[];
    readonly ids?: string[] | undefined;
    readonly among?: Joined | undefined;
    readonly names?: string[];
    readonly sort?: {
        sort: string;
        descending: boolean;
    };
    readonly fixed?: boolean;
    readonly split?: {
        [part: string]: unknown;
    };
    readonly worked?: WorkedOut[] | undefined;
}
interface WorkedOut {
    readonly object_type_id: string;
    readonly name: string;
    readonly formula: string;
    readonly type: string;
}
/** Some records of a type. Nothing is read until they are looped over, counted or added up, and each call gives a new set,
 * so one can be kept and narrowed down in several ways. */
export declare class Records<T extends Row> implements AsyncIterable<T> {
    private readonly client;
    private readonly type;
    private readonly way;
    constructor(client: Client, type: ObjectType<any>, way: Way);
    private changed;
    private query;
    /** Those that meet every one of the conditions. */
    where(...conditions: Condition[]): Records<T>;
    /** What these are linked to, each record once. `details` are conditions on what is in between, for a link with details. */
    to<S extends Row>(link: Link<S>, ...details: Condition[]): Records<S>;
    /** Those that are in this set or in any of the others, each record once. At most 20 sets can be joined. */
    union(...others: Records<Row & Pick<T, "$type">>[]): Records<T>;
    /** Those that are in this set and in all of the others. */
    intersect(...others: Records<Row & Pick<T, "$type">>[]): Records<T>;
    /** Those that are in this set and in none of the others. */
    subtract(...others: Records<Row & Pick<T, "$type">>[]): Records<T>;
    private join;
    /** Work these out for each record, 10 at most in one question. Then conditions, sorting, sums and groups can use them too, and
     * `value.of(record)` gives them. For the records of one type, not of an interface. */
    workOut(...values: Worked<any>[]): Records<T>;
    /** Read only these properties, which is quicker. */
    select<K extends Exclude<keyof T, keyof Row> & string>(...names: K[]): Records<Pick<T, K | keyof Row>>;
    /** Records without a value come last. In a long list each page then takes as long as the whole. */
    orderBy(prop: Prop<any>, descending?: boolean): Records<T>;
    /** Read them as they all are when the reading starts, whatever changes meanwhile. At most 100,000 records, within 10 minutes.
     * In a sort order this is also quicker, because the list is sorted once. */
    fixed(): Records<T>;
    /** Up to `size` records, 1,000 at most, and what to give as `after` for the next ones. There are no more when `next` is
     * null. A page can have fewer records than you asked for and still not be the last one. */
    page(size?: number, after?: string | null): Promise<Page<T>>;
    /** Tells `onChange` what there is now, all of it as `added`, and then each change to these records, 1,000 at most. Call what it
     * gives back to stop. News usually comes within a second. All lists that one client watches share one connection, up to 20 of them.
     * What changes and changes back at once is not seen. While DataGram cannot be reached the watching goes on, up to a minute
     * between two tries, and a tab in the background does not ask. */
    watch(onChange: (change: Change<T>) => void, how?: Watching): () => void;
    private worked;
    private columns;
    private props;
    private all;
    private made;
    [Symbol.asyncIterator](): AsyncIterator<T>;
    /** The first `n` of them. */
    take(n: number): Promise<T[]>;
    first(): Promise<T | null>;
    /** The one with this key, such as an invoice number. */
    get(key: string | number): Promise<T | null>;
    private sums;
    private one;
    count(): Promise<number>;
    /** The total, or null if no record has a value. Amounts in more than one currency are refused. */
    sum(prop: Prop<any>): Promise<string | null>;
    avg(prop: Prop<any>): Promise<string | null>;
    min<V>(prop: Prop<V>): Promise<V | null>;
    max<V>(prop: Prop<V>): Promise<V | null>;
    /** The value that so many of a hundred are at or below. 50 is the median. */
    percentile(prop: Prop<any>, percentile?: number): Promise<string | null>;
    /** How many different values there are. */
    different(prop: Prop<any>): Promise<number>;
    /** Put them into groups: by a value, by dates (`{ every: "month" }`), by bands of a number or in steps of one width. */
    split(prop: Prop<any>, how?: Split): Records<T>;
    /** The groups of `split`, each with its count or with what `prop` adds up to. */
    groups(aggregate?: "count" | "sum" | "avg" | "min" | "max" | "count_distinct", prop?: Prop<any>): Promise<Groups<string>>;
}
interface Found {
    id: string;
    type_id: string;
    title: string;
    values: {
        [property: string]: unknown;
    };
    unreadable?: {
        [property: string]: string;
    };
}
/** A list that somebody watches. `seen` is the mark of its last answer. */
interface Followed {
    readonly ask: () => object;
    seen: string | null;
    readonly got: (found: Found[], hidden: string[] | undefined) => void;
    readonly ended: (error: unknown) => void;
}
/** The connection to one workspace. */
export declare class Client {
    private readonly types;
    private readonly version;
    private readonly base;
    private readonly token;
    private readonly timeout;
    private readonly ears;
    private many;
    private readonly files;
    constructor(options: {
        token: string | (() => Promise<string>);
        url?: string;
        timeout?: number;
    }, url: string, version: string, types: ObjectType<any>[]);
    /** @internal */
    type(typeId: string): ObjectType<any>;
    /** @internal */
    call(method: "GET" | "POST", path: string, body?: object, end?: AbortSignal): Promise<unknown>;
    /** Lists that wait for news at once share one question, 20 at most. One with its own pace has its own.
     * @internal */
    listen(one: Followed, every?: number): () => void;
    private signed;
    /** What is in a file that a record holds, 10 MB at most. It does not say what kind of file it is: show one on a page only if
     * you know what it is. */
    read(file: AttachedFile): Promise<Blob>;
    /** The records of a type, or those among them with these DataGram ids. */
    objects<T extends Row>(type: ObjectType<T>, ids?: string[]): Records<T>;
    /** The records that a link leads to from one record. */
    linked<S extends Row>(record: Row, link: Link<S>): Records<S>;
    /** What became of an action that was asked for: waiting, applied, rejected, undone or withdrawn. */
    run(id: string): Promise<Run>;
    /** Whether the types changed since this library was written. */
    changed(): Promise<boolean>;
    /** @internal */
    act(name: string, record: Row | null, given: object, ask: Ask): Promise<Run>;
    /** Collects the actions that `ask` asks for, 20 at most, and then asks for all of them, or for none if one is refused. `ask` does
     * not wait for anything: `dg.together(() => { dg.actions.pay(a, {}, { why }); dg.actions.pay(b, {}, { why }); })`. */
    together(ask: () => void, how?: {
        readonly checkOnly?: boolean;
    }): Promise<Run[]>;
    private send;
    private give;
    /** @internal */
    ask(name: string, given: object): Promise<unknown>;
    /** @internal */
    askRecords<T extends Row>(name: string, given: object, type: ObjectType<T>): Promise<T[]>;
    /** @internal */
    metric(name: string): Promise<Metric>;
}
export {};
