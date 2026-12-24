import { useCallback, useEffect, useState, type ReactNode } from "react";
import { BrowserRouter, Navigate, Route, Routes, useParams } from "react-router-dom";
import { get, onUnauthorized, request, type User } from "./api";
import { LimitedArea } from "./components/limited";
import { Shell } from "./components/Shell";
import { Loading, ToastProvider } from "./components/ui";
import { EventsProvider, LAST_WS_KEY, SessionProvider, UploadProvider, useSession } from "./state";
import { Login } from "./pages/Login";
import { Workspaces } from "./pages/Workspaces";
import { Overview } from "./pages/Overview";
import { Uploads } from "./pages/Uploads";
import { Datasets, DatasetDetail } from "./pages/Datasets";
import { Quality } from "./pages/Quality";
import { Ontology } from "./pages/Ontology";
import { GraphPage } from "./pages/Graph";
import { EntityPage } from "./pages/Entity";
import { Lineage } from "./pages/Lineage";
import { SearchPage } from "./pages/Search";
import { Explore } from "./pages/Explore";
import { Sql } from "./pages/Sql";
import { Reviews } from "./pages/Reviews";
import { Measures } from "./pages/Measures";
import { Dashboards } from "./pages/Dashboards";
import { Integrations } from "./pages/Integrations";
import { Admin } from "./pages/Admin";
import { Activity } from "./pages/Activity";
import { CashFlow } from "./pages/CashFlow";
import { Tds } from "./pages/Tds";
import { Connect } from "./pages/Connect";

function WorkspaceArea({ children }: { children: ReactNode }) {
  const { ws = "" } = useParams();
  const { workspaces, ready } = useSession();
  if (!ready) return <Loading />;
  if (workspaces.find((w) => w.id === ws)?.limited) return <LimitedArea ws={ws} key={ws} />;
  return (
    <EventsProvider ws={ws} key={ws}>
      <Shell>{children}</Shell>
    </EventsProvider>
  );
}

function Home() {
  const { workspaces } = useSession();
  const [ready, setReady] = useState(false);
  useEffect(() => {
    const t = setTimeout(() => setReady(true), 400);
    return () => clearTimeout(t);
  }, []);
  const last = localStorage.getItem(LAST_WS_KEY);
  if (last && workspaces.some((w) => w.id === last)) return <Navigate to={`/w/${last}/overview`} replace />;
  if (workspaces.length) return <Navigate to={`/w/${workspaces[0].id}/overview`} replace />;
  if (!ready) return <Loading />;
  return <Navigate to="/workspaces" replace />;
}

const W = (el: ReactNode) => <WorkspaceArea>{el}</WorkspaceArea>;

export function App() {
  const [user, setUser] = useState<User | null | undefined>(undefined);
  const [signupEnabled, setSignupEnabled] = useState(false);
  const [directory, setDirectory] = useState<string | null>(null);

  const check = useCallback(() => {
    request<{ user: User; signup_enabled: boolean }>("GET", "/auth/me", undefined, { quiet401: true })
      .then((r) => {
        setUser(r.user);
        setSignupEnabled(r.signup_enabled);
      })
      .catch(() => setUser(null));
  }, []);
  useEffect(check, [check]);
  // Also for someone who is signed in, since signing out leads to the form without loading the page again.
  useEffect(() => {
    get<{ signup_enabled: boolean; directory: string | null }>("/auth/config").then((c) => { setSignupEnabled(c.signup_enabled); setDirectory(c.directory); }).catch(() => {});
  }, []);
  useEffect(() => onUnauthorized(() => setUser(null)), []);

  if (user === undefined) return <Loading rows={3} label="Checking your session" />;
  return (
    <ToastProvider>
      <BrowserRouter basename="/app">
        {user === null ? (
          <Routes>
            <Route path="*" element={<Login signupEnabled={signupEnabled} directory={directory} onAuthed={setUser} />} />
          </Routes>
        ) : (
          <SessionProvider user={user} onLogout={() => setUser(null)}>
            <UploadProvider>
              <Routes>
                <Route path="/" element={<Home />} />
                <Route path="/login" element={<Navigate to="/" replace />} />
                <Route path="/workspaces" element={<Workspaces />} />
                <Route path="/connect" element={<Connect />} />
                <Route path="/w/:ws" element={<Navigate to="overview" replace />} />
                <Route path="/w/:ws/overview" element={W(<Overview />)} />
                <Route path="/w/:ws/dashboards" element={W(<Dashboards />)} />
                <Route path="/w/:ws/dashboards/:did" element={W(<Dashboards />)} />
                <Route path="/w/:ws/cashflow" element={W(<CashFlow />)} />
                <Route path="/w/:ws/tds" element={W(<Tds />)} />
                <Route path="/w/:ws/uploads" element={W(<Uploads />)} />
                <Route path="/w/:ws/datasets" element={W(<Datasets />)} />
                <Route path="/w/:ws/datasets/:did" element={W(<DatasetDetail />)} />
                <Route path="/w/:ws/quality" element={W(<Quality />)} />
                <Route path="/w/:ws/ontology" element={W(<Ontology />)} />
                <Route path="/w/:ws/graph" element={W(<GraphPage />)} />
                <Route path="/w/:ws/objects/:oid" element={W(<EntityPage />)} />
                <Route path="/w/:ws/lineage" element={W(<Lineage />)} />
                <Route path="/w/:ws/lineage/:oid" element={W(<Lineage />)} />
                <Route path="/w/:ws/explore" element={W(<Explore />)} />
                <Route path="/w/:ws/sql" element={W(<Sql />)} />
                <Route path="/w/:ws/search" element={W(<SearchPage />)} />
                <Route path="/w/:ws/measures" element={W(<Measures />)} />
                <Route path="/w/:ws/reviews" element={W(<Reviews />)} />
                <Route path="/w/:ws/integrations" element={W(<Integrations />)} />
                <Route path="/w/:ws/activity" element={W(<Activity />)} />
                <Route path="/w/:ws/admin" element={W(<Admin />)} />
                <Route path="*" element={<NotFound />} />
              </Routes>
            </UploadProvider>
          </SessionProvider>
        )}
      </BrowserRouter>
    </ToastProvider>
  );
}

function NotFound() {
  return (
    <div className="empty" style={{ paddingTop: 80 }}>
      <h3>This page does not exist</h3>
      <p><a href="/app/">Go to your workspaces</a></p>
    </div>
  );
}
