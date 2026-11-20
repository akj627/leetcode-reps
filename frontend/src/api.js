import { authHeaders, onUnauthorized } from "./auth.js";

async function req(path, opts = {}) {
  const res = await fetch(`/api${path}`, {
    ...opts,
    headers: { "Content-Type": "application/json", ...(await authHeaders()) },
  });
  if (res.status === 401) {
    await onUnauthorized();
    throw new Error("Your sign-in expired. Signing you in again…");
  }
  if (!res.ok) {
    let msg = `${res.status} ${res.statusText}`;
    try { msg = (await res.json()).detail || msg; } catch {}
    throw new Error(msg);
  }
  return res.json();
}

export const api = {
  companies: () => req("/companies"),
  problems: () => req("/problems"),
  due: () => req("/due"),
  upcoming: (days = 14) => req(`/upcoming?days=${days}`),
  stats: () => req("/stats"),
  attempts: (id) => req(`/problems/${id}/attempts`),
  rate: (id, body) => req(`/problems/${id}/attempts`, { method: "POST", body: JSON.stringify(body) }),
  reset: (id) => req(`/problems/${id}/reset`, { method: "POST" }),
  addCompany: (data) => req("/companies", { method: "POST", body: JSON.stringify(data) }),
  addProblem: (data) => req("/problems", { method: "POST", body: JSON.stringify(data) }),
  me: () => req("/me"),
  saveSettings: (body) => req("/me/settings", { method: "POST", body: JSON.stringify(body) }),
  setReminders: (on) => req("/me/reminders", { method: "POST", body: JSON.stringify({ on }) }),
  resetCalendarLink: () => req("/me/calendar-link", { method: "POST" }),
  adminOverview: () => req("/admin/overview"),
};

// Mirrors backend/app/scheduler.py so buttons can preview the next interval.
export const STEPS_DAYS = [1, 3, 7, 14, 30, 60, 120];
export function previewDays(step, rating) {
  let s;
  if (rating === "again") s = 0;
  else if (rating === "hard") s = Math.max(step, 0);
  else if (rating === "good") s = step + 1;
  else s = step + 2;
  s = Math.min(Math.max(s, 0), STEPS_DAYS.length - 1);
  return STEPS_DAYS[s];
}

export const fmtDays = (d) => (d < 30 ? `${d}d` : d < 365 ? `${Math.round(d / 30)}mo` : `${Math.round(d / 365)}y`);

export function fmtDate(iso) {
  if (!iso) return "—";
  const d = new Date(iso + "T00:00:00");
  return d.toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" });
}

/** Best (lowest) rank for a problem under the selected company/window. */
export function rankFor(p, company, window) {
  const all = p.ranks || {};
  if (company && window) return all[company]?.[window] ?? null;
  const pool = company ? [all[company] || {}] : Object.values(all);
  const vals = pool.flatMap((w) => Object.values(w));
  return vals.length ? Math.min(...vals) : null;
}
