/** The bell: what the app tells this person, such as a request to approve or what an action says. */
import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { Bell as Icon } from "lucide-react";
import { get, post, put } from "../api";
import { when } from "../format";
import { useOnEvents } from "../state";
import { useAction } from "./ui";

interface Notice { id: string; title: string; text: string; object_id: string | null; created_at: string; read: boolean; waits: boolean; count: number; status: string; place?: string }

interface Email { offered: boolean; on: boolean; address: string; problem: string }

/** Whether this person also gets an email when notes wait. Shown only where DataGram can send one. */
function ByEmail({ ws }: { ws: string }) {
  const [email, setEmail] = useState<Email | null>(null);
  const { run, busy } = useAction();
  useEffect(() => { get<Email>(`/workspaces/${ws}/notices/email`).then(setEmail).catch(() => {}); }, [ws]);
  if (!email?.offered) return null;
  return (
    <div className="panel-body stack tight" style={{ borderTop: "1px solid var(--line)" }}>
      <label className="check"><input type="checkbox" checked={email.on} disabled={busy} onChange={(e) => { const on = e.target.checked; void run(async () => setEmail(await put<Email>(`/workspaces/${ws}/notices/email`, { on }))); }} /> Email me when something waits here</label>
      <span className="xs muted">To {email.address}, at most every 15 minutes. It says how many wait, not what they say.</span>
      {email.on && email.problem && <span className="xs" role="status">The last email was not sent. {email.problem}.</span>}
    </div>
  );
}

export function Bell({ ws }: { ws: string }) {
  const [data, setData] = useState<{ items: Notice[]; unread: number }>({ items: [], unread: 0 });
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const load = () => { get<typeof data>(`/workspaces/${ws}/notices`).then(setData).catch(() => {}); };  // the bell is never worth an error
  useEffect(load, [ws]); // eslint-disable-line react-hooks/exhaustive-deps
  useOnEvents(load, 1500);
  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => { if (!box.current?.contains(e.target as Node)) setOpen(false); };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", away); document.addEventListener("keydown", esc);
    return () => { document.removeEventListener("mousedown", away); document.removeEventListener("keydown", esc); };
  }, [open]);
  const read = (ids: string[] | null) => { post(`/workspaces/${ws}/notices/read`, { ids }).then(load).catch(() => {}); };
  return (
    <div className="bell" ref={box}>
      <button className="btn icon ghost" aria-expanded={open} aria-label={data.unread ? `Notifications, ${data.unread} unread` : "Notifications"} onClick={() => { if (!open) load(); setOpen(!open); }}>
        <Icon size={17} />{data.unread > 0 && <span className="bell-count" aria-hidden>{data.unread}</span>}
      </button>
      {open && (
        <div className="panel bell-list" role="region" aria-label="Notifications">
          <div className="panel-head"><h2>Notifications</h2>{data.unread > 0 && <button className="btn sm" onClick={() => read(null)}>Mark all as read</button>}</div>
          {data.items.length === 0 ? <p className="small muted panel-body">Nothing yet. Requests to approve, decisions on yours, notes from actions and files or pulls that need a look show up here.</p> : data.items.map((n) => (
            <Link key={n.id} className={`bell-item ${n.read ? "" : "unread"}`} to={n.place ? `/w/${ws}/${n.place}` : n.waits || !n.object_id ? `/w/${ws}/reviews` : `/w/${ws}/objects/${n.object_id}`} onClick={() => { if (!n.read) read([n.id]); setOpen(false); }}>
              <span style={{ fontWeight: n.read ? 400 : 600 }}>{n.title}{n.waits ? n.count > 1 && ` (${n.count} wait)` : n.count > 1 && ` (${n.count} times)`}</span>
              <span className="small">{n.text}</span>
              <span className="xs muted">{when(n.created_at)}{n.status === "undone" && ", undone since"}{!n.read && <span className="sr-only">, unread</span>}</span>
            </Link>
          ))}
          <ByEmail ws={ws} />
        </div>
      )}
    </div>
  );
}
