import { useState } from "react";
import { post } from "../api";
import { useSession } from "../state";
import { Field, Modal, useAction } from "./ui";

/** The button for it. Someone who signs in through their organisation has no password here. */
export function PasswordButton({ className }: { className?: string }) {
  const { user } = useSession();
  const [open, setOpen] = useState(false);
  if (user.has_password === false) return null;
  return <><button className={className} onClick={() => setOpen(true)}>Password</button>{open && <ChangePassword onClose={() => setOpen(false)} />}</>;
}

/** Someone's own password. The server asks for the old one, and signs every other browser out. */
function ChangePassword({ onClose }: { onClose: () => void }) {
  const { user } = useSession();
  const [f, setF] = useState({ current: "", new: "", again: "" });
  const { run, busy } = useAction();
  const ready = f.current && f.new.length >= 10 && f.new === f.again;
  const save = () => run(() => post("/auth/password", { current: f.current, new: f.new }), "Password changed. Other browsers are signed out").then((r) => { if (r) onClose(); });
  return (
    <Modal title="Change your password" onClose={onClose} footer={<><button className="btn" onClick={onClose}>Cancel</button><button className="btn primary" type="submit" form="change-password" disabled={busy || !ready}>Change</button></>}>
      <form id="change-password" className="stack" onSubmit={(e) => { e.preventDefault(); if (ready) save(); }}>
        <input type="email" autoComplete="username" value={user.email} readOnly hidden />
        <Field label="Current password"><input className="input" type="password" autoComplete="current-password" maxLength={200} value={f.current} onChange={(e) => setF({ ...f, current: e.target.value })} /></Field>
        <Field label="New password (10 or more characters)"><input className="input" type="password" autoComplete="new-password" maxLength={200} value={f.new} onChange={(e) => setF({ ...f, new: e.target.value })} /></Field>
        <Field label="New password again"><input className="input" type="password" autoComplete="new-password" maxLength={200} value={f.again} onChange={(e) => setF({ ...f, again: e.target.value })} /></Field>
        {f.again !== "" && f.new !== f.again && <p className="small" role="status">The two are not the same yet.</p>}
      </form>
    </Modal>
  );
}
