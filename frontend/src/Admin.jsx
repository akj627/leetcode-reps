import React, { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "./api.js";
import { logout } from "./auth.js";
import ThemeSwitch from "./ThemeSwitch.jsx";
import Busy from "./Busy.jsx";

// /admin: everyone's sign-ins and practice. The server only answers for admin emails
// (ADMIN_EMAILS, see backend/app/admin.py); anyone else gets "Not found", so this page
// shows nothing for them either.

function ago(iso) {
  if (!iso) return "—";
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
  if (s < 86400 * 30) return `${Math.floor(s / 86400)}d ago`;
  return new Date(iso).toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });
}
const full = (iso) => (iso ? new Date(iso).toLocaleString() : "");
const When = ({ iso }) => <time dateTime={iso || undefined} title={full(iso)}>{ago(iso)}</time>;
const day = (iso) => (iso ? new Date(iso + "T00:00:00").toLocaleDateString(undefined, { month: "short", day: "numeric" }) : "—");

function Spark({ counts }) {
  const max = Math.max(1, ...counts);
  return (
    <span className="spark" aria-label={`${counts.reduce((a, b) => a + b, 0)} ratings in the last 14 days`}>
      {counts.map((n, i) => (
        <i key={i} style={{ height: `${n ? 20 + (80 * n) / max : 6}%` }} className={n ? "on" : ""}
          title={`${n} on ${new Date(Date.now() - (13 - i) * 864e5).toLocaleDateString(undefined, { month: "short", day: "numeric" })}`} />
      ))}
    </span>
  );
}

const STATUS = { active: "Active", invited: "Invited", disabled: "Disabled" };
const COLS = [
  ["email", "User"], ["status", "Status"], ["last_seen_at", "Last active"], ["last_sign_in_at", "Last sign-in"],
  ["sign_ins", "Sign-ins"], ["joined_at", "Joined"], ["started", "Started"], ["solid", "Solid"], ["due", "Due"],
  ["reviews_7d", "Ratings 7d"], ["reviews_total", "Ratings"], ["activity", "Last 14 days"], ["reminders", "Email"],
  ["timezone", "Reminder at"],
];
const NUMERIC = new Set(["sign_ins", "started", "solid", "due", "reviews_7d", "reviews_total"]);

function Activity({ e }) {
  const who = <b>{e.email || e.user_id}</b>;
  if (e.kind === "sign_in") return <>{who} signed in</>;
  return <>{who} rated <span className="mono">#{e.problem_id}</span> {e.title || ""} <span className={`rtag ${e.rating}`}>{e.rating}</span></>;
}

export default function Admin({ auth = { enabled: false } }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const [sort, setSort] = useState({ k: "last_seen_at", dir: -1 });
  const [shown, setShown] = useState(20);

  const [refreshing, setRefreshing] = useState(false);
  const load = useCallback(async () => {
    setRefreshing(true);
    try { setData(await api.adminOverview()); setError(""); }
    catch (e) { setError(e.message); }
    finally { setRefreshing(false); }
  }, []);
  useEffect(() => { document.title = "Admin · LeetRepeat"; load(); }, [load]);

  const rows = useMemo(() => {
    if (!data) return [];
    const v = (r) => (sort.k === "activity" ? r.reviews_7d : r[sort.k]);
    return [...data.users].sort((a, b) => {
      const x = v(a), y = v(b);
      if (x == null && y == null) return 0;
      if (x == null) return 1; // empty always last
      if (y == null) return -1;
      return (typeof x === "number" ? x - y : String(x).localeCompare(String(y))) * sort.dir;
    });
  }, [data, sort]);

  if (error) {
    const notFound = /not found|404/i.test(error);
    return (
      <div className="app">
        <p className={notFound ? "empty" : "err banner"}>{notFound ? "There's nothing here." : error}</p>
        <a href="/" className="linkbtn">← Back to LeetRepeat</a>
      </div>
    );
  }

  const th = (k, label) => (
    <th key={k} className={NUMERIC.has(k) ? "r" : ""} aria-sort={sort.k === k ? (sort.dir === 1 ? "ascending" : "descending") : "none"}>
      <button onClick={() => setSort((s) => ({ k, dir: s.k === k ? -s.dir : NUMERIC.has(k) || k.endsWith("_at") || k === "activity" ? -1 : 1 }))}>{label}</button>
    </th>
  );

  return (
    <div className="app admin">
      <header className="top">
        <div className="brand">
          <h1>LeetRepeat <span className="admin-tag">Admin</span></h1>
          <p>Who's signed in and how much they practice.</p>
        </div>
        <div className="scope">
          <ThemeSwitch />
          <a className="btn ghost addbtn" href="/">Back to the app</a>
          <button className="btn ghost addbtn" onClick={load} disabled={refreshing}>{refreshing ? "Refreshing…" : "Refresh"}</button>
          {auth.enabled && <button className="btn ghost addbtn" onClick={logout}>Sign out</button>}
        </div>
      </header>

      {!data ? <Busy label="Loading users and activity…" /> : <>
        <div className="stats">
          <div><b>{data.summary.users}</b><span>Users</span></div>
          <div><b>{data.summary.invited}</b><span>Invited, not yet in</span></div>
          <div><b>{data.summary.active_7d}</b><span>Active 7d</span></div>
          <div><b>{data.summary.sign_ins_7d}</b><span>Sign-ins 7d</span></div>
          <div><b>{data.summary.reviews_7d}</b><span>Ratings 7d</span></div>
          <div className="remind"><span className="muted">Updated <When iso={data.generated_at} /></span></div>
        </div>

        <section>
          <h2>Users <span className="count">{rows.length}</span></h2>
          <div className="frame">
            <table className="admin-table">
              <thead><tr>{COLS.map(([k, l]) => th(k, l))}</tr></thead>
              <tbody>
                {rows.map((u) => (
                  <tr key={u.id}>
                    <td className="t">{u.email || <span className="muted mono">{u.id}</span>}{u.is_admin && <span className="pill new">admin</span>}</td>
                    <td><span className={`pill st-${u.status}`}>{STATUS[u.status] || u.status}</span></td>
                    <td><When iso={u.last_seen_at} /></td>
                    <td><When iso={u.last_sign_in_at} /></td>
                    <td className="mono r">{u.sign_ins}</td>
                    <td title={u.invited_at ? `Invited ${full(u.invited_at)}` : ""}>{u.joined_at ? day(u.joined_at.slice(0, 10)) : u.invited_at ? <span className="muted">invited {day(u.invited_at.slice(0, 10))}</span> : "—"}</td>
                    <td className="mono r">{u.started}</td>
                    <td className="mono r">{u.solid}</td>
                    <td className="mono r">{u.due}</td>
                    <td className="mono r">{u.reviews_7d}</td>
                    <td className="mono r" title={u.last_review_on ? `Last rating ${day(u.last_review_on)}` : ""}>{u.reviews_total}</td>
                    <td><Spark counts={u.activity_14d || []} /></td>
                    <td className="muted">{u.reminders || "—"}</td>
                    <td className="muted" title={u.timezone || ""}>{u.reminder_time ? `${u.reminder_time} ${(u.timezone || "").split("/").pop().replace(/_/g, " ")}` : "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            {!rows.length && <p className="empty pad">Nobody yet.</p>}
          </div>
        </section>

        <section>
          <h2>Recent activity <span className="count">last 30 days</span></h2>
          {data.recent.length ? (
            <ol className="feed">
              {data.recent.slice(0, shown).map((e, i) => (
                <li key={i}><When iso={e.at} /><span><Activity e={e} /></span></li>
              ))}
            </ol>
          ) : <p className="empty">No sign-ins or ratings in the last 30 days.</p>}
          {data.recent.length > shown && (
            <button className="btn ghost feed-more" onClick={() => setShown((n) => n + 40)}>
              Show more ({data.recent.length - shown} older)
            </button>
          )}
          <p className="hint small">Sign-ins and ratings are logged from this version on; earlier ratings still count in the table.</p>
        </section>
      </>}
    </div>
  );
}
