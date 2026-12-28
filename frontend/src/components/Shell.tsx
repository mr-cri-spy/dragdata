import { useEffect, useState, type ReactNode } from "react";
import { NavLink, useLocation, useNavigate, useParams } from "react-router-dom";
import {
  Activity, Boxes, ChartColumn, CircleCheckBig, Database, GitBranch, Inbox, IndianRupee, LayoutDashboard, LayoutGrid, Menu, Moon, Network,
  PlugZap, Search, Settings2, ShieldCheck, Telescope, Sun, UploadCloud, Wallet,
} from "lucide-react";
import { get } from "../api";
import { useEvents, useOnEvents, useSession, LAST_WS_KEY } from "../state";
import { DraftBanner } from "./drafts";
import { Bell } from "./notices";
import { Mark } from "./Mark";
import { ChangePassword } from "./password";
import { Pip } from "./Pip";
import { Reasons } from "./reasons";

export function useTheme(): [string, () => void] {
  const [theme, setTheme] = useState<string>(() => document.documentElement.dataset.theme || "light");
  const toggle = () => {
    const next = theme === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    localStorage.setItem("datagram.theme", next);
    setTheme(next);
  };
  return [theme, toggle];
}

function StreamIndicator() {
  const { mode } = useEvents();
  const label = { connecting: "Connecting", live: "Live updates", polling: "Polling for updates", offline: "Offline" }[mode];
  const tone = mode === "live" ? "ok" : mode === "offline" ? "bad" : "warn";
  return (
    <span className={`badge ${tone}`} title="Job status channel" aria-live="polite">
      <span className={`dot ${mode === "live" ? "live" : ""}`} aria-hidden />
      <span className="hide-sm">{label}</span>
    </span>
  );
}

export function Shell({ children }: { children: ReactNode }) {
  const { ws = "" } = useParams();
  const { user, workspaces, logout } = useSession();
  const [open, setOpen] = useState(false);
  const [changing, setChanging] = useState(false);
  const [theme, toggleTheme] = useTheme();
  const [q, setQ] = useState("");
  const [counts, setCounts] = useState<{ pending_reviews: number; active_jobs: number; failed_jobs: number } | null>(null);
  const nav = useNavigate();
  const loc = useLocation();

  const loadCounts = () => {
    if (ws) get<{ pending_reviews: number; active_jobs: number; failed_jobs: number }>(`/workspaces/${ws}/overview`).then(setCounts).catch(() => {});
  };
  useEffect(loadCounts, [ws]); // eslint-disable-line react-hooks/exhaustive-deps
  const [pipTick, setPipTick] = useState(0);
  useOnEvents(() => {
    loadCounts();
    setPipTick((t) => t + 1);
  }, 1500);
  useEffect(() => setOpen(false), [loc.pathname]);
  useEffect(() => {
    if (ws) localStorage.setItem(LAST_WS_KEY, ws);
  }, [ws]);

  const current = workspaces.find((w) => w.id === ws);
  const link = (to: string, icon: ReactNode, label: string, count?: ReactNode) => (
    <NavLink to={`/w/${ws}/${to}`} className={({ isActive }) => `nav-link ${isActive ? "active" : ""}`}>
      {icon}
      <span>{label}</span>
      {count}
    </NavLink>
  );

  return (
    <div className={`shell ${open ? "nav-open" : ""}`}>
      {changing && <ChangePassword onClose={() => setChanging(false)} />}
      {open && <div className="scrim" onClick={() => setOpen(false)} aria-hidden />}
      <nav className="rail" aria-label="Main">
        <div className="brand">
          <Mark />
          <span className="brand-name">DataGram</span>
        </div>
        <div className="ws-switch">
          <label className="sr-only" htmlFor="ws-select">Workspace</label>
          <select
            id="ws-select"
            value={ws}
            onChange={(e) => {
              if (e.target.value === "__manage") nav("/workspaces");
              else nav(`/w/${e.target.value}/overview`);
            }}
          >
            {!current && <option value={ws}>Loading workspace</option>}
            {workspaces.map((w) => (
              <option key={w.id} value={w.id}>{w.name}</option>
            ))}
            <option value="__manage">Manage workspaces</option>
          </select>
        </div>
        <div className="nav-group">
          {link("overview", <LayoutDashboard />, "Overview")}
          {link("dashboards", <LayoutGrid />, "Dashboards")}
          {link("uploads", <UploadCloud />, "Uploads", counts && counts.active_jobs > 0 ? <span className="nav-count">{counts.active_jobs} running</span> : null)}
          {link("datasets", <Database />, "Datasets")}
          {link("quality", <CircleCheckBig />, "Data quality")}
        </div>
        <div className="nav-group">
          <div className="nav-heading">Solutions</div>
          {link("cashflow", <Wallet />, "CashFlow Intelligence")}
          {link("tds", <IndianRupee />, "TDS Recovery")}
        </div>
        <div className="nav-group">
          <div className="nav-heading">Knowledge</div>
          {link("ontology", <Boxes />, "Ontology")}
          {link("explore", <Telescope />, "Explore")}
          {link("graph", <Network />, "Graph")}
          {link("measures", <ChartColumn />, "Metrics and rules")}
          {link("search", <Search />, "Search and ask")}
          {link("reviews", <Inbox />, "Review queue", counts && counts.pending_reviews > 0 ? <span className="nav-count alert">{counts.pending_reviews}</span> : null)}
          {link("lineage", <GitBranch />, "Lineage")}
        </div>
        <div className="nav-group">
          <div className="nav-heading">System</div>
          {link("integrations", <PlugZap />, "Integrations")}
          {link("activity", <Activity />, "Jobs and activity")}
          {link("admin", <Settings2 />, "Administration")}
        </div>
        <div className="rail-foot stack tight">
          <span className="row" title={user.email}>
            {user.is_admin && <ShieldCheck size={13} aria-label="Administrator" />}
            <span className="truncate">{user.name || user.email}</span>
          </span>
          <span className="row" style={{ gap: 14 }}>
            <button onClick={() => nav("/workspaces")}>All workspaces</button>
            {user.has_password !== false && <button onClick={() => setChanging(true)}>Password</button>}
            <button onClick={logout}>Sign out</button>
          </span>
        </div>
      </nav>
      <div className="main">
        <header className="topbar">
          <button className="btn icon ghost menu-btn" onClick={() => setOpen(true)} aria-label="Open navigation">
            <Menu size={18} />
          </button>
          <form
            role="search"
            onSubmit={(e) => {
              e.preventDefault();
              if (q.trim()) nav(`/w/${ws}/search?q=${encodeURIComponent(q.trim())}`);
            }}
          >
            <div className="search-box">
              <Search aria-hidden />
              <input className="input" placeholder="Search objects, files, records" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search this workspace" />
            </div>
          </form>
          <span className="grow" />
          <StreamIndicator />
          {ws && <Reasons key={`why-${ws}`} ws={ws} />}
          {ws && <Bell key={ws} ws={ws} />}
          <button className="btn icon ghost" onClick={toggleTheme} aria-label={theme === "dark" ? "Switch to light theme" : "Switch to dark theme"}>
            {theme === "dark" ? <Sun size={17} /> : <Moon size={17} />}
          </button>
        </header>
        {ws && <DraftBanner key={ws} ws={ws} />}
        <main className="content" id="main">{children}</main>
      </div>
      <Pip ws={ws} refresh={pipTick} />
    </div>
  );
}

export function PageHead({ title, sub, actions }: { title: string; sub?: ReactNode; actions?: ReactNode }) {
  useEffect(() => {
    document.title = `${title} · DataGram`;
  }, [title]);
  return (
    <div className="page-head">
      <div>
        <h1>{title}</h1>
        {sub && <p>{sub}</p>}
      </div>
      {actions && <div className="row wrap">{actions}</div>}
    </div>
  );
}
