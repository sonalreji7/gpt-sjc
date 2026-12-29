"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import type { FormEvent } from "react";

import { HERO_SUGGESTIONS } from "./Chat";
import ImmersiveIntro, { BrandMark } from "./ImmersiveIntro";
import ThemeToggle from "./ThemeToggle";
import { hasSeenIntro, markIntroSeen, savePendingPrompt } from "@/lib/chatHandoff";

const ROTATING_PLACEHOLDERS = [
  "What documents are required at admission?",
  "When do semester internal assessments take place?",
  "How does the college library lending policy work?",
  "Which academic year handbook is currently indexed?",
];

const PIPELINE_STEPS = [
  {
    index: "01",
    title: "Retrieve.",
    body: "Combines semantic vector search (pgvector) with exact keyword matching so both phrasing variations and specific notice terms surface reliably.",
  },
  {
    index: "02",
    title: "Verify.",
    body: "Only admin-approved, active documents enter the searchable corpus. A calibrated similarity floor triggers honest abstention when evidence is weak.",
  },
  {
    index: "03",
    title: "Cite.",
    body: "Every factual answer includes inline source markers linked to document titles, page numbers, and official URLs when available.",
  },
];

const FAQ_ITEMS = [
  {
    q: "Is GPT-SJC an official service of St. Joseph's College, Devagiri?",
    a: "No. GPT-SJC is an independent, student-built prototype created to help students navigate publicly available college documents more easily. Always verify critical deadlines and fee notices directly with the college office or official website.",
  },
  {
    q: "Where do the answers come from?",
    a: "Answers are generated exclusively from documents that have been parsed, chunked with page references preserved, and explicitly approved for search inside the admin review pipeline.",
  },
  {
    q: "What happens if a question isn't covered by the documents?",
    a: "Instead of guessing or fabricating dates, GPT-SJC abstains and clearly states that no reliable source was found in the approved knowledge base.",
  },
  {
    q: "Are my questions stored with personal data?",
    a: "No sign-in is required to ask questions, and conversations stay in your current browser tab. Optional thumbs up/down feedback records only the answer quality signal — please do not submit personal information.",
  },
];

export default function LandingExperience() {
  const router = useRouter();
  const [introVisible, setIntroVisible] = useState(true);
  const [introExiting, setIntroExiting] = useState(false);

  const [heroQuery, setHeroQuery] = useState("");
  const [placeholderIdx, setPlaceholderIdx] = useState(0);
  const [openFaq, setOpenFaq] = useState<number | null>(0);
  const [scrolled, setScrolled] = useState(false);

  // Skip the intro automatically when returning from /chat in the same tab
  // (users can always revisit it via "Replay intro animation" in the footer).
  useEffect(() => {
    if (!hasSeenIntro()) return;
    const id = window.requestAnimationFrame(() => {
      setIntroVisible(false);
    });
    return () => window.cancelAnimationFrame(id);
  }, []);

  // Rotate placeholder prompts inside the frosted glass bar.
  useEffect(() => {
    const id = window.setInterval(() => {
      setPlaceholderIdx((prev) => (prev + 1) % ROTATING_PLACEHOLDERS.length);
    }, 3800);
    return () => window.clearInterval(id);
  }, []);

  // Track scroll position for floating glass navbar elevation.
  useEffect(() => {
    const onScroll = () => setScrolled(window.scrollY > 24);
    onScroll();
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => window.removeEventListener("scroll", onScroll);
  }, []);

  // Lock body scroll while the immersive intro covers the viewport.
  useEffect(() => {
    if (introVisible && !introExiting) {
      document.body.style.overflow = "hidden";
    } else {
      document.body.style.overflow = "";
    }
    return () => {
      document.body.style.overflow = "";
    };
  }, [introVisible, introExiting]);

  const openChat = useCallback(
    (prompt?: string) => {
      markIntroSeen();
      if (prompt?.trim()) {
        savePendingPrompt(prompt);
      }
      router.push("/chat");
    },
    [router],
  );

  const handleEnterIntro = useCallback(
    (goToChat = false) => {
      markIntroSeen();
      if (goToChat) {
        router.push("/chat");
        return;
      }
      setIntroExiting(true);
      window.setTimeout(() => {
        setIntroVisible(false);
        setIntroExiting(false);
      }, 480);
    },
    [router],
  );

  const handleReplayIntro = useCallback(() => {
    window.scrollTo({ top: 0, behavior: "instant" as ScrollBehavior });
    setIntroExiting(false);
    setIntroVisible(true);
  }, []);

  const onHeroSubmit = (e: FormEvent) => {
    e.preventDefault();
    const q = heroQuery;
    setHeroQuery("");
    openChat(q);
  };

  return (
    <div className="site-root">
      <ImmersiveIntro
        visible={introVisible}
        exiting={introExiting}
        onEnter={handleEnterIntro}
      />

      {/* Persistent translucent glass navbar */}
      <header className={`site-nav${scrolled ? " is-scrolled" : ""}`}>
        <div className="site-nav-inner">
          <a href="#top" className="nav-brand">
            <BrandMark size={17} />
            <span>GPT-SJC</span>
          </a>

          <nav className="nav-links" aria-label="Primary navigation">
            <Link href="/chat">Chat</Link>
            <a href="#how-it-works">How it works</a>
            <a href="#trust">Trust</a>
            <a href="#faq">FAQ</a>
          </nav>

          <div className="nav-actions">
            <ThemeToggle />
            <button
              type="button"
              className="pill-cta-solid"
              onClick={() => openChat()}
            >
              Open chat <span aria-hidden="true">&rarr;</span>
            </button>
          </div>
        </div>
      </header>

      <main id="top" className="landing-main">
        {/* SECTION 1: Origin-inspired monochrome atmospheric sky + glass hero */}
        <section className="hero-section">
          <div className="hero-atmosphere" aria-hidden="true">
            <div className="hero-clouds" />
            <div className="hero-fluted" />
            <div className="hero-vignette" />
            <div className="hero-grain" />
          </div>

          <div className="hero-content">
            <div className="status-pill mono-meta">
              <span className="accent-square accent-square-sm" aria-hidden="true" />
              INDEPENDENT STUDENT PROTOTYPE &middot; DEVAGIRI
            </div>

            <h1 className="hero-headline">
              Your campus.
              <br />
              One answer.
            </h1>

            <p className="hero-subtitle">
              An AI campus helpdesk for St. Joseph&apos;s College (Autonomous),
              Devagiri. Grounded strictly in approved handbooks, circulars, and
              notices &mdash; with verifiable page citations on every response.
            </p>

            {/* Submitting opens the dedicated /chat page directly */}
            <form className="hero-glass-bar" onSubmit={onHeroSubmit}>
              <label className="sr-only" htmlFor="hero-prompt-input">
                Ask GPT-SJC a question
              </label>
              <input
                id="hero-prompt-input"
                type="text"
                value={heroQuery}
                onChange={(e) => setHeroQuery(e.target.value)}
                placeholder={ROTATING_PLACEHOLDERS[placeholderIdx]}
                maxLength={1000}
                autoComplete="off"
              />
              <button
                type="submit"
                className="hero-glass-submit"
                aria-label="Start conversation in full chat"
              >
                <svg
                  viewBox="0 0 24 24"
                  width="17"
                  height="17"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2.1"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                >
                  <line x1="12" y1="19" x2="12" y2="5" />
                  <polyline points="5 12 12 5 19 12" />
                </svg>
              </button>
            </form>

            <p className="hero-caption mono-meta">
              Opens a focused chat workspace &middot; Zero fabricated dates
            </p>

            <div className="hero-chips">
              {HERO_SUGGESTIONS.slice(0, 3).map((prompt) => (
                <button
                  key={prompt}
                  type="button"
                  className="hero-chip"
                  onClick={() => openChat(prompt)}
                >
                  {prompt}
                </button>
              ))}
            </div>

            {/* Dual monochrome trust emblems */}
            <div className="hero-proof mono-meta">
              <div className="proof-item">
                <span className="proof-label">RETRIEVAL</span>
                <span className="proof-value">Hybrid Vector + Keyword</span>
              </div>
              <span className="proof-divider" aria-hidden="true" />
              <div className="proof-item">
                <span className="proof-label">VERIFICATION</span>
                <span className="proof-value">Page-Level Citations</span>
              </div>
            </div>
          </div>
        </section>

        {/* SECTION 2: How It Works — Origin glowing glass cards + Giga structure */}
        <section id="how-it-works" className="section-band hairline-top">
          <div className="section-inner">
            <div className="section-header">
              <p className="mono-eyebrow">
                <span className="accent-square" aria-hidden="true" />
                HOW IT WORKS
              </p>
              <h2 className="section-headline">
                Every answer is traceable.
              </h2>
              <p className="section-lead">
                Designed around strict evidence gates so students get clear
                references instead of confident guesses.
              </p>
            </div>

            <div className="glass-bento">
              <article className="bento-card bento-glow-left">
                <span className="mono-meta bento-tag">DOCUMENT PIPELINE</span>
                <h3>Approved knowledge only</h3>
                <p>
                  Uploaded PDFs are parsed page by page, segmented without
                  crossing page boundaries, embedded, and held in review until
                  explicitly approved for search.
                </p>
              </article>

              <article className="bento-card bento-glow-right">
                <span className="mono-meta bento-tag">SAFETY &amp; HONESTY</span>
                <h3>Built to abstain cleanly</h3>
                <p>
                  Retrieved excerpts are isolated as untrusted data to resist
                  prompt injection. When evidence falls short, the system says
                  it could not find a source.
                </p>
              </article>
            </div>

            <div className="pipeline-grid">
              {PIPELINE_STEPS.map((step) => (
                <div key={step.index} className="pipeline-cell">
                  <span className="mono-meta pipeline-index">{step.index}</span>
                  <h3 className="pipeline-title">{step.title}</h3>
                  <p className="pipeline-body">{step.body}</p>
                </div>
              ))}
            </div>
          </div>
        </section>

        {/* SECTION 3: Eclipse Trust Section (Origin corona disc motif) */}
        <section id="trust" className="section-band hairline-top eclipse-section">
          <div className="section-inner eclipse-inner">
            <div className="eclipse-orb">
              <div className="eclipse-ring" aria-hidden="true" />
              <div className="eclipse-core">
                <p className="mono-eyebrow centered">
                  <span className="accent-square" aria-hidden="true" />
                  INDEPENDENT &amp; TRANSPARENT
                </p>
                <h2 className="eclipse-headline">
                  Clarity without guesswork.
                </h2>
                <p className="eclipse-body">
                  GPT-SJC is a student-built prototype and is not an official
                  service of St. Joseph&apos;s College (Autonomous), Devagiri.
                  Always confirm key academic dates and circulars with the
                  college office.
                </p>
                <button
                  type="button"
                  className="btn-solid eclipse-cta"
                  onClick={() => openChat()}
                >
                  Open full chat <span aria-hidden="true">&rarr;</span>
                </button>
              </div>
            </div>
          </div>
        </section>

        {/* SECTION 4: Minimal hairline FAQ */}
        <section id="faq" className="section-band hairline-top">
          <div className="section-inner faq-inner">
            <div className="section-header">
              <p className="mono-eyebrow">
                <span className="accent-square" aria-hidden="true" />
                FAQ
              </p>
              <h2 className="section-headline">Common questions.</h2>
            </div>

            <div className="faq-list">
              {FAQ_ITEMS.map((item, idx) => {
                const isOpen = openFaq === idx;
                return (
                  <div
                    key={item.q}
                    className={`faq-item${isOpen ? " is-open" : ""}`}
                  >
                    <button
                      type="button"
                      className="faq-trigger"
                      aria-expanded={isOpen}
                      onClick={() => setOpenFaq(isOpen ? null : idx)}
                    >
                      <span>{item.q}</span>
                      <span className="faq-plus" aria-hidden="true">
                        {isOpen ? "−" : "+"}
                      </span>
                    </button>
                    {isOpen && <p className="faq-answer">{item.a}</p>}
                  </div>
                );
              })}
            </div>
          </div>
        </section>
      </main>

      {/* Giga-inspired minimal dark grid footer */}
      <footer className="site-footer hairline-top">
        <div className="site-footer-inner">
          <div className="footer-brand-col">
            <div className="nav-brand">
              <BrandMark size={17} />
              <span>GPT-SJC</span>
            </div>
            <p className="footer-desc">
              Independent student-built campus helpdesk prototype for
              St. Joseph&apos;s College (Autonomous), Devagiri, Kozhikode.
            </p>
            <button
              type="button"
              className="footer-replay mono-meta"
              onClick={handleReplayIntro}
            >
              Replay intro animation
            </button>
          </div>

          <div className="footer-col">
            <h3 className="mono-meta footer-heading">NAVIGATION</h3>
            <Link href="/chat">Open Chat</Link>
            <a href="#how-it-works">How It Works</a>
            <a href="#trust">Trust &amp; Limits</a>
            <a href="#faq">FAQ</a>
          </div>

          <div className="footer-col">
            <h3 className="mono-meta footer-heading">PRINCIPLES</h3>
            <span>Approved Docs Only</span>
            <span>Page-Level Citations</span>
            <span>Honest Abstention</span>
            <span>Zero PII Collection</span>
          </div>

          <div className="footer-col">
            <h3 className="mono-meta footer-heading">OFFICIAL SOURCE</h3>
            <p className="footer-note">
              Not affiliated with or endorsed by the college administration.
              Verify official notices at{" "}
              <a
                href="https://sjcdevagiri.ac.in"
                target="_blank"
                rel="noreferrer"
              >
                sjcdevagiri.ac.in
              </a>
              .
            </p>
          </div>
        </div>

        <div className="footer-bottom mono-meta">
          <span>GPT-SJC &middot; Student-built prototype</span>
          <span>St. Joseph&apos;s College (Autonomous), Devagiri</span>
        </div>
      </footer>
    </div>
  );
}
