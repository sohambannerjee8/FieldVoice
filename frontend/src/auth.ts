import { initializeApp } from "firebase/app";
import {
  getAuth, onAuthStateChanged, signInWithEmailAndPassword, signOut, type Auth, type User,
} from "firebase/auth";

let auth: Auth | null = null;
let roleCache: string | null = null;

export async function initAuth(): Promise<void> {
  if (auth) return;
  const cfg = await fetch("/api/public-config").then((r) => r.json());
  const app = initializeApp({ apiKey: cfg.firebase_web_api_key, authDomain: `${cfg.firebase_project}.firebaseapp.com`, projectId: cfg.firebase_project });
  auth = getAuth(app);
}

export function onUser(cb: (u: User | null) => void): () => void {
  if (!auth) throw new Error("auth not initialised");
  return onAuthStateChanged(auth, cb);
}

export async function login(email: string, password: string): Promise<void> {
  if (!auth) await initAuth();
  await signInWithEmailAndPassword(auth!, email, password);
  roleCache = null;
}

export async function logout(): Promise<void> {
  roleCache = null;
  if (auth) await signOut(auth);
}

export async function getIdToken(): Promise<string> {
  const u = auth?.currentUser;
  if (!u) throw new Error("not signed in");
  return u.getIdToken();
}

export async function currentRole(): Promise<string | null> {
  if (roleCache) return roleCache;
  const u = auth?.currentUser;
  if (!u) return null;
  const res = await u.getIdTokenResult();
  roleCache = (res.claims.role as string) || "worker";
  return roleCache;
}

export function currentEmail(): string | null {
  return auth?.currentUser?.email ?? null;
}
