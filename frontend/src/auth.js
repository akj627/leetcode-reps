// Sign-in with Amazon Cognito, written out by hand so every step is visible.
//
// Locally /config.json says {"auth": null} and none of this runs.
// On AWS it's the OAuth 2.0 "authorization code + PKCE" flow:
//
//   0. No token yet? main.jsx shows the landing page; its button calls login().
//   1. login() sends the browser to Cognito, which passes it straight
//      on to Google because we name the provider (identity_provider=Google).
//      We first make a random secret (the "verifier") and send only its SHA-256
//      hash (the "challenge").
//   2. You pick your Google account. Google returns to Cognito, Cognito runs the
//      invite check (backend/app/cognito_triggers.py), then redirects back to this
//      app with ?code=... in the URL, or with ?error=... if you weren't let in.
//   3. We trade the code plus the original verifier for tokens (exchange()).
//      Cognito checks hash(verifier) == challenge, which proves this browser
//      started the login. No client secret ever lives in the browser.
//   4. Every /api call carries "Authorization: Bearer <ID token>".
//      API Gateway verifies it before the request reaches Lambda. We send the ID
//      token rather than the access token because it carries your email, which the
//      app needs for your reminder emails; API Gateway accepts either.
//   5. Tokens last 1 hour; the refresh token quietly gets new ones.

let cfg = null; // { domain, client_id, provider } or null when there's no login (local)
const TOKENS = "lcr.tokens";
const PKCE = "lcr.pkce";
const redirectUri = () => `${location.origin}/`;

const b64url = (bytes) =>
  btoa(String.fromCharCode(...new Uint8Array(bytes))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
const randomString = () => b64url(crypto.getRandomValues(new Uint8Array(32)));
const sha256 = async (s) => b64url(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(s)));

function readTokens() {
  try { return JSON.parse(localStorage.getItem(TOKENS)); } catch { return null; }
}
function saveTokens(t) {
  try { localStorage.setItem(TOKENS, JSON.stringify(t)); } catch {}
}
function clearTokens() {
  try { localStorage.removeItem(TOKENS); } catch {}
}

async function tokenRequest(params) {
  const res = await fetch(`https://${cfg.domain}/oauth2/token`, {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams({ client_id: cfg.client_id, ...params }),
  });
  if (!res.ok) throw new Error(`Sign-in failed (${res.status})`);
  const t = await res.json();
  return { ...t, expires_at: Date.now() + (t.expires_in - 60) * 1000 };
}

export async function login() {
  const verifier = randomString();
  const state = randomString(); // guards against someone else's code being slipped in
  // Cognito always returns to "/" (the one allowed callback URL), so remember where you
  // started (e.g. /admin) and go back there afterwards.
  sessionStorage.setItem(PKCE, JSON.stringify({ verifier, state, back: location.pathname }));
  const q = new URLSearchParams({
    response_type: "code",
    client_id: cfg.client_id,
    redirect_uri: redirectUri(),
    scope: "openid email",
    code_challenge_method: "S256",
    code_challenge: await sha256(verifier),
    state,
  });
  if (cfg.provider) q.set("identity_provider", cfg.provider);
  location.assign(`https://${cfg.domain}/oauth2/authorize?${q}`);
}

async function exchange(code, state) {
  const saved = JSON.parse(sessionStorage.getItem(PKCE) || "{}");
  sessionStorage.removeItem(PKCE);
  if (!saved.verifier || saved.state !== state) throw new Error("Sign-in expired. Try again.");
  saveTokens(await tokenRequest({
    grant_type: "authorization_code", code, redirect_uri: redirectUri(), code_verifier: saved.verifier,
  }));
  return saved.back && saved.back.startsWith("/") && !saved.back.startsWith("//") ? saved.back : "/";
}

async function refresh(t) {
  const fresh = await tokenRequest({ grant_type: "refresh_token", refresh_token: t.refresh_token });
  const merged = { ...t, ...fresh, refresh_token: t.refresh_token }; // Cognito doesn't send a new refresh token
  saveTokens(merged);
  return merged;
}

/** A sign-in that was turned away (e.g. not invited). The page shows the message and a retry button. */
export class SignInError extends Error {}

/** Call once before the app renders. Resolves with { enabled, email }. */
export async function initAuth() {
  cfg = (await (await fetch("/config.json")).json()).auth;
  if (!cfg) return { enabled: false };

  const url = new URL(location.href);
  const error = url.searchParams.get("error_description") || url.searchParams.get("error");
  if (error) {
    history.replaceState(null, "", url.pathname);
    // Cognito's one-time hiccup right after linking a Google login to an invited
    // account: signing in again works. Retry once, automatically.
    if (/already found an entry/i.test(error) && !sessionStorage.getItem("lcr.retried")) {
      sessionStorage.setItem("lcr.retried", "1");
      await login();
      return new Promise(() => {});
    }
    sessionStorage.removeItem("lcr.retried");
    throw new SignInError(error.replace(/^PreSignUp failed with error\s*/i, "").replace(/\.$/, "") + ".");
  }
  sessionStorage.removeItem("lcr.retried");
  const code = url.searchParams.get("code");
  if (code) {
    const back = await exchange(code, url.searchParams.get("state"));
    history.replaceState(null, "", back); // drop ?code= from the address bar, back to where you started
  }
  if (!readTokens()) return { enabled: true, signedIn: false }; // show the landing page
  const t = readTokens();
  let email = "";
  try { email = JSON.parse(atob(t.id_token.split(".")[1].replace(/-/g, "+").replace(/_/g, "/"))).email; } catch {}
  return { enabled: true, signedIn: true, email };
}

/** Headers for an /api call: the access token, refreshed first if it's about to expire. */
export async function authHeaders() {
  if (!cfg) return {};
  let t = readTokens();
  if (!t) { location.assign("/"); return {}; } // back to the landing page
  if (Date.now() > t.expires_at) {
    try { t = await refresh(t); } catch { clearTokens(); location.assign("/"); return {}; }
  }
  return { Authorization: `Bearer ${t.id_token}` };
}

/** API Gateway said 401: the token was rejected. Back to the landing page to sign in again. */
export async function onUnauthorized() {
  clearTokens();
  if (cfg) location.assign("/");
}

export function logout() {
  clearTokens();
  if (!cfg) return;
  const q = new URLSearchParams({ client_id: cfg.client_id, logout_uri: redirectUri() });
  location.assign(`https://${cfg.domain}/logout?${q}`);
}
