import { useState } from "react";
import { login } from "../auth";

export function Login() {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setErr(""); setBusy(true);
    try { await login(email.trim(), password); }
    catch { setErr("Sign-in failed. Check the email and password."); }
    finally { setBusy(false); }
  }

  return (
    <form className="card login" onSubmit={submit}>
      <h1>FieldVoice</h1>
      <p className="muted">Voice-first delivery updates. Sign in with your issued worker or manager account.</p>
      <label>Email<input type="email" value={email} onChange={(e) => setEmail(e.target.value)} required autoComplete="username" /></label>
      <label>Password<input type="password" value={password} onChange={(e) => setPassword(e.target.value)} required autoComplete="current-password" /></label>
      {err && <p className="err" role="alert">{err}</p>}
      <button disabled={busy} type="submit">{busy ? "Signing in…" : "Sign in"}</button>
      <p className="muted small">No self-registration. Accounts are provisioned by the owner.</p>
    </form>
  );
}
