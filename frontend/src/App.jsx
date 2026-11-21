import React, { useCallback, useEffect, useMemo, useState } from "react";
import { api, fmtDate, fmtDays, previewDays, rankFor } from "./api.js";
import { logout } from "./auth.js";
import ThemeSwitch from "./ThemeSwitch.jsx";
import Busy from "./Busy.jsx";

const RATINGS = [
  { key: "again", label: "Again", hint: "Couldn't solve it" },
  { key: "hard", label: "Hard", hint: "Solved, with struggle or hints" },
  { key: "good", label: "Good", hint: "Solved cleanly" },
  { key: "easy", label: "Easy", hint: "Instant, could explain it cold" },
];
const DIFF_ORDER = { Easy: 0, Medium: 1, Hard: 2 };
const store = {
  get(k, d) { try { const v = localStorage.getItem(k); return v === null ? d : JSON.parse(v); } catch { return d; } },
  set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch {} },
};
const todayIso = () => new Date().toLocaleDateString("en-CA");

// ---------------- reminders ----------------
function useReminders(dueCount) {
  const supported = typeof Notification !== "undefined";
  const [perm, setPerm] = useState(supported ? Notification.permission : "unsupported");

  useEffect(() => {
    document.title = dueCount ? `(${dueCount}) LeetRepeat` : "LeetRepeat";
  }, [dueCount]);

  useEffect(() => {
    if (perm !== "granted" || !dueCount) return;
    const check = () => {
      const last = store.get("lastReminder", "");
      if (last === todayIso()) return;
      new Notification("LeetRepeat", {
        body: `${dueCount} problem${dueCount === 1 ? "" : "s"} due for a redo today.`,
      });
      store.set("lastReminder", todayIso());
    };
    check();
    const id = setInterval(check, 60 * 60 * 1000);
    return () => clearInterval(id);
  }, [perm, dueCount]);

  const enable = async () => supported && setPerm(await Notification.requestPermission());
  return { perm, enable };
}

// ---------------- small pieces ----------------
const Diff = ({ d }) => <span className={`diff ${d}`}>{d}</span>;

function RankChips({ ranks }) {
  const entries = Object.entries(ranks || {});
  if (!entries.length) return null;
  return (
    <span className="chips">
      {entries.map(([c, ws]) => (
        <span key={c} className="rankchip" title={`${c} frequency rank`}>
          {c} {Object.entries(ws).sort().map(([w, r]) => `${w} #${r}`).join(" · ")}
        </span>
      ))}
    </span>
  );
}

function Links({ p }) {
  return (
    <span className="links">
      <a href={p.leetcode_url} target="_blank" rel="noopener">LeetCode ↗</a>
      {p.neetcode_url && <a href={p.neetcode_url} target="_blank" rel="noopener">NeetCode ↗</a>}
    </span>
  );
}

function StatusPill({ p }) {
  if (p.status === "new") return <span className="pill new">New</span>;
  if (p.status === "due") return <span className="pill due">Due</span>;
  return <span className="pill sched">{fmtDate(p.due_date)}</span>;
}

// ---------------- review card ----------------
function ReviewCard({ p, onRated, compact }) {
  const [minutes, setMinutes] = useState("");
  const [notes, setNotes] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

  const rate = async (rating) => {
    setBusy(true); setErr("");
    try {
      const updated = await api.rate(p.id, { rating, minutes: minutes ? +minutes : null, notes: notes || null });
      setMinutes(""); setNotes("");
      onRated(updated, rating);
    } catch (e) { setErr(e.message); } finally { setBusy(false); }
  };

  return (
    <article className={`card ${compact ? "compact" : ""}`}>
      <div className="card-head">
        <div className="card-title">
          <span className="pnum">#{p.id}</span>
          <a className="ptitle" href={p.leetcode_url} target="_blank" rel="noopener">{p.title}</a>
        </div>
        <div className="meta">
          <Diff d={p.difficulty} />
          <span className="topic">{p.topic}</span>
          <RankChips ranks={p.ranks} />
        </div>
        <div className="meta sub">
          <Links p={p} />
          <span>
            {p.reps === 0 ? "Never reviewed" : `Reviewed ${p.reps}× · last ${fmtDate(p.last_reviewed)}`}
            {p.lapses > 0 && ` · forgot ${p.lapses}×`}
          </span>
        </div>
      </div>
      <div className="log">
        <label>Minutes<input type="number" min="0" inputMode="numeric" value={minutes} onChange={(e) => setMinutes(e.target.value)} placeholder="e.g. 18" /></label>
        <label className="grow">Notes<input value={notes} onChange={(e) => setNotes(e.target.value)} placeholder="Pattern, mistake to revisit, edge case…" /></label>
      </div>
      <div className="rate" role="group" aria-label={`Rate #${p.id}`}>
        {RATINGS.map((r) => (
          <button key={r.key} className={`rbtn ${r.key}`} disabled={busy} onClick={() => rate(r.key)} title={r.hint}>
            <b>{r.label}</b>
            <span>{fmtDays(previewDays(p.step, r.key))}</span>
          </button>
        ))}
      </div>
      {err && <p className="err">{err}</p>}
    </article>
  );
}

// ---------------- views ----------------
function TodayView({ problems, loading, company, window, onRated, openProblem }) {
  const due = useMemo(
    () => problems.filter((p) => p.status === "due")
      .sort((a, b) => a.due_date.localeCompare(b.due_date) || (rankFor(a, company, window) ?? 1e9) - (rankFor(b, company, window) ?? 1e9)),
    [problems, company, window]
  );
  // New problems to start: best-ranked unstarted problem from each topic, then by rank.
  const suggestions = useMemo(() => {
    const fresh = problems.filter((p) => p.status === "new" && rankFor(p, company, window) !== null)
      .sort((a, b) => rankFor(a, company, window) - rankFor(b, company, window));
    const seen = new Set(), picks = [];
    for (const p of fresh) { if (!seen.has(p.topic)) { seen.add(p.topic); picks.push(p); } if (picks.length === 4) break; }
    return picks;
  }, [problems, company, window]);

  return (
    <div className="stack">
      <section>
        <h2>Due for a redo {!loading && <span className="count">{due.length}</span>}</h2>
        {loading ? <Busy label="Loading your reviews…" /> : due.length === 0 ? (
          <p className="empty">Nothing due right now. Start one of the problems below, or come back tomorrow.</p>
        ) : (
          <div className="grid">{due.map((p) => <ReviewCard key={p.id} p={p} onRated={onRated} />)}</div>
        )}
      </section>
      <section>
        <h2>Start something new</h2>
        <p className="hint">Highest-ranked problem you haven't touched in each of four different topics. Solve it, then rate it to put it on the schedule.</p>
        {loading ? <Busy label="Picking problems…" />
          : <div className="grid">{suggestions.map((p) => <ReviewCard key={p.id} p={p} onRated={onRated} compact />)}</div>}
        <button className="linkbtn" onClick={() => openProblem(null)}>Browse all problems →</button>
      </section>
    </div>
  );
}

function AllView({ problems, loading, company, window, openProblem }) {
  const [q, setQ] = useState(store.get("f.q", ""));
  const [topic, setTopic] = useState(store.get("f.topic", ""));
  const [diff, setDiff] = useState(store.get("f.diff", ""));
  const [stat, setStat] = useState(store.get("f.stat", ""));
  const [sort, setSort] = useState(store.get("f.sort", { k: "rank", dir: 1 }));
  useEffect(() => { store.set("f.q", q); store.set("f.topic", topic); store.set("f.diff", diff); store.set("f.stat", stat); store.set("f.sort", sort); }, [q, topic, diff, stat, sort]);

  const topics = useMemo(() => [...new Set(problems.map((p) => p.topic))].sort(), [problems]);
  const rows = useMemo(() => {
    const needle = q.trim().toLowerCase().replace(/^#/, "");
    const val = (p, k) => {
      if (k === "rank") return rankFor(p, company, window);
      if (k === "difficulty") return DIFF_ORDER[p.difficulty];
      if (k === "status") return p.status === "due" ? 0 : p.status === "scheduled" ? 1 : 2;
      return p[k];
    };
    return problems
      .filter((p) => (!needle || p.title.toLowerCase().includes(needle) || String(p.id) === needle)
        && (!topic || p.topic === topic) && (!diff || p.difficulty === diff) && (!stat || p.status === stat)
        && (!company || p.ranks?.[company]) && (!company || !window || p.ranks?.[company]?.[window]))
      .sort((a, b) => {
        const va = val(a, sort.k), vb = val(b, sort.k);
        if (va == null && vb != null) return 1;
        if (vb == null && va != null) return -1;
        if (va == null && vb == null) return a.id - b.id;
        const r = typeof va === "string" ? va.localeCompare(vb) : va - vb;
        return (r || a.id - b.id) * sort.dir;
      });
  }, [problems, q, topic, diff, stat, sort, company, window]);

  const th = (k, label, cls = "") => (
    <th className={cls} aria-sort={sort.k === k ? (sort.dir === 1 ? "ascending" : "descending") : "none"}>
      <button onClick={() => setSort(sort.k === k ? { k, dir: -sort.dir } : { k, dir: k === "acceptance" || k === "reps" ? -1 : 1 })}>{label}</button>
    </th>
  );

  return (
    <div className="stack">
      <div className="filters">
        <input type="search" placeholder="Search title or number" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search" />
        <select value={topic} onChange={(e) => setTopic(e.target.value)} aria-label="Topic">
          <option value="">All topics</option>{topics.map((t) => <option key={t}>{t}</option>)}
        </select>
        <select value={diff} onChange={(e) => setDiff(e.target.value)} aria-label="Difficulty">
          <option value="">Any difficulty</option><option>Easy</option><option>Medium</option><option>Hard</option>
        </select>
        <select value={stat} onChange={(e) => setStat(e.target.value)} aria-label="Status">
          <option value="">Any status</option><option value="due">Due</option><option value="scheduled">Scheduled</option><option value="new">New</option>
        </select>
        <span className="count-inline">{loading ? "Loading…" : `${rows.length} problems`}</span>
      </div>
      <div className="frame">
        <table>
          <thead><tr>
            {th("status", "Status")}
            {th("rank", company && window ? `${company} ${window}` : company ? `${company} rank` : "Best rank", "r")}
            {th("id", "#", "r")}
            {th("title", "Problem")}
            <th>Links</th>
            {th("difficulty", "Difficulty")}
            {th("topic", "Topic")}
            {th("acceptance", "Accept.", "r")}
            {th("reps", "Reps", "r")}
          </tr></thead>
          <tbody>
            {rows.map((p) => {
              const rk = rankFor(p, company, window);
              return (
                <tr key={p.id} onClick={() => openProblem(p)} className={p.status}>
                  <td><StatusPill p={p} /></td>
                  <td className={`mono r ${rk && rk <= 25 ? "hot" : ""}`}>{rk ?? "—"}</td>
                  <td className="mono r muted">{p.id}</td>
                  <td className="t"><button className="rowlink" onClick={(e) => { e.stopPropagation(); openProblem(p); }}>{p.title}</button></td>
                  <td onClick={(e) => e.stopPropagation()}><Links p={p} /></td>
                  <td><Diff d={p.difficulty} /></td>
                  <td className="muted">{p.topic}</td>
                  <td className="mono r">{p.acceptance != null ? `${p.acceptance.toFixed(1)}%` : "—"}</td>
                  <td className="mono r">{p.reps}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
        {loading ? <Busy label="Loading problems…" />
          : !rows.length && <p className="empty pad">No problems match these filters.</p>}
      </div>
    </div>
  );
}

function CopyField({ value }) {
  const [copied, setCopied] = useState(false);
  const copy = async (e) => {
    try { await navigator.clipboard.writeText(value); setCopied(true); setTimeout(() => setCopied(false), 1500); }
    catch { e.target.closest(".copyfield").querySelector("input").select(); }
  };
  return (
    <div className="copyfield">
      <input id="feed-url" readOnly value={value} onFocus={(e) => e.target.select()} aria-label="Calendar feed link" />
      <button className="btn ghost" onClick={copy}>{copied ? "Copied" : "Copy"}</button>
    </div>
  );
}

const browserZone = () => { try { return Intl.DateTimeFormat().resolvedOptions().timeZone; } catch { return ""; } };
const allZones = () => {
  try { return Intl.supportedValuesOf("timeZone"); }
  catch { return ["America/New_York", "America/Chicago", "America/Denver", "America/Los_Angeles", "Europe/London",
    "Europe/Berlin", "Asia/Kolkata", "Asia/Singapore", "Asia/Tokyo", "Australia/Sydney", "UTC"]; }
};
const fmtTime = (hhmm) => {
  const [h, m] = hhmm.split(":").map(Number);
  return new Date(2000, 0, 1, h, m).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
};

function TimeSetting({ me, setMe }) {
  const [time, setTime] = useState(me.reminder_time);
  const [zone, setZone] = useState(me.timezone || browserZone());
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState("");
  const zones = useMemo(() => { const z = allZones(); return z.includes(zone) ? z : [zone, ...z]; }, [zone]);
  const changed = time !== me.reminder_time || zone !== me.timezone;
  const save = async () => {
    setBusy(true); setMsg("");
    try { setMe(await api.saveSettings({ reminder_time: time, timezone: zone })); setMsg("Saved."); }
    catch (e) { setMsg(e.message); } finally { setBusy(false); }
  };
  return (
    <section className="calbox">
      <div>
        <h2>Your reminder time</h2>
        <p className="hint">
          {me.reminders === "unavailable"
            ? <>When your calendar events start. Your time zone also decides when your day rolls over.</>
            : <>When your reminder email arrives (within 30 minutes) and your calendar events start. Your time zone also
              decides when your day rolls over.</>}
        </p>
        <div className="settings-row">
          <label>Time<input id="set-time" type="time" step="900" value={time} onChange={(e) => setTime(e.target.value)} /></label>
          <label className="grow">Time zone
            <select id="set-zone" value={zone} onChange={(e) => setZone(e.target.value)}>
              {zones.map((z) => <option key={z} value={z}>{z.replace(/_/g, " ")}</option>)}
            </select>
          </label>
          <button className="btn" disabled={busy || !changed || !time} onClick={save}>Save</button>
        </div>
        <p className="hint small">
          {msg || <>Currently {fmtTime(me.reminder_time)}, {(me.timezone || browserZone()).replace(/_/g, " ")}.</>}
        </p>
      </div>
    </section>
  );
}

function ReminderSetting({ me, setMe }) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  if (me.reminders === "unavailable") return null; // local: the Mac notification does this job
  const toggle = async (on) => {
    setBusy(true); setErr("");
    try { setMe(await api.setReminders(on)); } catch (e) { setErr(e.message); } finally { setBusy(false); }
  };
  const text = {
    off: <>Get one email each morning listing what's due, with links. Nothing is sent on days with nothing due.</>,
    pending: <>Almost there: AWS emailed <b>{me.email}</b> a "Subscription Confirmation". Click <b>Confirm subscription</b> in it
      (check spam). The link expires after 3 days; if it does, turn this off and on again.</>,
    on: <>One email a day at {fmtTime(me.reminder_time)} to <b>{me.email}</b> when something is due.</>,
    unknown: <>You're subscribed, but AWS didn't answer when we checked whether you've confirmed. Reload in a minute.</>,
  }[me.reminders];
  return (
    <section className="calbox">
      <div>
        <h2>Email reminders <span className={`pill ${me.reminders === "on" ? "sched" : me.reminders === "pending" ? "due" : "new"}`}>
          {{ on: "On", pending: "Waiting for you to confirm", unknown: "Couldn't check" }[me.reminders] || "Off"}</span></h2>
        <p className="hint">{text}</p>
        {err && <p className="err">{err}</p>}
      </div>
      {me.reminders === "off"
        ? <button className="btn" disabled={busy} onClick={() => toggle(true)}>Turn on</button>
        : <button className="btn ghost" disabled={busy} onClick={() => toggle(false)}>Turn off</button>}
    </section>
  );
}

function UpcomingView({ problems, loading }) {
  const [me, setMe] = useState(null);
  const [confirmReset, setConfirmReset] = useState(false);
  useEffect(() => {
    api.me().then(async (m) => {
      // first visit: adopt this browser's time zone so "today" and reminders match where you are
      const zone = browserZone();
      if (!m.timezone_saved && zone) {
        try { m = await api.saveSettings({ timezone: zone }); } catch {}
      }
      setMe(m);
    }).catch(() => {});
  }, []);
  const feed = me?.calendar_feed_url;
  const resetLink = async () => { setMe(await api.resetCalendarLink()); setConfirmReset(false); };
  const groups = useMemo(() => {
    const soon = problems.filter((p) => p.due_date).sort((a, b) => a.due_date.localeCompare(b.due_date) || a.id - b.id);
    const g = new Map();
    for (const p of soon) {
      const key = p.status === "due" ? "Today (due or overdue)" : fmtDate(p.due_date);
      if (!g.has(key)) g.set(key, []);
      g.get(key).push(p);
    }
    return [...g.entries()];
  }, [problems]);

  return (
    <div className="stack">
      {feed && (
        <section className="calbox">
          <div>
            <h2>Subscribe in Google Calendar</h2>
            <p className="hint">Google Calendar → <b>Other calendars +</b> → <b>From URL</b> → paste this link. Your redos then
              appear on their own and update as you rate problems. Google refreshes subscribed calendars every few hours,
              so changes can take up to a day to show. This link is yours alone: treat it like a password, since anyone with it can see your schedule.</p>
            <CopyField value={feed} />
            {confirmReset ? (
              <p className="danger small">Your current link will stop working and you'll need to subscribe again with the new one.
                <button onClick={resetLink}>Make a new link</button><button onClick={() => setConfirmReset(false)}>Cancel</button></p>
            ) : <button className="linkbtn" onClick={() => setConfirmReset(true)}>Shared it by mistake? Make a new link</button>}
          </div>
        </section>
      )}
      {me && <ReminderSetting me={me} setMe={setMe} />}
      {me && <TimeSetting me={me} setMe={setMe} />}
      <section className="calbox">
        <div>
          <h2>{feed ? "Or add a one-time copy" : "Put your schedule in Google Calendar"}</h2>
          <p className="hint">Each review has an Add button that opens a prefilled Google Calendar event with the LeetCode and NeetCode links. To add everything due in the next 30 days at once, download the file and import it in Google Calendar (Settings → Import &amp; export).</p>
        </div>
        <a className="btn" href={feed || "/api/calendar.ics"}>Download next 30 days (.ics)</a>
      </section>
      {!me && <Busy small label="Loading your settings…" />}
      {loading ? <Busy label="Loading your schedule…" />
        : groups.length === 0 && <p className="empty">Nothing scheduled yet. Rate a problem on the Today tab to start.</p>}
      {groups.map(([day, list]) => (
        <section key={day}>
          <h3>{day} <span className="count">{list.length}</span></h3>
          <ul className="uplist">
            {list.map((p) => (
              <li key={p.id}>
                <span className="pnum">#{p.id}</span>
                <a href={p.leetcode_url} target="_blank" rel="noopener" className="ptitle">{p.title}</a>
                <Diff d={p.difficulty} />
                <span className="spacer" />
                {p.neetcode_url && <a href={p.neetcode_url} target="_blank" rel="noopener" className="muted">NeetCode ↗</a>}
                <a href={p.calendar_link} target="_blank" rel="noopener" className="gcal">+ Google Calendar</a>
              </li>
            ))}
          </ul>
        </section>
      ))}
    </div>
  );
}

function ProblemModal({ p, onClose, onRated, onReset }) {
  const [hist, setHist] = useState(null); // null = still loading
  const [confirm, setConfirm] = useState(false);
  useEffect(() => { api.attempts(p.id).then(setHist).catch(() => setHist([])); }, [p.id, p.reps]);
  useEffect(() => {
    const k = (e) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, [onClose]);

  return (
    <div className="overlay" onClick={onClose}>
      <div className="modal" role="dialog" aria-modal="true" aria-label={p.title} onClick={(e) => e.stopPropagation()}>
        <button className="close" onClick={onClose} aria-label="Close">×</button>
        <ReviewCard p={p} onRated={onRated} />
        <div className="modal-foot">
          <div className="meta">
            <StatusPill p={p} />
            {p.due_date && <span>Next redo {fmtDate(p.due_date)}{p.interval_days ? ` (${fmtDays(p.interval_days)} step)` : ""}</span>}
            {p.calendar_link && <a className="gcal" href={p.calendar_link} target="_blank" rel="noopener">+ Google Calendar</a>}
          </div>
          <h3>History</h3>
          {hist === null ? <Busy small label="Loading history…" /> : hist.length === 0 ? <p className="empty">No attempts yet.</p> : (
            <ul className="hist">
              {hist.map((a) => (
                <li key={a.id}>
                  <span className="mono">{fmtDate(a.reviewed_on)}</span>
                  <span className={`rtag ${a.rating}`}>{a.rating}</span>
                  {a.minutes != null && <span className="mono muted">{a.minutes} min</span>}
                  {a.notes && <span className="note">{a.notes}</span>}
                </li>
              ))}
            </ul>
          )}
          {p.reps > 0 && (confirm ? (
            <p className="danger">Clear the schedule for this problem? History is kept.
              <button onClick={async () => { await onReset(p); setConfirm(false); }}>Yes, reset</button>
              <button onClick={() => setConfirm(false)}>Cancel</button></p>
          ) : <button className="linkbtn" onClick={() => setConfirm(true)}>Reset schedule</button>)}
        </div>
      </div>
    </div>
  );
}

function AddProblemModal({ problems, companies, defaultCompany, defaultWindow, onClose, onAdded }) {
  const [f, setF] = useState({
    number: "", title: "", difficulty: "Medium", topic: "", leetcode_url: "", neetcode_url: "", no_neetcode: false,
    company: defaultCompany || "", window: defaultWindow || "", rank: "",
  });
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const set = (k) => (e) => setF({ ...f, [k]: e.target.type === "checkbox" ? e.target.checked : e.target.value });
  useEffect(() => {
    const k = (e) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, [onClose]);

  const num = parseInt(f.number, 10);
  const existing = Number.isFinite(num) ? problems.find((p) => p.id === num) : null;
  const topics = useMemo(() => [...new Set(problems.map((p) => p.topic))].sort(), [problems]);
  const windows = companies.find((c) => c.company.toLowerCase() === f.company.trim().toLowerCase())?.windows || [];
  const listLen = windows.find((w) => w.window === f.window.trim())?.count;
  const alreadyOnList = existing && f.company && existing.ranks?.[companies.find((c) => c.company.toLowerCase() === f.company.trim().toLowerCase())?.company]?.[f.window.trim()];

  const submit = async (e) => {
    e.preventDefault();
    setBusy(true); setErr("");
    try {
      const body = {
        number: num,
        company: f.company.trim() || null,
        window: f.window.trim() || null,
        rank: f.rank ? parseInt(f.rank, 10) : null,
      };
      if (!existing) Object.assign(body, {
        title: f.title.trim(), difficulty: f.difficulty, topic: f.topic.trim() || null,
        leetcode_url: f.leetcode_url.trim() || null, neetcode_url: f.neetcode_url.trim() || null, no_neetcode: f.no_neetcode,
      });
      const added = await api.addProblem(body);
      onAdded(added, !existing);
    } catch (e2) { setErr(e2.message); } finally { setBusy(false); }
  };

  const canSubmit = Number.isFinite(num) && num > 0 && (existing ? f.company.trim() && f.window.trim() : f.title.trim());

  return (
    <div className="overlay" onClick={onClose}>
      <form className="modal addform" role="dialog" aria-modal="true" aria-label="Add problem" onClick={(e) => e.stopPropagation()} onSubmit={submit}>
        <button type="button" className="close" onClick={onClose} aria-label="Close">×</button>
        <h2>Add a problem</h2>

        <div className="frow">
          <label className="narrow">LeetCode #<input id="ap-number" type="number" min="1" inputMode="numeric" required autoFocus value={f.number} onChange={set("number")} placeholder="2034" /></label>
          {!existing && <label className="grow">Title<input id="ap-title" required value={f.title} onChange={set("title")} placeholder="Stock Price Fluctuation" /></label>}
        </div>

        {existing ? (
          <p className="notice">#{existing.id} <b>{existing.title}</b> is already in your catalog ({existing.difficulty}, {existing.topic}). Pick a list below to add it to; your progress on it stays as is.</p>
        ) : (
          <>
            <div className="frow">
              <label>Difficulty
                <select id="ap-diff" value={f.difficulty} onChange={set("difficulty")}><option>Easy</option><option>Medium</option><option>Hard</option></select>
              </label>
              <label className="grow">Topic<input id="ap-topic" list="ap-topics" value={f.topic} onChange={set("topic")} placeholder="Pick or type a new one" /></label>
              <datalist id="ap-topics">{topics.map((t) => <option key={t} value={t} />)}</datalist>
            </div>
            <label>LeetCode link <span className="opt">optional, built from the title if empty</span>
              <input id="ap-lc" type="url" value={f.leetcode_url} onChange={set("leetcode_url")} placeholder="https://leetcode.com/problems/stock-price-fluctuation/" />
            </label>
            <label>NeetCode link <span className="opt">optional</span>
              <input id="ap-nc" type="url" value={f.neetcode_url} onChange={set("neetcode_url")} disabled={f.no_neetcode} placeholder="https://neetcode.io/solutions/…" />
            </label>
            <label className="check"><input id="ap-nonc" type="checkbox" checked={f.no_neetcode} onChange={set("no_neetcode")} /> No NeetCode page for this problem</label>
          </>
        )}

        <fieldset>
          <legend>Add to a company list {existing ? "" : <span className="opt">optional</span>}</legend>
          <div className="frow">
            <label className="grow">Company<input id="ap-company" list="ap-companies" value={f.company} onChange={set("company")} placeholder="Meta, Robinhood…" /></label>
            <datalist id="ap-companies">{companies.map((c) => <option key={c.company} value={c.company} />)}</datalist>
            <label>List<input id="ap-window" list="ap-windows" value={f.window} onChange={set("window")} placeholder="3m, 6m…" disabled={!f.company.trim()} /></label>
            <datalist id="ap-windows">{windows.map((w) => <option key={w.window} value={w.window} />)}</datalist>
            <label className="narrow">Rank<input id="ap-rank" type="number" min="1" value={f.rank} onChange={set("rank")} placeholder="end" disabled={!f.company.trim()} /></label>
          </div>
          <p className="hint small">
            {!f.company.trim() ? "Leave empty to keep it in your catalog without a ranking."
              : alreadyOnList ? `Already #${alreadyOnList} on this list. Saving moves it to the rank you give.`
              : listLen ? `This list has ${listLen} problem${listLen === 1 ? "" : "s"}. Rank 1 puts it at the top; leave Rank empty to add it at the end.`
              : "This creates a new list. Leave Rank empty or use 1."}
          </p>
        </fieldset>

        {err && <p className="err">{err}</p>}
        <div className="actions">
          <button type="button" className="btn ghost" onClick={onClose}>Cancel</button>
          <button type="submit" className="btn" disabled={busy || !canSubmit}>{busy ? "Saving…" : existing ? "Add to list" : "Add problem"}</button>
        </div>
      </form>
    </div>
  );
}

// ---------------- app ----------------
export default function App({ auth = { enabled: false } }) {
  const [problems, setProblems] = useState([]);
  const [companies, setCompanies] = useState([]);
  const [stats, setStats] = useState(null);
  const [error, setError] = useState("");
  const [tab, setTab] = useState(store.get("tab", "today"));
  const [company, setCompany] = useState(store.get("company", ""));
  const [window_, setWindow] = useState(store.get("window", ""));
  const [toast, setToast] = useState(null);
  const [openId, setOpenId] = useState(null);
  const [adding, setAdding] = useState(false);
  const [loading, setLoading] = useState(true); // first load only; later refreshes keep the old data on screen

  const load = useCallback(async () => {
    try {
      const [ps, cs, st] = await Promise.all([api.problems(), api.companies(), api.stats()]);
      setProblems(ps); setCompanies(cs); setStats(st); setError("");
    } catch (e) { setError(`Can't reach the backend (${e.message}). Is it running on port 8000?`); }
    finally { setLoading(false); }
  }, []);
  useEffect(() => { load(); }, [load]);
  // refresh when you come back to the tab, so a new day's due list shows up
  useEffect(() => {
    const v = () => document.visibilityState === "visible" && load();
    document.addEventListener("visibilitychange", v);
    return () => document.removeEventListener("visibilitychange", v);
  }, [load]);
  useEffect(() => { store.set("tab", tab); store.set("company", company); store.set("window", window_); }, [tab, company, window_]);

  const windows = companies.find((c) => c.company === company)?.windows || [];
  useEffect(() => { if (window_ && !windows.some((w) => w.window === window_)) setWindow(""); }, [company, companies]); // eslint-disable-line

  const dueCount = problems.filter((p) => p.status === "due").length;
  const { perm, enable } = useReminders(dueCount);

  const onRated = (updated, rating) => {
    setProblems((ps) => ps.map((p) => (p.id === updated.id ? updated : p)));
    api.stats().then(setStats).catch(() => {});
    setToast({ p: updated, rating });
  };
  const onReset = async (p) => {
    const updated = await api.reset(p.id);
    setProblems((ps) => ps.map((x) => (x.id === updated.id ? updated : x)));
  };
  const onAdded = async (p, isNew) => {
    setAdding(false);
    await load();
    setOpenId(p.id);
    setToast({ p, message: isNew ? `Added #${p.id} ${p.title}.` : `#${p.id} added to the list.` });
  };
  const openProblem = (p) => { if (p) setOpenId(p.id); else setTab("all"); };
  const openP = problems.find((p) => p.id === openId);

  return (
    <div className="app">
      <header className="top">
        <div className="brand">
          <h1>LeetRepeat</h1>
          <p>Solve it. Forget it. LeetRepeat.</p>
        </div>
        <div className="scope">
          <ThemeSwitch />
          <button className="btn addbtn" onClick={() => setAdding(true)}>+ Add problem</button>
          {auth.enabled && (
            <span className="who" title="Signed in">{auth.email}
              <button className="btn ghost addbtn" onClick={logout}>Sign out</button></span>
          )}
          <label>Company
            <select value={company} onChange={(e) => setCompany(e.target.value)}>
              <option value="">All companies</option>
              {companies.map((c) => <option key={c.company}>{c.company}</option>)}
            </select>
          </label>
          <label>List
            <select value={window_} onChange={(e) => setWindow(e.target.value)} disabled={!company}>
              <option value="">{company ? "Best of all windows" : "—"}</option>
              {windows.map((w) => <option key={w.window} value={w.window}>{w.window} ({w.count})</option>)}
            </select>
          </label>
        </div>
      </header>

      {stats && (
        <div className="stats">
          <div><b>{stats.due_today}</b><span>Due now</span></div>
          <div><b>{stats.reviewed_today}</b><span>Done today</span></div>
          <div><b>{stats.started}<small>/{stats.total}</small></b><span>Started</span></div>
          <div><b>{stats.solid}</b><span>Solid (14d+)</span></div>
          <div className="remind">
            {perm === "granted" ? <span className="ok">Desktop reminders on</span>
              : perm === "denied" ? <span className="muted">Reminders blocked in browser settings</span>
              : perm === "unsupported" ? null
              : <button className="btn ghost" onClick={enable}>Turn on desktop reminders</button>}
          </div>
        </div>
      )}

      {error && <p className="err banner">{error}</p>}

      <nav className="tabs" role="tablist">
        {[["today", `Today${dueCount ? ` · ${dueCount}` : ""}`], ["all", "All problems"], ["upcoming", "Schedule"]].map(([k, l]) => (
          <button key={k} role="tab" aria-selected={tab === k} onClick={() => setTab(k)}>{l}</button>
        ))}
      </nav>

      <main>
        {tab === "today" && <TodayView problems={problems} loading={loading} company={company} window={window_} onRated={onRated} openProblem={openProblem} />}
        {tab === "all" && <AllView problems={problems} loading={loading} company={company} window={window_} openProblem={openProblem} />}
        {tab === "upcoming" && <UpcomingView problems={problems} loading={loading} />}
      </main>

      {adding && <AddProblemModal problems={problems} companies={companies} defaultCompany={company} defaultWindow={window_}
        onClose={() => setAdding(false)} onAdded={onAdded} />}

      {openP && <ProblemModal p={openP} onClose={() => setOpenId(null)} onRated={onRated} onReset={onReset} />}

      {toast && (
        <div className="toast" role="status">
          {toast.message ? <span>{toast.message} Solve it, then rate it to schedule the redo.</span> : <>
            <span>#{toast.p.id} rated <b>{toast.rating}</b>. Next redo {fmtDate(toast.p.due_date)}.</span>
            <a href={toast.p.calendar_link} target="_blank" rel="noopener" className="gcal">+ Add to Google Calendar</a>
          </>}
          <button onClick={() => setToast(null)} aria-label="Dismiss">×</button>
        </div>
      )}
    </div>
  );
}
