export class DataGramError extends Error {
    status;
    constructor(message, status = 0) {
        super(message);
        this.name = "DataGramError";
        this.status = status;
    }
}
export const days = (fromToday) => ({ fromToday });
export class NewFile {
    name;
    content;
    constructor(name, content) { this.name = name; this.content = content; }
}
class Asked {
    cond(op, value) {
        if (isDays(value))
            return { ...this.about(), op, days_from_today: value.fromToday };
        return op === "is_set" || op === "is_empty" ? { ...this.about(), op } : { ...this.about(), op, value };
    }
    eq(value) { return this.cond("eq", value); }
    ne(value) { return this.cond("ne", value); }
    gt(value) { return this.cond("gt", value); }
    gte(value) { return this.cond("gte", value); }
    lt(value) { return this.cond("lt", value); }
    lte(value) { return this.cond("lte", value); }
    oneOf(...values) { return this.cond("in", values); }
    noneOf(...values) { return this.cond("not_in", values); }
}
export class Prop extends Asked {
    property;
    kind;
    constructor(property, kind) { super(); this.property = property; this.kind = kind; }
    about() { return { property: this.property }; }
    isSet() { return this.cond("is_set"); }
    isEmpty() { return this.cond("is_empty"); }
    like(shape) { return this.cond("like", shape); }
}
const WORKED = Symbol("worked out");
export class Worked extends Prop {
    formula;
    constructor(name, formula, kind) { super(name, kind); this.formula = formula; }
    static number(name, formula) { return new Worked(name, formula, "decimal"); }
    static day(name, formula) { return new Worked(name, formula, "date"); }
    static text(name, formula) { return new Worked(name, formula, "text"); }
    static yesNo(name, formula) { return new Worked(name, formula, "boolean"); }
    of(record) {
        const known = record[WORKED];
        if (!known || !(this.property in known))
            throw new DataGramError(`${this.property} was not worked out for this record. Say workOut() before it is read`);
        return checked(known[this.property] ?? null, this.kind);
    }
}
export class Count extends Asked {
    linkId;
    constructor(linkId) { super(); this.linkId = linkId; }
    about() { return { link_type_id: this.linkId }; }
}
export class Link {
    linkId;
    typeId;
    back;
    constructor(linkId, typeId, back = false) { this.linkId = linkId; this.typeId = typeId; this.back = back; }
    count() { return new Count(this.linkId); }
}
const define = () => (d) => d;
export class Records {
    client;
    type;
    way;
    constructor(client, type, way) { this.client = client; this.type = type; this.way = way; }
    changed(more) { return new Records(this.client, this.type, { ...this.way, ...more }); }
    query(more) { return { steps: this.way.steps, ...(this.way.ids && { ids: this.way.ids }), ...(this.way.among && { among: this.way.among }), ...(this.way.worked && { worked_out: this.way.worked }), ...more }; }
    where(...conditions) {
        if (conditions.length === 0)
            return this;
        const last = this.way.steps[this.way.steps.length - 1];
        return this.changed({ steps: [...this.way.steps.slice(0, -1), { ...last, conditions: [...(last.conditions ?? []), ...conditions] }] });
    }
    to(link, ...details) {
        const step = { object_type_id: link.typeId, link: link.linkId, ...(link.back && { back: true }), ...(details.length > 0 && { details }) };
        return new Records(this.client, this.client.type(link.typeId), { steps: [...this.way.steps, step], ids: this.way.ids, among: this.way.among, worked: this.way.worked });
    }
    union(...others) { return this.join("union", others); }
    intersect(...others) { return this.join("intersect", others); }
    subtract(...others) { return this.join("subtract", others); }
    join(op, others) {
        if (others.length === 0)
            return this;
        const { steps, ids, among } = this.way, only = steps[0];
        const plain = steps.length === 1 && !only.conditions?.length && !ids;
        const soFar = plain && among?.op === op ? among.sets : [this.query({})];
        return this.changed({ steps: [{ object_type_id: this.type.typeId }], ids: undefined, among: { op, sets: [...soFar, ...others.map((o) => o.query({}))] } });
    }
    workOut(...values) {
        const made = values.map((v) => ({ object_type_id: this.type.typeId, name: v.property, formula: v.formula, type: v.kind }));
        return this.changed({ worked: [...(this.way.worked ?? []), ...made] });
    }
    select(...names) {
        return new Records(this.client, this.type, { ...this.way, names });
    }
    orderBy(prop, descending = false) { return this.changed({ sort: { sort: prop.property, descending } }); }
    fixed() { return this.changed({ fixed: true }); }
    async page(size = 100, after = null) {
        const got = await this.client.call("POST", "objects", this.query({
            size, columns: this.columns(), ...(this.way.fixed && { fixed: true }), ...(after !== null && { after }), ...this.way.sort,
        }));
        return { records: this.all(got.objects, got.hidden), next: got.next };
    }
    watch(onChange, how = {}) {
        let on = true, before = new Map();
        const stop = this.client.listen({
            ask: () => this.query({ columns: this.columns(), ...this.way.sort }), seen: null,
            got: (found, closed) => {
                const rows = this.all(found, closed);
                const now = new Map(rows.map((r, n) => [r.$id, [JSON.stringify([found[n], r.$hidden]), r]])), was = before;
                before = now;
                onChange({
                    records: rows, added: rows.filter((r) => !was.has(r.$id)), gone: [...was.values()].map(([, r]) => r).filter((r) => !now.has(r.$id)),
                    changed: rows.filter((r) => was.has(r.$id) && was.get(r.$id)[0] !== now.get(r.$id)[0]),
                });
            },
            ended: (e) => {
                if (!on)
                    return;
                on = false;
                if (!how.onError || !(e instanceof DataGramError))
                    throw e;
                how.onError(e);
            },
        }, how.every);
        return () => { on = false; stop(); };
    }
    worked() { return (this.way.worked ?? []).filter((w) => w.object_type_id === this.type.typeId).map((w) => w.name); }
    columns() { return [...this.props().map(([, p]) => p.property), ...this.worked()]; }
    props() {
        const all = Object.entries(this.type.props), names = this.way.names;
        return names ? all.filter(([n]) => names.includes(n)) : all;
    }
    all(found, closed = []) {
        const props = this.props(), hidden = props.filter(([, p]) => closed.includes(p.property)).map(([n]) => n);
        hidden.push(...this.worked().filter((n) => closed.includes(n)));
        return found.map((o) => this.made(o, props, hidden));
    }
    made(o, props, $hidden) {
        const row = { $id: o.id, $title: o.title, $type: this.type.typeName, $typeId: o.type_id, $unreadable: o.unreadable ?? {}, $hidden };
        for (const [name, p] of props) {
            const v = checked(o.values[p.property] ?? null, p.kind);
            row[name] = v === null ? null : p.kind === "file" ? attachedTo(o, v) : p.kind === "list of file" ? v.map((x) => attachedTo(o, x)) : v;
        }
        const worked = this.worked();
        if (worked.length > 0)
            row[WORKED] = Object.fromEntries(worked.map((n) => [n, o.values[n] ?? null]));
        return row;
    }
    async *[Symbol.asyncIterator]() {
        let after = null;
        do {
            const got = await this.page(1000, after);
            yield* got.records;
            after = got.next;
        } while (after !== null);
    }
    async take(n) {
        const out = [], these = n > 1000 ? this : this.changed({ fixed: false });
        let after = null;
        while (out.length < n) {
            const got = await these.page(Math.min(1000, n - out.length), after);
            out.push(...got.records);
            after = got.next;
            if (after === null)
                break;
        }
        return out;
    }
    async first() { return (await this.take(1))[0] ?? null; }
    async get(key) {
        if (this.type.key === null)
            throw new DataGramError(`${this.type.typeName} has no key that this token can see`);
        return this.where({ property: this.type.key, op: "eq", value: key }).first();
    }
    async sums(aggregate, prop, more = {}) {
        return await this.client.call("POST", "aggregate", this.query({ aggregate, ...(prop && { property: prop.property }), ...this.way.split, ...more }));
    }
    async one(aggregate, prop, more = {}) {
        if (this.way.split)
            throw new DataGramError("These are split into groups. Use groups()");
        const got = await this.sums(aggregate, prop, more);
        if (got.warning)
            throw new DataGramError(`${got.warning}. Narrow the records down, or split them`);
        return got.value;
    }
    async count() { return Number(await this.one("count")); }
    async sum(prop) { return text(await this.one("sum", prop)); }
    async avg(prop) { return text(await this.one("avg", prop)); }
    async min(prop) { return result(await this.one("min", prop), prop.kind); }
    async max(prop) { return result(await this.one("max", prop), prop.kind); }
    async percentile(prop, percentile = 50) { return text(await this.one("percentile", prop, { percentile })); }
    async different(prop) { return Number(await this.one("count_distinct", prop)); }
    split(prop, how = {}) {
        return this.changed({ split: {
                group_by: prop.property, ...(how.every && { group_every: how.every }), ...(how.yearStarts && { year_starts: how.yearStarts }),
                ...(how.bands && { group_bands: how.bands }), ...(how.width && { group_width: how.width }),
            } });
    }
    async groups(aggregate = "count", prop) {
        if (!this.way.split)
            throw new DataGramError("Say first what to split by, with split()");
        return grouped(await this.sums(aggregate, prop));
    }
}
class Ear {
    client;
    every;
    held;
    lists = [];
    running = false;
    wait = 0;
    lost = 0;
    stopped;
    awake;
    constructor(client, every, held) { this.client = client; this.every = every; this.held = held; }
    get size() { return this.lists.length; }
    add(one) {
        this.lists.push(one);
        if (this.running)
            this.again();
        else {
            this.running = true;
            void this.run();
        }
        return () => { this.drop(one); if (this.lists.length === 0)
            this.again(); };
    }
    drop(one) { this.lists = this.lists.filter((x) => x !== one); }
    again() { this.stopped?.abort(); this.awake?.(); }
    end(one, error) {
        if (!this.lists.includes(one))
            return;
        this.drop(one);
        void Promise.resolve().then(() => one.ended(error));
    }
    async run() {
        await Promise.resolve();
        while (this.lists.length > 0) {
            const lost = this.lost;
            await this.ask();
            if (this.wait > 0 && this.lists.length > 0 && (this.lost > lost || this.lists.every((x) => x.seen !== null))) {
                await new Promise((done) => {
                    const timer = setTimeout(done, this.wait);
                    this.awake = () => { clearTimeout(timer); done(); };
                });
                this.awake = undefined;
            }
        }
        this.running = false;
    }
    async ask() {
        const away = globalThis.document?.hidden;
        const these = away ? this.lists.filter((x) => x.seen === null) : [...this.lists];
        if (these.length === 0) {
            this.wait = this.every;
            return;
        }
        const stopped = this.stopped = new AbortController();
        let got;
        try {
            got = await this.client.call("POST", "watch/many", {
                lists: these.map((x) => ({ ...x.ask(), ...(x.seen !== null && { seen: x.seen }) })), ...(this.held && { wait: this.held }),
            }, stopped.signal);
        }
        catch (e) {
            if (stopped.signal.aborted)
                this.wait = 0;
            else if (e instanceof DataGramError && (e.status === 0 || e.status === 429 || e.status >= 500)) {
                this.lost++;
                this.wait = Math.min(60_000, Math.max(this.every, this.wait) * 2);
            }
            else
                these.forEach((x) => this.end(x, e));
            return;
        }
        finally {
            this.stopped = undefined;
        }
        this.wait = got.held ? 0 : this.every;
        these.forEach((x, n) => {
            const said = got.lists[n];
            if (!this.lists.includes(x))
                return;
            if (said.problem !== undefined)
                return this.end(x, new DataGramError(said.problem, said.status));
            if (said.objects === null)
                return;
            this.wait ||= 500;
            x.seen = said.mark;
            try {
                x.got(said.objects, said.hidden);
            }
            catch (e) {
                this.end(x, e);
            }
        });
    }
}
export class Client {
    types;
    version;
    base;
    token;
    timeout;
    ears = [];
    many = null;
    files = new WeakMap();
    constructor(options, url, version, types) {
        this.types = types;
        this.version = version;
        const to = (options.url ?? url).replace(/\/+$/, "");
        const token = typeof options.token === "string" ? options.token.trim() : options.token;
        if (!token)
            throw new DataGramError("Give a token of the workspace");
        let at;
        try {
            at = new URL(to);
        }
        catch {
            throw new DataGramError("Give the address of DataGram as url");
        }
        if (at.protocol !== "https:" && !(at.protocol === "http:" && ["localhost", "127.0.0.1", "[::1]"].includes(at.hostname))) {
            throw new DataGramError("The address of DataGram starts with https://, so that nobody on the way can read the token");
        }
        this.base = `${to}/api/dg/v1/`;
        this.token = token;
        this.timeout = options.timeout ?? 60_000;
    }
    type(typeId) {
        const found = this.types.find((t) => t.typeId === typeId);
        if (!found)
            throw new DataGramError(`${typeId} is not a type of this library`);
        return found;
    }
    async call(method, path, body, end) {
        return sent(this.base + path, {
            method, headers: { ...await this.signed(), accept: "application/json", "content-type": "application/json" },
            ...(body && { body: JSON.stringify(body) }), ...(end && { signal: end }),
        }, this.timeout);
    }
    listen(one, every) {
        if (every !== undefined)
            return new Ear(this, Math.max(2, every) * 1000, 0).add(one);
        let ear = this.ears.find((x) => x.size < 20);
        if (!ear)
            this.ears.push(ear = new Ear(this, 5000, Math.min(25, Math.floor(this.timeout / 2000))));
        return ear.add(one);
    }
    async signed() {
        return { authorization: `Bearer ${typeof this.token === "string" ? this.token : await this.token()}` };
    }
    async read(file) {
        if (file.fileId === null)
            throw new DataGramError(`${file.name} is only a name, no file was attached`);
        const path = ["objects", file.typeId, file.objectId, "files", file.fileId].map(encodeURIComponent).join("/");
        return taken(this.base + path, { headers: await this.signed() }, this.timeout, (answer) => answer.blob());
    }
    objects(type, ids) {
        return new Records(this, type, { steps: [{ object_type_id: type.typeId }], ids });
    }
    linked(record, link) {
        return new Records(this, this.type(record.$typeId), { steps: [{ object_type_id: record.$typeId }], ids: [record.$id] }).to(link);
    }
    async run(id) { return ran(await this.call("GET", `runs/${encodeURIComponent(id)}`)); }
    async changed() { return (await this.call("GET", "ontology")).version !== this.version; }
    async act(name, record, given, ask) {
        const one = { action: name, object_id: record?.$id ?? null, given, why: ask.why, key: ask.key ?? null };
        if (this.many === null)
            return (await this.send([one], ask.checkOnly ?? false, false))[0];
        if (ask.checkOnly)
            throw new DataGramError("Say checkOnly for all of them, as the second input of together");
        this.many.push(one);
        return { id: null, action: name, status: "collected", objectId: one.object_id };
    }
    async together(ask, how = {}) {
        if (this.many !== null)
            throw new DataGramError("One block of actions cannot be inside another");
        const many = this.many = [];
        try {
            ask();
        }
        finally {
            this.many = null;
        }
        return many.length ? this.send(many, how.checkOnly ?? false, true) : [];
    }
    async send(many, checkOnly, together) {
        const used = [];
        const forget = () => used.forEach(([file, at]) => this.files.get(file)?.delete(at));
        let got;
        try {
            const asks = [];
            for (const [n, { given, ...rest }] of many.entries()) {
                const parameters = filled(given);
                for (const [k, v] of Object.entries(parameters)) {
                    const values = [];
                    for (const x of Array.isArray(v) ? v : [v]) {
                        if (!(x instanceof NewFile)) {
                            values.push(x);
                            continue;
                        }
                        const at = JSON.stringify([n, rest.action, rest.object_id, k]), sentBefore = this.files.get(x) ?? new Map();
                        this.files.set(x, sentBefore);
                        used.push([x, at]);
                        if (!sentBefore.has(at))
                            sentBefore.set(at, await this.give(rest.action, x));
                        values.push(sentBefore.get(at));
                    }
                    parameters[k] = Array.isArray(v) ? values : values[0];
                }
                asks.push({ ...rest, parameters });
            }
            if (together)
                got = (await this.call("POST", "batch", { asks, check_only: checkOnly })).runs;
            else {
                const { action, ...one } = asks[0];
                got = [await this.call("POST", `actions/${action}`, { ...one, check_only: checkOnly })];
            }
        }
        catch (e) {
            if (e instanceof DataGramError && e.status !== 0 && e.status < 500)
                forget();
            throw e;
        }
        if (!checkOnly)
            forget();
        return got.map(ran);
    }
    async give(action, file) {
        const got = await sent(`${this.base}actions/${action}/files?filename=${encodeURIComponent(file.name)}`, {
            method: "POST", headers: { ...await this.signed(), accept: "application/json", "content-type": "application/octet-stream" }, body: file.content,
        }, this.timeout);
        return got.value;
    }
    async ask(name, given) {
        return (await this.call("POST", `functions/${encodeURIComponent(name)}`, { inputs: filled(given) })).value;
    }
    async askRecords(name, given, type) {
        const got = await this.call("POST", `functions/${encodeURIComponent(name)}`, { inputs: filled(given) });
        const ids = got.records.map((r) => r.id);
        const found = new Map();
        for (let i = 0; i < ids.length; i += 1000)
            for await (const r of this.objects(type, ids.slice(i, i + 1000)))
                found.set(r.$id, r);
        return ids.flatMap((i) => found.get(i) ?? []);
    }
    async metric(name) {
        const got = await this.call("GET", `metrics/${name}`);
        return { value: text(got.value), records: got.objects_used, leftOut: got.left_out, warning: got.warning, groups: grouped(got) };
    }
}
async function sent(url, how, timeout = 60_000) {
    return taken(url, how, timeout, (answer) => answer.json());
}
function until(timeout, end) {
    const late = AbortSignal.timeout(timeout);
    if (!end)
        return late;
    const either = new AbortController();
    for (const one of [late, end]) {
        if (one.aborted)
            either.abort(one.reason);
        one.addEventListener("abort", () => either.abort(one.reason), { once: true });
    }
    return either.signal;
}
async function taken(url, how, timeout, read) {
    let answer;
    try {
        answer = await fetch(url, { ...how, redirect: "error", credentials: "omit", signal: until(timeout, how.signal) });
        if (answer.ok)
            return await read(answer);
    }
    catch (e) {
        throw new DataGramError(`DataGram could not be reached: ${e instanceof Error ? e.message : String(e)}`);
    }
    throw new DataGramError(why(await answer.json().catch(() => null)) || `DataGram answered ${answer.status}`, answer.status);
}
function attachedTo(o, v) {
    const said = /^(.+) \[(at_[0-9a-z]+)\]$/s.exec(String(v));
    return { name: said?.[1] ?? String(v), fileId: said?.[2] ?? null, objectId: o.id, typeId: o.type_id };
}
function isDays(v) { return typeof v === "object" && v !== null && "fromToday" in v; }
function text(v) { return v === null || v === undefined ? null : String(v); }
function result(v, kind) { return v === null || v === undefined ? null : kind === "integer" ? checked(Number(v), kind) : String(v); }
function answered(v, kind) {
    if (v === null || v === undefined)
        return null;
    return Array.isArray(v) ? v.map((x) => answered(x, kind.replace("list of ", ""))) : kind === "decimal" ? String(v) : v;
}
function checked(v, kind = "") {
    if ((kind === "integer" ? v !== null : Number.isInteger(v)) && !Number.isSafeInteger(v))
        throw new DataGramError(`${String(v)} is too large for a JavaScript number`);
    if (typeof v === "object" && v !== null)
        Object.values(v).forEach((x) => checked(x));
    return v;
}
function grouped(got) {
    return { groups: (got.groups ?? []).map((g) => ({ name: g.group, value: text(g.value), records: g.objects })), hidden: got.groups_hidden ?? 0, warning: got.warning };
}
function filled(given) {
    const one = (v) => Array.isArray(v) ? v.map(one) : typeof v === "object" && v !== null && "$id" in v ? v.$id : v;
    return Object.fromEntries(Object.entries(given).filter(([, v]) => v !== null && v !== undefined).map(([k, v]) => [k, one(v)]));
}
function ran(said) {
    const r = said;
    return { id: r.id, action: r.action, status: r.status, objectId: r.object_id };
}
function why(said) {
    const answer = said, detail = answer?.detail ?? answer?.error_description;
    return Array.isArray(detail) ? detail.map((d) => `${(d.loc ?? []).slice(1).join(".")}: ${d.msg ?? ""}`).join("; ") : typeof detail === "string" ? detail : "";
}
