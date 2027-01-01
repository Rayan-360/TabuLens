"use client";

// The first page when sign-in is on: sign in, create an account, or look around as a guest.

import { useEffect, useState } from "react";
import { auth } from "@/lib/auth";
import { ConfirmDialog, Icon, Mark, ThemeSwitch } from "./components";

export interface Account { id: string; email: string | null; name: string | null }          // no email: a guest
type Mode = "in" | "up" | "forgot";

const FAILED = "That didn’t work. Please try again.";
const ERRORS: Record<string, string> = {                                // Supabase's error codes, in plain words
  invalid_credentials: "That email and password don’t match an account.",
  email_not_confirmed: "Confirm your email first. We sent you a link when you signed up.",
  user_already_exists: "There is already an account with this email. Sign in instead.",
  weak_password: "Choose a longer or less common password.",
  same_password: "Choose a password you haven’t used before.",
  email_address_invalid: "Check the email address.",
  email_address_not_authorized: "We can’t send email to this address yet. Continue with Google instead.",
  over_email_send_rate_limit: "Too many emails were sent. Wait a while, or continue with Google.",
  over_request_rate_limit: "Too many tries. Wait a few minutes.",
};
const explain = (e: unknown) => ERRORS[(e as { code?: string })?.code ?? ""] ?? FAILED;

const TEXT: Record<Mode, { title: string; action: string }> = {
  in: { title: "Sign in", action: "Sign in" },
  up: { title: "Create your account", action: "Create account" },
  forgot: { title: "Reset your password", action: "Send reset link" },
};

function GoogleLogo() {
  return (
    <svg viewBox="0 0 48 48" width="18" height="18" aria-hidden="true">
      <path fill="#EA4335" d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z" />
      <path fill="#4285F4" d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z" />
      <path fill="#FBBC05" d="M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92 16.46 0 20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z" />
      <path fill="#34A853" d="M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z" />
    </svg>
  );
}

/** What TabuLens is, beside the card with the form. */
function Entrance({ title, children }: { title: string; children: React.ReactNode }) {
  useEffect(() => { document.title = `${title} · TabuLens`; }, [title]);
  return (
    <>
      <header className="topbar"><span className="brand"><Mark />TabuLens</span><ThemeSwitch /></header>
      <main id="main" className="home ruled"><div className="page"><div className="intake entrance">
        <div className="hero">
          <h1>See which numbers add up.</h1>
          <p className="lede">Add a financial document. TabuLens reads its tables, checks the totals it can, and shows what still needs your attention.</p>
        </div>
        <section className="sign-card" aria-labelledby="sign-h"><h2 id="sign-h">{title}</h2>{children}</section>
      </div></div></main>
    </>
  );
}

const Problem = ({ text }: { text: string | null }) => text && <p className="alert fail" role="alert"><Icon name="alert" /> {text}</p>;

export function SignIn() {
  const [mode, setMode] = useState<Mode>("in");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [sent, setSent] = useState<string | null>(null);

  useEffect(() => {
    auth!.initialize().then(({ error }) => {
      if (!error) return;
      setError(FAILED);                                                 // coming back from Google or an email went wrong
      window.history.replaceState(null, "", "/");                       // so a refresh does not say it again
    });
    const back = (e: PageTransitionEvent) => { if (e.persisted) setBusy(false); };  // Back from Google's page
    window.addEventListener("pageshow", back);
    return () => window.removeEventListener("pageshow", back);
  }, []);

  /** Runs one request. Signing in needs nothing more: the app opens by itself. */
  async function go<T extends { error: unknown }>(action: () => Promise<T>, then?: (result: T) => void) {
    setBusy(true); setError(null); setSent(null);
    try {
      const result = await action();
      if (result.error) throw result.error;
      then?.(result);
    } catch (e) { setError(explain(e)); }
    setBusy(false);
  }

  const here = () => window.location.origin;
  function submit(e: React.FormEvent) {
    e.preventDefault();
    if (mode === "in") return go(() => auth!.signInWithPassword({ email, password }));
    if (mode === "forgot") {
      return go(() => auth!.resetPasswordForEmail(email, { redirectTo: here() }),
        () => setSent(`If ${email} has an account, a reset link is on its way.`));
    }
    return go(() => auth!.signUp({ email, password, options: { emailRedirectTo: here() } }),
      ({ data }) => { if (!data.session) setSent(`Check ${email} for a link to finish creating your account.`); });
  }
  const show = (next: Mode) => { setMode(next); setError(null); setSent(null); setPassword(""); };
  const turn = (text: string, next: Mode, action: string) => (
    <p className="turn">{text} <button type="button" className="text-btn" onClick={() => show(next)}>{action}</button></p>
  );

  return (
    <Entrance title={TEXT[mode].title}>
      {mode !== "forgot" && (
        <>
          <button type="button" className="btn quiet" disabled={busy}
            onClick={() => go(() => auth!.signInWithOAuth({ provider: "google", options: { redirectTo: here() } }))}><GoogleLogo />Continue with Google</button>
          <p className="or"><span>or</span></p>
        </>
      )}
      <form onSubmit={submit}>
        <label><span>Email</span>
          <input type="email" name="email" autoComplete="email" required value={email} onChange={(e) => setEmail(e.target.value)} /></label>
        {mode !== "forgot" && (
          <label><span>Password{mode === "up" && " (at least 8 characters)"}</span>
            <input type="password" name="password" required minLength={mode === "up" ? 8 : undefined}
              autoComplete={mode === "up" ? "new-password" : "current-password"} value={password} onChange={(e) => setPassword(e.target.value)} /></label>
        )}
        {mode === "in" && <button type="button" className="text-btn quiet" onClick={() => show("forgot")}>Forgot password?</button>}
        <button type="submit" className="btn" disabled={busy}>{TEXT[mode].action}</button>
      </form>
      <Problem text={error} />
      {sent && <p role="status">{sent}</p>}
      {mode === "in" ? turn("New to TabuLens?", "up", "Create an account")
        : turn(mode === "up" ? "Already have an account?" : "Remembered it?", "in", "Sign in")}
      {mode !== "forgot" && <button type="button" className="btn quiet" disabled={busy} onClick={() => go(() => auth!.signInAnonymously())}>Try as guest</button>}
    </Entrance>
  );
}

/** Opened by the link in a reset email. */
export function NewPassword({ onDone }: { onDone: () => void }) {
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  async function save(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setError(null);
    const { error } = await auth!.updateUser({ password }).catch((e) => ({ error: e }));
    if (!error) return onDone();
    setError(explain(error)); setBusy(false);
  }
  return (
    <Entrance title="Choose a new password">
      <form onSubmit={save}>
        <label><span>New password (at least 8 characters)</span>
          <input type="password" name="password" autoComplete="new-password" required minLength={8} value={password} onChange={(e) => setPassword(e.target.value)} /></label>
        <button type="submit" className="btn" disabled={busy}>Save password</button>
      </form>
      <Problem text={error} />
    </Entrance>
  );
}

/** One button in the top bar. It opens who is signed in, the appearance, and the way out. */
export function AccountMenu({ account }: { account: Account }) {
  const [asking, setAsking] = useState(false);
  const leave = () => auth!.signOut({ scope: "local" });               // this browser only
  const name = account.name ?? account.email ?? "Guest";
  const face = <span className="face" aria-hidden="true">{account.email ? name[0].toUpperCase() : <Icon name="person" />}</span>;
  return (
    <div className="account">
      {/* The browser's own popover: Escape or a click elsewhere closes it. Our React types do not know it yet. */}
      <button type="button" className="face-btn" aria-label={`Account: ${name}`} {...{ popoverTarget: "account-menu" }}>{face}</button>
      <div id="account-menu" className="account-menu" role="group" aria-label="Account" {...{ popover: "auto" }}>
        <div className="who">{face}
          <p><b>{name}</b>{account.email && account.email !== name && <span>{account.email}</span>}</p></div>
        <div className="appearance"><span>Appearance</span><ThemeSwitch /></div>
        <button type="button" className="btn quiet" onClick={() => (account.email ? leave() : setAsking(true))}>Sign out</button>
      </div>
      {asking && (
        <ConfirmDialog title="Sign out as guest?" action="Sign out" danger onConfirm={leave} onCancel={() => setAsking(false)}>
          <p>You won’t be able to open the documents you added as a guest again. Download anything you need first.</p>
        </ConfirmDialog>
      )}
    </div>
  );
}
