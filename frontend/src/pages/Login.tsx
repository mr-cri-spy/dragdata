import { useEffect, useState } from "react";
import { post, type User } from "../api";
import { Mark } from "../components/Shell";
import { ErrorBox, Field } from "../components/ui";

const LOGIN_AUTOCOMPLETE = "current-password";
const SIGNUP_AUTOCOMPLETE = "new-password";

function Constellation() {
  // A quiet, static drawing of the product's idea: scattered files resolving into a connected graph.
  const nodes = [
    [70, 90], [150, 60], [240, 120], [120, 190], [300, 210], [210, 270], [380, 140], [420, 280], [340, 340], [150, 330], [460, 70], [520, 200],
  ];
  const edges = [[0, 1], [1, 2], [0, 3], [2, 4], [3, 5], [4, 5], [2, 6], [6, 7], [4, 7], [7, 8], [5, 9], [6, 10], [10, 11], [7, 11]];
  return (
    <svg className="constellation" viewBox="0 0 600 420" preserveAspectRatio="xMidYMid slice" aria-hidden>
      {edges.map(([a, b], i) => (
        <line key={i} x1={nodes[a][0]} y1={nodes[a][1]} x2={nodes[b][0]} y2={nodes[b][1]} stroke="#3a4d6a" strokeWidth="1" />
      ))}
      {nodes.map(([x, y], i) => (
        <circle key={i} cx={x} cy={y} r={i % 4 === 0 ? 6 : 4} fill={i % 3 === 0 ? "#3fc1b4" : i % 3 === 1 ? "#6b98f2" : "#8796ab"} />
      ))}
    </svg>
  );
}

/** Why signing in with a company account did not work. */
const PROBLEMS: Record<string, string> = {
  expired: "That sign-in took too long or began in another browser. Try again.",
  cancelled: "The sign-in was cancelled.",
  failed: "The company directory's answer could not be used. Try again, and tell your administrator if it happens again.",
  unreachable: "The company directory cannot be reached now. Try again later.",
  domain: "This account does not belong to your company. Choose your work account.",
  no_access: "Your account works, but none of your groups has a workspace here. Ask the owner of the workspace.",
  account_exists: "There is already an account with this email that is not connected to your company account. Ask your administrator.",
  disabled: "This account is switched off. Ask your administrator.",
  too_many_groups: "You are in too many groups for the company directory to send them all. Ask your administrator.",
};

export function Login({ signupEnabled, directory, onAuthed }: { signupEnabled: boolean; directory: string | null; onAuthed: (u: User) => void }) {
  const [mode, setMode] = useState<"login" | "signup">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [name, setName] = useState("");
  const [error, setError] = useState<string | null>(null);
  const problem = PROBLEMS[new URLSearchParams(location.search).get("problem") ?? ""];
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    document.title = "Sign in · DataGram";
  }, []);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const r = mode === "login"
        ? await post<{ user: User }>("/auth/login", { email, password })
        : await post<{ user: User }>("/auth/signup", { email, password, name });
      onAuthed(r.user);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const back = location.pathname === "/app/login" ? "/app/" : location.pathname + location.search;
  return (
    <div className="login">
      <section className="login-art">
        <Constellation />
        <div className="row" style={{ position: "relative", gap: 10 }}>
          <Mark size={30} />
          <span style={{ fontSize: 18, fontWeight: 600, color: "#f2f5fa" }}>DataGram</span>
        </div>
        <div className="copy">
          <h1>Every value in your graph can show you the file it came from.</h1>
          <p>Upload spreadsheets, exports and documents. DataGram profiles them, proposes an ontology, resolves entities and keeps the evidence for every property.</p>
        </div>
      </section>
      <section className="login-form">
        <form onSubmit={submit} className="stack" aria-labelledby="login-title">
          <h2 id="login-title">{mode === "login" ? "Sign in" : "Create an account"}</h2>
          {directory && mode === "login" && <>
            {problem && <ErrorBox error={problem} />}
            <a className="btn primary" style={{ justifyContent: "center", height: 36 }} href={`/api/dg/auth/directory/start?to=${encodeURIComponent(back)}`}>Sign in with {directory}</a>
            <p className="small muted">Or with an email and a password:</p>
          </>}
          {mode === "signup" && (
            <Field label="Name">
              <input className="input" value={name} onChange={(e) => setName(e.target.value)} autoComplete="name" required />
            </Field>
          )}
          <Field label="Email">
            <input className="input" type="email" value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="email" required />
          </Field>
          <Field label="Password">
            <input
              className="input" type="password" value={password} onChange={(e) => setPassword(e.target.value)}
              autoComplete={mode === "login" ? LOGIN_AUTOCOMPLETE : SIGNUP_AUTOCOMPLETE} required minLength={mode === "signup" ? 10 : 1}
            />
          </Field>
          {error && <ErrorBox error={error} />}
          <button className={directory ? "btn" : "btn primary"} type="submit" disabled={busy} style={{ justifyContent: "center", height: 36 }}>
            {busy ? "Working" : mode === "login" ? "Sign in" : "Create account"}
          </button>
          {signupEnabled ? (
            <p className="small muted">
              {mode === "login" ? "New here? " : "Already have an account? "}
              <button type="button" className="btn ghost sm" onClick={() => setMode(mode === "login" ? "signup" : "login")}>
                {mode === "login" ? "Create an account" : "Sign in instead"}
              </button>
            </p>
          ) : (
            <p className="small faint">Accounts are created by an administrator.</p>
          )}
        </form>
      </section>
    </div>
  );
}
