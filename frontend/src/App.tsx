import { useEffect, useState } from "react";
import { currentEmail, currentRole, initAuth, logout, onUser } from "./auth";
import { Login } from "./screens/Login";
import { Manager } from "./screens/Manager";
import { Worker } from "./screens/Worker";

export function App() {
  const [ready, setReady] = useState(false);
  const [signedIn, setSignedIn] = useState(false);
  const [role, setRole] = useState<string | null>(null);
  const [mock, setMock] = useState(true);
  const [view, setView] = useState<"worker" | "manager">("worker");

  useEffect(() => {
    (async () => {
      const cfg = await fetch("/api/public-config").then((r) => r.json()).catch(() => ({ mock: true }));
      setMock(!!cfg.mock);
      await initAuth();
      onUser(async (u) => {
        setSignedIn(!!u);
        setRole(u ? await currentRole() : null);
        setReady(true);
      });
    })();
  }, []);

  const workflowId = new URLSearchParams(location.search).get("w") ||
    (location.pathname.startsWith("/w/") ? location.pathname.slice(3) : undefined);

  if (!ready) return <div className="center">Loading…</div>;
  if (!signedIn) return <div className="center"><Login /></div>;

  return (
    <div className="app">
      <header>
        <strong>FieldVoice</strong>
        <nav>
          <button className={view === "worker" ? "on" : ""} onClick={() => setView("worker")}>Worker</button>
          {role === "manager" && <button className={view === "manager" ? "on" : ""} onClick={() => setView("manager")}>Manager</button>}
        </nav>
        <span className="who">{currentEmail()} · {role}</span>
        <button className="ghost" onClick={() => logout()}>Sign out</button>
      </header>
      <main>
        {view === "manager" && role === "manager"
          ? <Manager />
          : <Worker mock={mock} initialWorkflowId={workflowId} />}
      </main>
      <footer className="muted small">
        Voice-first, with explicit human authorization before any financial or operational write. Synthetic demo data only.
      </footer>
    </div>
  );
}
