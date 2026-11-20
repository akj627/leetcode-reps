import React from "react";

// A spinner with a label, shown where a grid or list will appear once its data arrives.
// It fades in after a short delay (styles.css), so fast loads don't flash it.
export default function Busy({ label = "Loading…", small = false }) {
  return (
    <div className={`busy ${small ? "small" : ""}`} role="status" aria-live="polite">
      <span className="spinner" aria-hidden="true" />
      <span>{label}</span>
    </div>
  );
}
