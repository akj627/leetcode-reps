// Light, Dark or Auto (follow the system setting). Saved in this browser only.
//
// How it works: styles.css defines the light colors on :root, and the dark ones
// twice: under prefers-color-scheme: dark (unless data-theme="light"), and under
// data-theme="dark". So Auto = no attribute, and Light/Dark = set the attribute.
// index.html applies the saved choice before the page draws, so there's no flash.

const KEY = "lr.theme";
export const THEMES = ["auto", "light", "dark"];

export function getTheme() {
  try { const t = localStorage.getItem(KEY); return THEMES.includes(t) ? t : "auto"; } catch { return "auto"; }
}

export function setTheme(t) {
  try { t === "auto" ? localStorage.removeItem(KEY) : localStorage.setItem(KEY, t); } catch {}
  if (t === "auto") document.documentElement.removeAttribute("data-theme");
  else document.documentElement.setAttribute("data-theme", t);
}
