import React, { useState } from "react";
import { login, logout } from "./auth.js";
import ThemeSwitch from "./ThemeSwitch.jsx";

// What signed-out visitors see on AWS. (Locally there's no sign-in, so the app opens directly.)
// Also shows sign-in problems, e.g. "hasn't been invited", with a way to try another account.

const LADDER = [1, 3, 7, 14, 30, 60, 120]; // scheduler.STEPS_DAYS

export default function Landing({ error }) {
  const [busy, setBusy] = useState(false);
  const signIn = async () => { setBusy(true); await login(); };

  return (
    <div className="landing">
      <header className="landing-top">
        <span className="wordmark">LeetRepeat</span>
        <ThemeSwitch />
      </header>

      <main className="landing-main">
        <section className="hero">
          <h1>Solve it. Forget&nbsp;it.<br /><em>LeetRepeat.</em></h1>
          <p className="lede">
            You solved Two Sum once. Could you solve it cold tomorrow, in an interview?
            LeetRepeat brings every problem back just before you'd forget it, and keeps
            bringing it back until you can.
          </p>

          {error && (
            <div className="landing-error" role="alert">
              <p>{error}</p>
              <button className="linkbtn" onClick={logout}>Try a different Google account</button>
            </div>
          )}

          <button className="google-btn" onClick={signIn} disabled={busy}>
            {busy ? "Opening Google…" : "Sign in with Google"}
          </button>
          <p className="fine">Invite only. Ask whoever runs LeetRepeat to add your Google email.</p>
        </section>

        <section className="ladder-card" aria-label="How a problem comes back">
          <div className="ladder-problem">
            <span className="pnum">#3</span> Longest Substring Without Repeating Characters
            <span className="diff Medium">Medium</span>
          </div>
          <ol className="ladder">
            {LADDER.map((d, i) => (
              <li key={d} className={i < 3 ? "done" : i === 3 ? "next" : ""}>
                <b>{d}</b><span>{d === 1 ? "day" : "days"}</span>
              </li>
            ))}
          </ol>
          <div className="ladder-rate">
            <span className="rtag again">Again</span> back to 1 day
            <span className="rtag good">Good</span> next step
            <span className="rtag easy">Easy</span> skip one
          </div>
        </section>

        <section className="features">
          <div>
            <h3>Rate it, and it reschedules itself</h3>
            <p>After each solve, tap Again, Hard, Good or Easy. The gap until you see it again grows from a day to four months.</p>
          </div>
          <div>
            <h3>Start from what companies ask</h3>
            <p>Company-tagged lists ranked by how often they come up, like Meta's last 3 and 6 months. Add your own problems and companies.</p>
          </div>
          <div>
            <h3>Reminders where you already look</h3>
            <p>A morning email at the time you choose, and a Google Calendar feed with the LeetCode and NeetCode links.</p>
          </div>
        </section>
      </main>
    </div>
  );
}
