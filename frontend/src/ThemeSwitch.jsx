import React, { useState } from "react";
import { getTheme, setTheme, THEMES } from "./theme.js";

/** Auto / Light / Dark. Used in the app header and on the landing page. */
export default function ThemeSwitch() {
  const [theme, set] = useState(getTheme());
  const labels = { auto: "Auto", light: "Light", dark: "Dark" };
  return (
    <div className="theme-switch" role="group" aria-label="Theme">
      {THEMES.map((t) => (
        <button key={t} aria-pressed={theme === t} title={t === "auto" ? "Follow your system setting" : `${labels[t]} theme`}
          onClick={() => { setTheme(t); set(t); }}>{labels[t]}</button>
      ))}
    </div>
  );
}
