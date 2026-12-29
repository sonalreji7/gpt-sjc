"use client";

/**
 * GPT-SJC dedicated campus helpdesk chat workspace.
 *
 * Full-viewport streaming chat over POST /api/ask/stream (SSE) with
 * progressive reveal, inline citations pointing to approved documents
 * and page numbers, distinct abstention notices when evidence is
 * insufficient, and anonymous thumbs up/down feedback.
 *
 * Interface copy is strictly English. No keys, no auth, and no question
 * storage beyond the current tab's memory.
 */

import { useCallback, useEffect, useImperativeHandle, useRef, useState } from "react";
import type { FormEvent, Ref } from "react";

import { askQuestionStream, submitFeedback } from "@/lib/api";
import type { AskResponse, Citation, FeedbackRating, HistoryTurn } from "@/lib/api";
import { consumePendingPrompt } from "@/lib/chatHandoff";

function safeHttpUrl(raw: string | null): string | null {
  if (!raw) return null;
  try {
    const parsed = new URL(raw);
    return parsed.protocol === "https:" || parsed.protocol === "http:"
      ? parsed.toString()
      : null;
  } catch {
    return null;
  }
}

interface Turn {
  id: number;
  role: "user" | "assistant";
  text: string;
  abstained?: boolean;
  citations?: Citation[];
  language?: AskResponse["language"];
  streaming?: boolean;
  question?: string;
  feedback?: FeedbackRating | "sent";
}

export const HERO_SUGGESTIONS = [
  "What documents are required at admission?",
  "For which academic year are admissions open?",
  "How are internal assessments calculated?",
  "What are the library borrowing rules?",
];

export interface ChatHandle {
  submit: (question: string) => void;
  reset: () => void;
}

interface ChatProps {
  ref?: Ref<ChatHandle>;
  fullPage?: boolean;
  onTurnsChange?: (count: number) => void;
}

let nextId = 1;

function useReveal(full: string, active: boolean): string {
  const [shown, setShown] = useState(0);

  useEffect(() => {
    if (!active) return;
    const id = window.setInterval(() => {
      setShown((prev) => {
        if (prev >= full.length) return prev;
        const remaining = full.length - prev;
        const step = Math.max(1, Math.ceil(remaining / 12));
        return Math.min(full.length, prev + step);
      });
    }, 16);
    return () => window.clearInterval(id);
  }, [full, active]);

  return active ? full.slice(0, shown) : full;
}

function CitationList({ citations }: { citations: Citation[] }) {
  if (citations.length === 0) return null;
  return (
    <div className="sources" aria-label="Sources">
      <p className="sources-title mono-meta">
        <span className="accent-square accent-square-sm" aria-hidden="true" />
        VERIFIED SOURCES &middot; CHECK BEFORE RELYING
      </p>
      <ol>
        {citations.map((c) => {
          const safeUrl = safeHttpUrl(c.source_url);
          return (
            <li key={c.index}>
              <span className="cite-index">[{c.index}]</span>{" "}
              <span className="cite-title">
                {c.document_title ?? "Approved campus document"}
              </span>
              {c.page_number != null && (
                <span className="cite-page"> &middot; p.{c.page_number}</span>
              )}
              {safeUrl ? (
                <>
                  {" · "}
                  <a href={safeUrl} target="_blank" rel="noreferrer">
                    View source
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

function AssistantBubble({
  turn,
  onFeedback,
}: {
  turn: Turn;
  onFeedback: (turnId: number, rating: FeedbackRating, comment?: string) => void;
}) {
  const revealed = useReveal(turn.text, !!turn.streaming);
  const isStreaming = !!turn.streaming;
  const [commentOpen, setCommentOpen] = useState(false);
  const [comment, setComment] = useState("");
  const sent = turn.feedback === "sent";
  const rated = turn.feedback === "up" || turn.feedback === "down";

  return (
    <div
      className={`bubble bubble-assistant${turn.abstained ? " is-abstained" : ""}${
        isStreaming ? " is-streaming" : ""
      }`}
    >
      {turn.abstained && (
        <p className="abstain-tag mono-meta">Insufficient verified evidence</p>
      )}
      <p className="answer-text">
        {revealed}
        {isStreaming && <span className="stream-caret" aria-hidden="true" />}
      </p>
      {!isStreaming && turn.citations && <CitationList citations={turn.citations} />}
      {!isStreaming && ((turn.citations && turn.citations.length > 0) || turn.abstained) && (
        <div className="feedback" aria-label="Rate this answer">
          {sent ? (
            <p className="feedback-thanks mono-meta">Feedback recorded. Thank you.</p>
          ) : rated ? (
            <p className="feedback-thanks mono-meta">Thank you for rating.</p>
          ) : (
            <>
              <span className="feedback-label mono-meta">Helpful?</span>
              <button
                type="button"
                className="feedback-btn"
                aria-label="Helpful"
                onClick={() => onFeedback(turn.id, "up")}
              >
                <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
                  <path d="M7 10v12" />
                  <path d="M15 5.88 14 10h5.83a2 2 0 0 1 1.92 2.56l-2.33 8A2 2 0 0 1 17.5 22H4a2 2 0 0 1-2-2v-8a2 2 0 0 1 2-2h2.76a2 2 0 0 0 1.79-1.11L12 2a3.13 3.13 0 0 1 3 3.88Z" />
                </svg>
              </button>
              <button
                type="button"
                className="feedback-btn"
                aria-label="Not helpful"
                aria-expanded={commentOpen}
                onClick={() => setCommentOpen((v) => !v)}
              >
                <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
                  <path d="M17 14V2" />
                  <path d="M9 18.12 10 14H4.17a2 2 0 0 1-1.92-2.56l2.33-8A2 2 0 0 1 6.5 2H20a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2h-2.76a2 2 0 0 0-1.79 1.11L12 22a3.13 3.13 0 0 1-3-3.88Z" />
                </svg>
              </button>
            </>
          )}
          {commentOpen && !sent && (
            <form
              className="feedback-comment"
              onSubmit={(e) => {
                e.preventDefault();
                onFeedback(turn.id, "down", comment.trim() || undefined);
              }}
            >
              <label className="sr-only" htmlFor={`fb-${turn.id}`}>
                Optional feedback note without personal details
              </label>
              <input
                id={`fb-${turn.id}`}
                value={comment}
                onChange={(e) => setComment(e.target.value.slice(0, 300))}
                placeholder="Briefly note what missed (no personal details)"
                maxLength={300}
              />
              <button type="submit" className="feedback-btn feedback-send mono-meta">
                Send
              </button>
            </form>
          )}
        </div>
      )}
    </div>
  );
}

export default function Chat({ ref, fullPage = false, onTurnsChange }: ChatProps) {
  const [question, setQuestion] = useState("");
  const [turns, setTurns] = useState<Turn[]>([]);
  const [busy, setBusy] = useState(false);
  const [statusText, setStatusText] = useState("Searching approved documents…");
  const [error, setError] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const inputRef = useRef<HTMLTextAreaElement | null>(null);
  const logRef = useRef<HTMLDivElement | null>(null);
  const busyRef = useRef(false);
  const turnsRef = useRef<Turn[]>([]);
  const pendingToRunRef = useRef<string | null>(null);
  const pendingReadRef = useRef(false);

  useEffect(() => {
    busyRef.current = busy;
  }, [busy]);

  useEffect(() => {
    turnsRef.current = turns;
    onTurnsChange?.(turns.length);
  }, [turns, onTurnsChange]);

  useEffect(() => {
    if (turns.length > 0) {
      logRef.current?.scrollTo({
        top: logRef.current.scrollHeight,
        behavior: "smooth",
      });
    }
  }, [turns, busy]);

  const submit = useCallback(async (raw: string) => {
    const q = raw.trim();
    if (!q || busyRef.current) return;
    const history: HistoryTurn[] = turnsRef.current
      .filter((t) => !t.streaming && t.text.trim().length > 0)
      .slice(-6)
      .map((t) => ({ role: t.role, content: t.text.slice(0, 600) }));

    setError(null);
    setQuestion("");
    setStatusText("Searching approved documents…");
    setTurns((t) => [...t, { id: nextId++, role: "user", text: q }]);
    setBusy(true);
    busyRef.current = true;

    const assistantId = nextId++;
    setTurns((t) => [
      ...t,
      {
        id: assistantId,
        role: "assistant",
        text: "",
        streaming: true,
        question: q,
      },
    ]);

    const controller = new AbortController();
    abortRef.current = controller;
    let gotAny = false;
    try {
      const res = await askQuestionStream(
        q,
        { history },
        controller.signal,
        (partial) => {
          gotAny = true;
          setTurns((t) =>
            t.map((turn) =>
              turn.id === assistantId
                ? {
                    ...turn,
                    text: partial.answer,
                    abstained: partial.abstained,
                    citations: partial.citations,
                    language: partial.language,
                    streaming: true,
                  }
                : turn,
            ),
          );
        },
        (status) => setStatusText(status),
      );
      setTurns((t) =>
        t.map((turn) =>
          turn.id === assistantId
            ? {
                ...turn,
                text: res.answer,
                abstained: res.abstained,
                citations: res.citations,
                language: res.language,
                streaming: false,
              }
            : turn,
        ),
      );
    } catch (err) {
      if ((err as Error).name !== "AbortError") {
        const msg = (err as Error).message || "";
        const isRateLimit = msg.toLowerCase().includes("too many requests");
        setError(
          isRateLimit
            ? msg
            : gotAny
              ? "The response stream was interrupted. Please try asking again."
              : "Unable to reach the helpdesk backend right now. Verify the API server is running and try again.",
        );
        if (!gotAny) {
          setTurns((t) => t.filter((turn) => turn.id !== assistantId));
        } else {
          setTurns((t) =>
            t.map((turn) =>
              turn.id === assistantId ? { ...turn, streaming: false } : turn,
            ),
          );
        }
      } else {
        setTurns((t) =>
          t.map((turn) =>
            turn.id === assistantId ? { ...turn, streaming: false } : turn,
          ),
        );
      }
    } finally {
      setBusy(false);
      busyRef.current = false;
      abortRef.current = null;
      inputRef.current?.focus();
    }
  }, []);

  const handleClear = useCallback(() => {
    abortRef.current?.abort();
    setTurns([]);
    setError(null);
    setQuestion("");
    inputRef.current?.focus();
  }, []);

  useImperativeHandle(
    ref,
    () => ({
      submit: (raw: string) => {
        void submit(raw);
      },
      reset: handleClear,
    }),
    [submit, handleClear],
  );

  // When arriving on /chat from a landing page prompt or chip, immediately
  // continue that question here once (and survive React Strict Mode's
  // double-invocation by caching the consumed value in a ref).
  useEffect(() => {
    if (!fullPage) return;
    if (!pendingReadRef.current) {
      pendingReadRef.current = true;
      pendingToRunRef.current = consumePendingPrompt();
    }
    const pending = pendingToRunRef.current;
    if (pending) {
      const id = window.setTimeout(() => {
        const q = pendingToRunRef.current;
        if (!q) return;
        pendingToRunRef.current = null;
        void submit(q);
      }, 20);
      return () => window.clearTimeout(id);
    }
    inputRef.current?.focus();
  }, [fullPage, submit]);

  function onSubmit(e: FormEvent) {
    e.preventDefault();
    void submit(question);
  }

  function handleFeedback(turnId: number, rating: FeedbackRating, comment?: string) {
    const turn = turns.find((t) => t.id === turnId);
    if (!turn || turn.feedback === "sent" || !turn.question) return;
    setTurns((t) =>
      t.map((x) => (x.id === turnId ? { ...x, feedback: "sent" as const } : x)),
    );
    void submitFeedback({
      question: turn.question,
      answer: turn.text,
      rating,
      language: turn.language ?? "en",
      abstained: !!turn.abstained,
      citedDocumentIds: (turn.citations ?? []).map((c) => c.document_id),
      comment: comment ?? null,
    });
  }

  if (fullPage) {
    return (
      <div className="chat-workspace">
        <div className="chat-workspace-scroll" ref={logRef} aria-live="polite">
          <div className="chat-workspace-inner">
            {turns.length === 0 ? (
              <div className="chat-welcome">
                <p className="mono-eyebrow centered">
                  <span className="accent-square" aria-hidden="true" />
                  GPT-SJC HELPDESK &middot; DEVAGIRI
                </p>
                <h1 className="chat-welcome-title">Ask anything.</h1>
                <p className="chat-welcome-lead">
                  Grounded answers from approved handbooks, circulars, and
                  notices of St. Joseph&apos;s College (Autonomous), Devagiri.
                  Sources are cited on every response.
                </p>
                <div className="chat-welcome-grid">
                  {HERO_SUGGESTIONS.map((s) => (
                    <button
                      key={s}
                      type="button"
                      className="chat-suggestion-card"
                      onClick={() => void submit(s)}
                    >
                      <span>{s}</span>
                      <span className="suggestion-arrow" aria-hidden="true">
                        &rarr;
                      </span>
                    </button>
                  ))}
                </div>
              </div>
            ) : (
              <div className="chat-thread">
                {turns.map((turn) =>
                  turn.role === "user" ? (
                    <div key={turn.id} className="bubble bubble-user">
                      <p>{turn.text}</p>
                    </div>
                  ) : (
                    <AssistantBubble
                      key={turn.id}
                      turn={turn}
                      onFeedback={handleFeedback}
                    />
                  ),
                )}

                {busy && !turns.some((t) => t.streaming && t.text.length > 0) && (
                  <div
                    className="bubble bubble-assistant thinking-bubble"
                    aria-label="Searching documents"
                  >
                    <span className="typing-dots" aria-hidden="true">
                      <span />
                      <span />
                      <span />
                    </span>
                    <p className="thinking mono-meta">{statusText}</p>
                  </div>
                )}
              </div>
            )}
          </div>
        </div>

        <div className="chat-dock">
          <div className="chat-dock-inner">
            {error && (
              <p className="error-banner chat-dock-error" role="alert">
                {error}
              </p>
            )}

            <form className="chat-dock-bar" onSubmit={onSubmit}>
              <label className="sr-only" htmlFor="question-input">
                Ask a question about St. Joseph&apos;s College, Devagiri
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
                placeholder="Ask about admissions, exams, notices, or campus policies..."
                rows={1}
                maxLength={1000}
                disabled={busy}
              />
              {busy ? (
                <button
                  type="button"
                  className="composer-submit is-stop"
                  aria-label="Stop generating"
                  onClick={() => abortRef.current?.abort()}
                >
                  <svg viewBox="0 0 24 24" width="14" height="14" fill="currentColor">
                    <rect x="6" y="6" width="12" height="12" rx="2" />
                  </svg>
                </button>
              ) : (
                <button
                  type="submit"
                  className="composer-submit"
                  aria-label="Submit question"
                  disabled={!question.trim()}
                >
                  <svg
                    viewBox="0 0 24 24"
                    width="16"
                    height="16"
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
              )}
            </form>

            <p className="chat-dock-disclaimer mono-meta">
              Independent prototype &middot; Verify important dates with the college office
            </p>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="chat-console glass-panel">
      <div className="chat-console-head">
        <div className="chat-status">
          <span className="accent-square accent-square-sm" aria-hidden="true" />
          <span className="mono-meta">LIVE SESSION &middot; APPROVED CORPUS ONLY</span>
        </div>
        {turns.length > 0 && (
          <button
            type="button"
            className="chat-reset mono-meta"
            onClick={handleClear}
          >
            New thread
          </button>
        )}
      </div>

      <div className="chat-log" ref={logRef} aria-live="polite">
        {turns.length === 0 && (
          <div className="chat-empty">
            <p className="chat-empty-lead">
              Ask about admissions, exams, handbooks, or published college
              notices. Every factual claim cites its source document and page
              number.
            </p>
            <div className="chips">
              {HERO_SUGGESTIONS.map((s) => (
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
            <AssistantBubble key={turn.id} turn={turn} onFeedback={handleFeedback} />
          ),
        )}

        {busy && !turns.some((t) => t.streaming && t.text.length > 0) && (
          <div className="bubble bubble-assistant thinking-bubble" aria-label="Searching documents">
            <span className="typing-dots" aria-hidden="true">
              <span />
              <span />
              <span />
            </span>
            <p className="thinking mono-meta">{statusText}</p>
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
          Ask a question about St. Joseph&apos;s College, Devagiri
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
          placeholder="Ask about admissions, exams, notices, or campus policies..."
          rows={1}
          maxLength={1000}
          disabled={busy}
        />
        {busy ? (
          <button
            type="button"
            className="composer-submit is-stop"
            aria-label="Stop generating"
            onClick={() => abortRef.current?.abort()}
          >
            <svg viewBox="0 0 24 24" width="14" height="14" fill="currentColor">
              <rect x="6" y="6" width="12" height="12" rx="2" />
            </svg>
          </button>
        ) : (
          <button
            type="submit"
            className="composer-submit"
            aria-label="Submit question"
            disabled={!question.trim()}
          >
            <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="2.1" strokeLinecap="round" strokeLinejoin="round">
              <line x1="12" y1="19" x2="12" y2="5" />
              <polyline points="5 12 12 5 19 12" />
            </svg>
          </button>
        )}
      </form>
    </div>
  );
}
