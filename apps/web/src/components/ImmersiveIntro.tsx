"use client";

import { useEffect, useState } from "react";
import FluidConstellation from "./FluidConstellation";
import type { ConstellationMode } from "./FluidConstellation";
import ThemeToggle from "./ThemeToggle";

interface ImmersiveIntroProps {
  visible: boolean;
  exiting: boolean;
  onEnter: (scrollToAsk?: boolean) => void;
}

export function BrandMark({ size = 18 }: { size?: number }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      aria-hidden="true"
      className="brand-mark"
    >
      <circle cx="12" cy="5" r="2.6" fill="currentColor" />
      <circle cx="5.5" cy="18" r="2.6" fill="currentColor" />
      <circle cx="18.5" cy="18" r="2.6" fill="#ef5a00" />
      <path
        d="M12 7.5L6.7 15.8M12 7.5L17.3 15.8M8 18H16"
        stroke="currentColor"
        strokeWidth="1.4"
        strokeOpacity="0.55"
        strokeLinecap="round"
      />
    </svg>
  );
}

export default function ImmersiveIntro({
  visible,
  exiting,
  onEnter,
}: ImmersiveIntroProps) {
  const [mode, setMode] = useState<ConstellationMode>("starburst");

  // Cycle organically between radial starburst and fluid cluster drift.
  useEffect(() => {
    if (!visible || exiting) return;
    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (reduce) return;
    const id = window.setInterval(() => {
      setMode((prev) => (prev === "starburst" ? "cluster" : "starburst"));
    }, 5600);
    return () => window.clearInterval(id);
  }, [visible, exiting]);

  // Allow keyboard shortcuts or wheel down to smoothly enter the landing page.
  useEffect(() => {
    if (!visible || exiting) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" || e.key === "Enter") {
        onEnter(false);
      }
    };
    const onWheel = (e: WheelEvent) => {
      if (e.deltaY > 42) {
        onEnter(false);
      }
    };
    window.addEventListener("keydown", onKey);
    window.addEventListener("wheel", onWheel, { passive: true });
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("wheel", onWheel);
    };
  }, [visible, exiting, onEnter]);

  if (!visible) return null;

  return (
    <div
      className={`immersive-intro${exiting ? " is-exiting" : ""}`}
      role="region"
      aria-label="GPT-SJC introduction"
    >
      <div className="intro-backdrop-grain" aria-hidden="true" />

      {/* Antimetal-inspired 3-island floating pill bar */}
      <header className="intro-topbar">
        <nav className="intro-pill intro-pill-nav" aria-label="Intro sections">
          <button type="button" onClick={() => onEnter(false)}>
            Overview
          </button>
          <button type="button" onClick={() => onEnter(true)}>
            Ask
          </button>
          <button
            type="button"
            onClick={() =>
              setMode((m) => (m === "starburst" ? "cluster" : "starburst"))
            }
          >
            {mode === "starburst" ? "Morph" : "Align"}
          </button>
        </nav>

        <div className="intro-pill intro-pill-brand">
          <BrandMark size={16} />
          <span>GPT-SJC</span>
        </div>

        <div className="intro-pill intro-pill-actions">
          <ThemeToggle />
          <button
            type="button"
            className="pill-cta-solid"
            onClick={() => onEnter(true)}
          >
            Start asking
          </button>
        </div>
      </header>

      {/* Main asymmetric 2-column split */}
      <div className="intro-stage">
        <div className="intro-copy">
          <p className="mono-eyebrow">
            <span className="accent-square" aria-hidden="true" />
            ST. JOSEPH&apos;S COLLEGE &middot; DEVAGIRI
          </p>

          <h1 className="intro-headline">
            Answers rooted in source.
          </h1>

          <p className="intro-lead">
            GPT-SJC is an independent campus helpdesk prototype built for
            students. It searches approved college documents, cites every page
            it relies on, and abstains cleanly when evidence is missing.
          </p>

          <div className="intro-cta-row">
            <button
              type="button"
              className="btn-solid"
              onClick={() => onEnter(true)}
            >
              Launch helpdesk <span aria-hidden="true">&rarr;</span>
            </button>

            <button
              type="button"
              className="btn-bracket"
              onClick={() => onEnter(false)}
            >
              <span className="bracket tl" aria-hidden="true" />
              <span className="bracket tr" aria-hidden="true" />
              <span className="bracket bl" aria-hidden="true" />
              <span className="bracket br" aria-hidden="true" />
              Explore overview
            </button>
          </div>
        </div>

        <div className="intro-visual">
          <FluidConstellation mode={mode} />
        </div>
      </div>

      {/* Bottom hairline utility band */}
      <footer className="intro-bottombar">
        <span className="intro-hint mono-meta">
          <span className="hint-dot" aria-hidden="true" />
          Move cursor across nodes &middot; Scroll or click to enter
        </span>
        <div className="intro-controls">
          <button
            type="button"
            className="icon-circle-btn"
            aria-label={mode === "starburst" ? "Fluid drift mode" : "Radial alignment mode"}
            title={mode === "starburst" ? "Morph to fluid cluster" : "Align radially"}
            onClick={() =>
              setMode((m) => (m === "starburst" ? "cluster" : "starburst"))
            }
          >
            <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
              <path d="M21 12a9 9 0 1 1-2.64-6.36" />
              <polyline points="21 3 21 9 15 9" />
            </svg>
          </button>
          <button
            type="button"
            className="icon-circle-btn"
            aria-label="Enter site"
            title="Enter site"
            onClick={() => onEnter(false)}
          >
            <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
              <line x1="12" y1="5" x2="12" y2="19" />
              <polyline points="19 12 12 19 5 12" />
            </svg>
          </button>
        </div>
      </footer>
    </div>
  );
}
