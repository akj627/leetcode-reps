import React from "react";
import { createRoot } from "react-dom/client";
import App from "./App.jsx";
import { initAuth } from "./auth.js";
import "./styles.css";

const root = createRoot(document.getElementById("root"));

// Sign in first (only on AWS), then show the app.
initAuth()
  .then((auth) => root.render(<App auth={auth} />))
  .catch((e) => root.render(<p className="err banner" style={{ margin: 24 }}>{e.message}</p>));
