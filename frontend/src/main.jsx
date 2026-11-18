import React from "react";
import { createRoot } from "react-dom/client";
import App from "./App.jsx";
import { initAuth, logout } from "./auth.js";
import "./styles.css";

const root = createRoot(document.getElementById("root"));

function SignInProblem({ message }) {
  return (
    <div className="signin-problem">
      <h1>LeetCode Reps</h1>
      <p className="err banner">{message}</p>
      {/* signing out of the app first means the next try starts from Google's account picker */}
      <button className="btn" onClick={logout}>Try a different Google account</button>
    </div>
  );
}

// Sign in first (only on AWS), then show the app.
initAuth()
  .then((auth) => root.render(<App auth={auth} />))
  .catch((e) => root.render(<SignInProblem message={e.message} />));
