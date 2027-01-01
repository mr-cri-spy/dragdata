import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { Check, X } from "lucide-react";
import { get, post, setDraft, type NodeView } from "../api";
import { PageHead } from "../components/Shell";
import { Async, Badge, Empty, SourceChip, StatusPill, Tabs, TypeChip, useAction, useApi } from "../components/ui";
import { ApproveCard } from "../components/actions";
import { EffectView, Parts, type Effect, type Part } from "../components/drafts";
import { num, show, when } from "../format";
import { useOnEvents, useSession } from "../state";

const PAGE = 300;  // SHOWN_AT_ONCE on the server

interface Review {
  id: string; kind: "duplicate" | "conflict" | "extraction" | "agent_proposal" | "action_run" | "definition"; status: string; title: string; created_at: string;
  payload: Record<string, unknown>; resolution?: Record<string, unknown> | null; seen?: string;
  objects?: (NodeView & { properties: Record<string, unknown> })[];
}

function Duplicate({ r, ws, canEdit, onDone }: { r: Review; ws: string; canEdit: boolean; onDone: () => void }) {
  const ids = (r.payload.object_ids as string[]) ?? [];
  const objs = ids.map((id) => r.objects?.find((o) => o.id === id)).filter(Boolean) as NonNullable<Review["objects"]>;
  const [survivor, setSurvivor] = useState(ids[0]);
  const [note, setNote] = useState("");
  const { run, busy } = useAction();
  const shared = (r.payload.shared_properties as string[] | Record<string, unknown> | undefined) ?? [];
  const sharedNames = Array.isArray(shared) ? shared : Object.keys(shared);
  const keys = Array.from(new Set(objs.flatMap((o) => Object.keys(o.properties ?? {}))));
  const score = Number(r.payload.score ?? 0);
  const reasons = (r.payload.reasons as string[] | undefined) ?? [];
  return (
    <div className="stack">
      <div className="row wrap small">
        <Badge tone="info">Match score {Math.round(score * (score <= 1 ? 100 : 1))}{score <= 1 ? "%" : ""}</Badge>
        {reasons.length > 0
          ? <>{reasons.map((x) => <Badge key={x} tone={x.startsWith("Different") ? "warn" : ""}>{x}</Badge>)}</>
          : sharedNames.length > 0 && <span className="muted">Agree on {sharedNames.join(", ")}</span>}
      </div>
      <div className="side-by-side">
        {objs.map((o) => (
          <label key={o.id} className="choice" data-testid="dup-candidate">
            <div className="row between">
              <span className="row">
                {canEdit && r.status === "open" && <input type="radio" name={`surv-${r.id}`} checked={survivor === o.id} onChange={() => setSurvivor(o.id)} aria-label={`Keep ${o.title}`} />}
                <strong style={{ fontWeight: 500 }}>{o.title}</strong>
              </span>
              <Link className="xs" to={`/w/${ws}/objects/${o.id}`}>Open</Link>
            </div>
            <div className="row" style={{ margin: "4px 0 8px" }}><TypeChip name={o.type} />{o.key && <span className="mono xs faint">{o.key}</span>}<span className="xs faint">{o.sources} sources</span></div>
            <dl className="kv">
              {keys.map((k) => {
                const v = o.properties?.[k];
                const other = objs.find((x) => x.id !== o.id)?.properties?.[k];
                const same = show(v) === show(other);
                return (
                  <div key={k} style={{ display: "contents" }}>
                    <dt>{k}</dt>
                    <dd style={{ color: same ? undefined : "var(--warn)" }}>{show(v)}</dd>
                  </div>
                );
              })}
            </dl>
          </label>
        ))}
      </div>
      {canEdit && r.status === "open" && (
        <div className="row wrap">
          <input className="input grow" style={{ maxWidth: 360 }} placeholder="Note (optional)" value={note} onChange={(e) => setNote(e.target.value)} aria-label="Decision note" />
          <button className="btn primary" disabled={busy} onClick={() => run(() => post(`/workspaces/${ws}/reviews/${r.id}/resolve`, { decision: "approve", survivor_id: survivor, note }), "Merged. You can undo it from the object's history.").then(onDone)}>
            <Check size={14} /> Same entity, merge
          </button>
          <button className="btn" disabled={busy} onClick={() => run(() => post(`/workspaces/${ws}/reviews/${r.id}/resolve`, { decision: "reject", note }), "Kept separate").then(onDone)}>
            <X size={14} /> Different, keep both
          </button>
        </div>
      )}
    </div>
  );
}

function Conflict({ r, ws, canEdit, onDone }: { r: Review; ws: string; canEdit: boolean; onDone: () => void }) {
  const values = (r.payload.values as { value: unknown; sources: { filename: string; location: unknown; assertion_id: string }[] }[]) ?? [];
  const [choice, setChoice] = useState<number | null>(null);
  const { run, busy } = useAction();
  const obj = r.objects?.[0];
  return (
    <div className="stack">
      <p className="small muted">
        {obj ? <Link to={`/w/${ws}/objects/${obj.id}`}>{obj.title}</Link> : "An object"} has {values.length} different values for <strong>{String(r.payload.property)}</strong>. Choose the one you trust; the others stay as history.
      </p>
      <div className="stack tight">
        {values.map((v, i) => (
          <label key={i} className="choice" data-testid="conflict-value">
            <div className="row wrap">
              {canEdit && r.status === "open" && <input type="radio" name={`c-${r.id}`} checked={choice === i} onChange={() => setChoice(i)} />}
              <strong style={{ fontWeight: 500 }}>{show(v.value)}</strong>
              {v.sources.map((s) => <SourceChip key={s.assertion_id} filename={s.filename} location={s.location} />)}
            </div>
          </label>
        ))}
      </div>
      {canEdit && r.status === "open" && (
        <div className="row">
          <button className="btn primary" disabled={busy || choice === null} onClick={() => run(() => post(`/workspaces/${ws}/reviews/${r.id}/resolve`, { decision: "approve", value_index: choice }), "Value chosen").then(onDone)}>Use this value</button>
          <button className="btn" disabled={busy} onClick={() => run(() => post(`/workspaces/${ws}/reviews/${r.id}/resolve`, { decision: "reject" }), "Left unresolved").then(onDone)}>Dismiss</button>
        </div>
      )}
    </div>
  );
}

function Extraction({ r, ws, canEdit, onDone }: { r: Review; ws: string; canEdit: boolean; onDone: () => void }) {
  const { run, busy } = useAction();
  return (
    <div className="stack">
      <p className="small">{String(r.payload.reason ?? "The extractor flagged this file for a person to check.")}</p>
      <div className="row">
        <Link className="btn" to={`/w/${ws}/uploads`}>See the file's timeline</Link>
        {canEdit && r.status === "open" && <>
          <button className="btn primary" disabled={busy} onClick={() => run(() => post(`/workspaces/${ws}/reviews/${r.id}/resolve`, { decision: "approve" }), "Accepted").then(onDone)}>Accept extraction</button>
          <button className="btn" disabled={busy} onClick={() => run(() => post(`/workspaces/${ws}/reviews/${r.id}/resolve`, { decision: "reject" }), "Rejected").then(onDone)}>Reject</button>
        </>}
      </div>
    </div>
  );
}


/** A change to a definition that an editor asked for. An owner decides, and the person who asked can take it back. */
function Definition({ r, ws, role, me, onDone }: { r: Review; ws: string; role: string; me: string; onDone: () => void }) {
  const p = r.payload as { rows: Part[]; steps?: { id: string; title: string; rows: Part[] }[]; by: string; by_email: string };
  const [effect, setEffect] = useState<Effect | null>(null);
  const { run, busy } = useAction();
  const open = r.status === "open", owner = role === "owner";
  // ``seen`` stands for the changes on this card. If somebody sent others under the same id, nothing is approved and the card shows those.
  const decide = (decision: "approve" | "reject", ok: string) => run(() => post(`/workspaces/${ws}/reviews/${r.id}/resolve`, { decision, seen: r.seen }), ok).then(() => onDone());
  return (
    <div className="stack" data-testid="definition-card">
      <p className="small">{p.by === me ? "You ask" : `${p.by_email} asks`} for {p.steps ? "these changes to definitions, all at once" : "this change to a definition"}.</p>
      {p.steps ? p.steps.map((x) => <section key={x.id} className="stack tight"><h4>{x.title}</h4><Parts rows={x.rows} after="After approval" /></section>) : <Parts rows={p.rows} after="After approval" />}
      {effect && <EffectView effect={effect} after="After approval" />}
      {open && (role !== "viewer" || p.by === me) && (
        <div className="row wrap">
          {role !== "viewer" && (owner || p.steps || p.rows.length > 0) && <button className="btn" disabled={busy} onClick={() => void run(() => get<Effect>(`/workspaces/${ws}/reviews/${r.id}/effect`)).then((x) => { if (x) setEffect(x); })}>See what would change</button>}
          {p.steps && <button className="btn" onClick={() => { setDraft(ws, r.id); location.assign("ontology"); }}>Look around in it</button>}
          {owner && <button className="btn primary" disabled={busy} onClick={() => decide("approve", "Approved and changed")}><Check size={14} /> Approve and change</button>}
          {(owner || p.by === me) && <button className="btn" disabled={busy} onClick={() => decide("reject", owner ? "Rejected" : "Taken back")}><X size={14} /> {owner ? "Reject" : "Take back"}</button>}
          {!owner && <span className="small muted">An owner decides.</span>}
        </div>
      )}
    </div>
  );
}

export function Reviews() {
  const { ws = "" } = useParams();
  const { workspaces, user } = useSession();
  const role = workspaces.find((w) => w.id === ws)?.role ?? "viewer", canEdit = role !== "viewer";
  const [status, setStatus] = useState<"open" | "all">("open");
  const [kind, setKind] = useState<"all" | "duplicate" | "conflict" | "extraction" | "approval" | "definition">("all");
  const [skip, setSkip] = useState(0);
  const state = useApi<{ items: Review[]; more: boolean; counts: Record<string, number> }>(`/workspaces/${ws}/reviews?status=${status}${kind === "all" ? "" : `&kind=${kind}`}${skip ? `&skip=${skip}` : ""}`, [ws]);
  const duplicates = state.data?.counts.duplicate ?? 0;
  useOnEvents(state.reload, 1500);

  return (
    <>
      <PageHead title="Review queue" sub="Decisions DataGram will not make on its own: requested changes, possible duplicates, conflicting values and files that need a person to check." />
      <div className="row between wrap" style={{ marginBottom: 4 }}>
        <Tabs label="Review kind" value={kind} onChange={(k) => { setKind(k); setSkip(0); }} tabs={[
          { id: "all", label: "All" }, { id: "approval", label: "Approvals" }, { id: "definition", label: "Definitions" }, { id: "duplicate", label: "Duplicates" }, { id: "conflict", label: "Conflicts" }, { id: "extraction", label: "Extraction issues" },
        ]} />
        <div className="seg" role="group" aria-label="Status">
          <button aria-pressed={status === "open"} onClick={() => { setStatus("open"); setSkip(0); }}>Open</button>
          <button aria-pressed={status === "all"} onClick={() => { setStatus("all"); setSkip(0); }}>All</button>
        </div>
      </div>
      {status === "open" && kind === "duplicate" && duplicates > 20 && role === "owner" && (
        <p className="small muted">{num(duplicates)} possible duplicates, the most certain ones first. You can merge all that are nearly certain at once: <Link to={`/w/${ws}/ontology`}>Ontology</Link>, on their type, Finding duplicates.</p>
      )}
      <Async state={state}>
        {(got) => {
          // While another kind is fetched, the cards of the one before are still here.
          const more = got.more, items = got.items.filter((r) => kind === "all" || (kind === "approval" ? r.kind === "agent_proposal" || r.kind === "action_run" : r.kind === kind));
          if (!items.length && !skip && !more && !state.loading) return <div className="panel"><Empty title={status === "open" ? "Nothing waiting for a decision" : "No review tasks yet"}><p>Possible duplicates and conflicting values show up here as files are processed.</p></Empty></div>;
          return (
            <div className="stack">
              {items.map((r) => (
                <section key={r.id} className="panel" data-testid="review" data-kind={r.kind} aria-label={r.title}>
                  <div className="panel-head">
                    <div className="row wrap">
                      <Badge tone={r.kind === "conflict" ? "warn" : r.kind === "extraction" ? "bad" : "info"}>{r.kind === "agent_proposal" || r.kind === "action_run" ? "approval" : r.kind}</Badge>
                      <h3>{r.title}</h3>
                    </div>
                    <div className="row"><StatusPill state={r.status} /><span className="xs faint">{when(r.created_at)}</span></div>
                  </div>
                  <div className="panel-body">
                    {r.kind === "duplicate" && <Duplicate r={r} ws={ws} canEdit={canEdit} onDone={state.reload} />}
                    {r.kind === "conflict" && <Conflict r={r} ws={ws} canEdit={canEdit} onDone={state.reload} />}
                    {r.kind === "extraction" && <Extraction r={r} ws={ws} canEdit={canEdit} onDone={state.reload} />}
                    {(r.kind === "agent_proposal" || r.kind === "action_run") && <ApproveCard r={r} ws={ws} canEdit={canEdit} onDone={state.reload} />}
                    {r.kind === "definition" && <Definition key={r.seen} r={r} ws={ws} role={role} me={user.id} onDone={state.reload} />}
                    {r.status !== "open" && r.resolution && <p className="xs faint" style={{ marginTop: 8 }}>Resolution: {JSON.stringify(r.resolution)}</p>}
                  </div>
                </section>
              ))}
              {!items.length && !state.loading && <p className="small muted">Nothing on this page is for you to see.{more && " There is more after it."}</p>}
              {(more || skip > 0) && (
                <div className="row">
                  <button className="btn" disabled={!skip || state.loading} onClick={() => { setSkip(Math.max(0, skip - PAGE)); scrollTo(0, 0); }}>Earlier</button>
                  <button className="btn" disabled={!more || state.loading} onClick={() => { setSkip(skip + PAGE); scrollTo(0, 0); }}>More</button>
                  <span className="small muted">From number {num(skip + 1)}</span>
                </div>
              )}
            </div>
          );
        }}
      </Async>
    </>
  );
}
