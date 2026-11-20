import React from "react";
import { createRoot } from "react-dom/client";
import App from "./App.jsx";
import Landing from "./Landing.jsx";
import Admin from "./Admin.jsx";
import { initAuth } from "./auth.js";
import "./styles.css";

const root = createRoot(document.getElementById("root"));

// On AWS: signed out -> landing page with "Sign in with Google"; signed in -> the app.
// Locally there's no sign-in, so the app opens directly.
// /admin is the admin page; the server decides who may see its data (backend/app/admin.py).
const isAdmin = () => /^\/admin\/?$/.test(location.pathname);

initAuth()
  .then((auth) => root.render(
    auth.enabled && !auth.signedIn ? <Landing /> : isAdmin() ? <Admin auth={auth} /> : <App auth={auth} />))
  .catch((e) => root.render(<Landing error={e.message} />));
