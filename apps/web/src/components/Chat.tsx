"use client";

/**
 * GPT-Sjc student chat (M7).
 *
 * Mobile-first, accessible chat over POST /api/ask. Answers render plain
 * text (the backend owns formatting; we never eval HTML from it), abstained
 * answers are shown distinctly, and every non-abstained answer lists its
 * citations with document title + page so students can verify.
 *
 * No keys, no auth, no storage of questions beyond this tab's memory.
 */

import { useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";

import { askQuestion } from "@/lib/api";
import type { AskResponse, Citation, LiveCheckStatus } from "@/lib/api";

interface Turn {
  id: number;
  role: "user" | "assistant";
  text: string;
  abstained?: boolean;
  citations?: Citation[];
  language?: AskResponse["language"];
  query_category?: AskResponse["query_category"];
  requires_live_check?: boolean;
  live_check_status?: LiveCheckStatus;
  is_general_knowledge?: boolean;
}

function fmtDate(iso: string | null): string | null {
  if (!iso) return null;
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return null;
  return d.toLocaleDateString(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
  });
}

const SUGGESTIONS = [
  "What documents are required at admission?",
  "പ്രവേശന സമയത്ത് എന്തെല്ലാം രേഖകൾ ആവശ്യമാണ്?",
  "Admission-nu enthaanu documents venadathu?",
  "For which academic year are admissions open?",
];

let nextId = 1;

function CitationList({ citations }: { citations: Citation[] }) {
  if (citations.length === 0) return null;
  return (
    <div className="sources" aria-label="Sources">
      <p className="sources-title">Sources — verify before you rely</p>
      <ol>
        {citations.map((c) => {
          const published = fmtDate(c.published_at);
          return (
            <li key={c.index}>
              <span className="cite-index">[{c.index}]</span>{" "}
              <span className="cite-title">
                {c.document_title ?? "College document"}
              </span>
              {c.page_number != null && (
                <span className="cite-page"> · p.{c.page_number}</span>
              )}
              {(c.section_path ?? c.section_title) && (
                <span className="cite-section">
                  {" · § "}
                  {c.section_path ?? c.section_title}
                </span>
              )}
              {published && (
                <span className="cite-date"> · published {published}</span>
              )}
              {fmtDate(c.last_verified_at) && (
                <span className="cite-date">
                  {" · verified "}
                  {fmtDate(c.last_verified_at)}
                </span>
              )}
              {c.category && (
                <span className="cite-category"> · {c.category}</span>
              )}
              {c.source_url ? (
                <>
                  {" · "}
                  <a href={c.source_url} target="_blank" rel="noreferrer">
                    Official source
                  </a>
                </>
              ) : null}
            </li>
          );
        })}
      </ol>
    </div>
  );
}

function LiveCheckTag({
  status,
  required,
}: {
  status: LiveCheckStatus;
  required?: boolean;
}) {
  if (status === "verified_unchanged") {
    return (
      <p className="live-tag live-ok">
        Verified against official source
      </p>
    );
  }
  if (status === "changed") {
    return (
      <p className="live-tag live-changed">
        Official source changed — update pending review
      </p>
    );
  }
  if (status === "unavailable" && required) {
    return (
      <p className="live-tag live-unavailable">
        Live check unavailable — verify on official website
      </p>
    );
  }
  if (status === null && required) {
    return (
      <p className="live-tag live-unavailable">
        Time-sensitive question — verify on official website
      </p>
    );
  }
  return null;
}

export default function Chat() {
  const [question, setQuestion] = useState("");
  const [turns, setTurns] = useState<Turn[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const inputRef = useRef<HTMLTextAreaElement | null>(null);
  const logRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    logRef.current?.scrollTo({ top: logRef.current.scrollHeight, behavior: "smooth" });
  }, [turns, busy]);

  async function submit(raw: string) {
    const q = raw.trim();
    if (!q || busy) return;
    setError(null);
    setQuestion("");
    setTurns((t) => [...t, { id: nextId++, role: "user", text: q }]);
    setBusy(true);
    const controller = new AbortController();
    abortRef.current = controller;
    try {
      const res = await askQuestion(q, {}, controller.signal);
      setTurns((t) => [
        ...t,
        {
          id: nextId++,
          role: "assistant",
          text: res.answer,
          abstained: res.abstained,
          citations: res.citations,
          language: res.language,
          query_category: res.query_category,
          requires_live_check: res.requires_live_check,
          live_check_status: res.live_check_status,
          is_general_knowledge: res.is_general_knowledge,
        },
      ]);
    } catch (err) {
      if ((err as Error).name !== "AbortError") {
        setError(
          "I couldn't reach the helpdesk just now. Please try again in a moment.",
        );
      }
    } finally {
      setBusy(false);
      abortRef.current = null;
      inputRef.current?.focus();
    }
  }

  function onSubmit(e: FormEvent) {
    e.preventDefault();
    void submit(question);
  }

  return (
    <div className="chat">
      <div className="chat-log" ref={logRef} aria-live="polite">
        {turns.length === 0 && (
          <div className="intro">
            <p>
              Ask about admissions, examinations, or college notices. Answers
              come only from approved college documents and always show their
              sources — if nothing reliable is found, I&apos;ll say so instead
              of guessing.
            </p>
            <p className="intro-ml" lang="ml">
              നിങ്ങളുടെ ക്യാമ്പസ്. എല്ലാ ഉത്തരങ്ങളും ഒരിടത്ത്.
            </p>
            <div className="chips">
              {SUGGESTIONS.map((s) => (
                <button
                  key={s}
                  type="button"
                  className="chip"
                  onClick={() => void submit(s)}
                >
                  {s}
                </button>
              ))}
            </div>
          </div>
        )}

        {turns.map((turn) =>
          turn.role === "user" ? (
            <div key={turn.id} className="bubble bubble-user">
              <p>{turn.text}</p>
            </div>
          ) : (
            <div
              key={turn.id}
              className={`bubble bubble-assistant${turn.abstained ? " is-abstained" : ""}`}
            >
              {turn.abstained && (
                <p className="abstain-tag">No reliable source found</p>
              )}
              <LiveCheckTag
                status={turn.live_check_status ?? null}
                required={turn.requires_live_check}
              />
              {turn.is_general_knowledge && !turn.abstained && (
                <p className="live-tag live-general">
                  General question — answered from college sources where available
                </p>
              )}
              <p className="answer-text">{turn.text}</p>
              {turn.citations && <CitationList citations={turn.citations} />}
            </div>
          ),
        )}

        {busy && (
          <div className="bubble bubble-assistant" aria-label="Thinking">
            <p className="thinking">Checking approved documents…</p>
          </div>
        )}
      </div>

      {error && (
        <p className="error-banner" role="alert">
          {error}
        </p>
      )}

      <form className="composer" onSubmit={onSubmit}>
        <label className="sr-only" htmlFor="question-input">
          Your question (English, Malayalam, or Manglish)
        </label>
        <textarea
          id="question-input"
          ref={inputRef}
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              void submit(question);
            }
          }}
          placeholder="Ask in English, മലയാളം, or Manglish…"
          rows={2}
          maxLength={1000}
          disabled={busy}
        />
        {busy ? (
          <button
            type="button"
            className="send-btn"
            onClick={() => abortRef.current?.abort()}
          >
            Stop
          </button>
        ) : (
          <button type="submit" className="send-btn" disabled={!question.trim()}>
            Ask
          </button>
        )}
      </form>
    </div>
  );
}
