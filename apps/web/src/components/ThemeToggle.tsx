"use client";

import { useState } from "react";

type Theme = "light" | "dark";

function currentTheme(): Theme {
  if (typeof document === "undefined") return "light";
  const attr = document.documentElement.dataset.theme;
  return attr === "dark" || attr === "light" ? attr : "light";
}

export default function ThemeToggle() {
  // Lazy initializer reads the attribute set by layout's pre-paint script;
  // on the server render there is no document, so default "light" and
  // let hydration reconcile (suppressHydrationWarning on <html>).
  const [theme, setTheme] = useState<Theme>(currentTheme);
  const [mounted] = useState(() => typeof document !== "undefined");

  function toggle() {
    const next: Theme = theme === "dark" ? "light" : "dark";
    // Enable the cross-fade transition only from the first manual switch,
    // so the initial paint never animates.
    document.documentElement.classList.add("theme-ready");
    document.documentElement.dataset.theme = next;
    try {
      localStorage.setItem("gptsjc-theme", next);
    } catch {
      // storage unavailable (private mode) — theme still applies this visit
    }
    setTheme(next);
  }

  const isDark = mounted && theme === "dark";

  return (
    <button
      type="button"
      className="theme-toggle"
      onClick={toggle}
      aria-label={isDark ? "Switch to light mode" : "Switch to dark mode"}
      aria-pressed={isDark}
      title={isDark ? "Light mode" : "Dark mode"}
    >
      <span className="theme-toggle-icon" aria-hidden="true">
        {isDark ? (
          <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round">
            <circle cx="12" cy="12" r="4" />
            <path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4" />
          </svg>
        ) : (
          <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
            <path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8Z" />
          </svg>
        )}
      </span>
      <span className="theme-toggle-label">{isDark ? "Light" : "Dark"}</span>
    </button>
  );
}
