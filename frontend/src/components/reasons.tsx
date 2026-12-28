/** The key at the top: labels that open only to someone who says why they need what is behind them. */
import { useEffect, useState } from "react";
import { KeyRound } from "lucide-react";
import { get, post } from "../api";
import { parse } from "../format";
import { useOnEvents, useSession } from "../state";
import { Field, Modal, useAction } from "./ui";

interface Asks { id: string; name: string; hours: number; open_until: string | null }
const clock = (t: string) => parse(t).toLocaleString(undefined, { weekday: "short", hour: "2-digit", minute: "2-digit" });

export function Reasons({ ws }: { ws: string }) {
  const [items, setItems] = useState<Asks[]>([]);
  const [open, setOpen] = useState(false);
  const { refreshWorkspaces } = useSession();
  const seen = () => { refreshWorkspaces().catch(() => {}); };  // a label on whole kinds of records changes which pages there are
  const load = () => { get<{ items: Asks[] }>(`/workspaces/${ws}/labels/mine`).then((d) => setItems(d.items)).catch(() => {}); };  // the pages say what is closed
  useEffect(load, [ws]); // eslint-disable-line react-hooks/exhaustive-deps
  useOnEvents(load, 1500);
  useEffect(() => {  // a label was changed on this page
    const changed = () => { load(); seen(); };
    window.addEventListener("datagram:labels", changed);
    return () => window.removeEventListener("datagram:labels", changed);
  }, [ws]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {  // what is open closes on its own
    const next = Math.min(...items.flatMap((i) => i.open_until ? [parse(i.open_until).getTime()] : []));
    if (!Number.isFinite(next)) return;
    const left = next - Date.now();
    const t = window.setTimeout(() => {
      get<{ items: Asks[] }>(`/workspaces/${ws}/labels/mine`).then((d) => { setItems(d.items); seen(); }).catch(() => {
        // The server did not answer, but it lets nobody in after that time: show it closed.
        setItems((all) => all.map((i) => i.open_until && parse(i.open_until).getTime() <= Date.now() ? { ...i, open_until: null } : i));
      });
    }, left > 0 ? left + 500 : 30_000);  // still open for the server: this clock runs ahead of its
    return () => window.clearTimeout(t);
  }, [items]); // eslint-disable-line react-hooks/exhaustive-deps
  if (!items.length) return null;
  const closed = items.filter((i) => !i.open_until).length;
  return (
    <>
      <button className="btn icon ghost bell" onClick={() => { load(); setOpen(true); }} aria-label={closed ? `Protected data, ${closed} closed` : "Protected data, open"}>
        <KeyRound size={17} />{closed > 0 && <span className="bell-count" aria-hidden>{closed}</span>}
      </button>
      {open && (
        <Modal title="Protected data" onClose={() => setOpen(false)}>
          <div className="stack">
            <p className="small muted">You may see what these labels cover once you say why you need it. The people who look after a label read your reason.</p>
            {items.map((i) => <One key={i.id} ws={ws} item={i} />)}
          </div>
        </Modal>
      )}
    </>
  );
}

function One({ ws, item }: { ws: string; item: Asks }) {
  const [reason, setReason] = useState("");
  const { run, busy } = useAction();
  const send = (what: string, body: object) => run(() => post(`/workspaces/${ws}/labels/${item.id}/${what}`, body))
    .then((r) => { if (r) window.location.reload(); });  // every page reads its data again
  if (item.open_until) {
    return (
      <div className="row">
        <span className="grow"><strong>{item.name}</strong> <span className="small muted">open until {clock(item.open_until)}</span></span>
        <button className="btn sm" disabled={busy} onClick={() => send("close", {})}>Close now</button>
      </div>
    );
  }
  return (
    <form className="stack tight" onSubmit={(e) => { e.preventDefault(); void send("open", { reason }); }}>
      <Field label={`Why do you need ${item.name}?`}><input className="input" value={reason} maxLength={500} placeholder="Checking the March salaries for the audit" onChange={(e) => setReason(e.target.value)} /></Field>
      <div><button className="btn primary sm" disabled={busy || reason.trim().length < 5}>Open for {item.hours === 1 ? "1 hour" : `${item.hours} hours`}</button></div>
    </form>
  );
}
