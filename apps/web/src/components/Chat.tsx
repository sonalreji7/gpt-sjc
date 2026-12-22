"use client";

/**
 * GPT-SJC student chat.
 *
 * Mobile-first, accessible chat over POST /api/ask/stream (SSE). The
 * assistant answer streams in chunk-by-chunk with a smooth reveal;
 * abstained answers are shown distinctly, and every answer lists its
 * citations with document title + page so students can verify.
 *
 * No keys, no auth, no storage of questions beyond this tab's memory.
 * The bot still replies in the student's own language (English,
 * Malayalam, or Manglish) — only the interface strings are English.
 */

import { useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";

import { askQuestionStream, submitFeedback } from "@/lib/api";
import type { AskResponse, Citation, FeedbackRating, HistoryTurn } from "@/lib/api";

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
  /** The student question this assistant turn answered (for feedback). */
  question?: string;
  feedback?: FeedbackRating | "sent";
  feedbackOpen?: boolean;
}

const SUGGESTIONS = [
  "What documents are required at admission?",
  "പ്രവേശന സമയത്ത് എന്തെല്ലാം രേഖകൾ ആവശ്യമാണ്?",
  "Admission-nu enthaanu documents venadathu?",
  "For which academic year are admissions open?",
];

let nextId = 1;

/** Reveals text progressively even if chunks arrive in bursts. */
function useReveal(full: string, active: boolean): string {
  const [shown, setShown] = useState(0);
  const rafRef = useRef<number | null>(null);

  useEffect(() => {
    if (!active) return;
    const tick = () => {
      setShown((prev) => {
        if (prev >= full.length) return prev;
        const remaining = full.length - prev;
        // ~90 chars/sec floor, catch shorter bursts quickly
        const step = Math.max(1, Math.ceil(remaining / 12));
        return Math.min(full.length, prev + step);
      });
    };
    const id = window.setInterval(tick, 16);
    return () => window.clearInterval(id);
  }, [full, active]);

  useEffect(
    () => () => {
      if (rafRef.current) cancelAnimationFrame(rafRef.current);
    },
    [],
  );

  // Once streaming ends, the full text shows immediately (derived, not
  // synced through state — avoids setState-in-effect).
  return active ? full.slice(0, shown) : full;
}

function CitationList({ citations }: { citations: Citation[] }) {
  if (citations.length === 0) return null;
  return (
    <div className="sources" aria-label="Sources">
      <p className="sources-title">Sources — verify before you rely</p>
      <ol>
        {citations.map((c) => {
          const safeUrl = safeHttpUrl(c.source_url);
          return (
            <li key={c.index}>
              <span className="cite-index">[{c.index}]</span>{" "}
              <span className="cite-title">
                {c.document_title ?? "College document"}
              </span>
              {c.page_number != null && (
                <span className="cite-page"> · p.{c.page_number}</span>
              )}
              {safeUrl ? (
                <>
                  {" · "}
                  <a href={safeUrl} target="_blank" rel="noreferrer">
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
      {turn.abstained && <p className="abstain-tag">Not in my verified docs yet</p>}
      <p className="answer-text">
        {revealed}
        {isStreaming && <span className="stream-caret" aria-hidden="true" />}
      </p>
      {!isStreaming && turn.citations && <CitationList citations={turn.citations} />}
      {!isStreaming && ((turn.citations && turn.citations.length > 0) || turn.abstained) && (
        <div className="feedback" aria-label="Rate this answer">
          {sent ? (
            <p className="feedback-thanks">Thanks — feedback recorded.</p>
          ) : rated ? (
            <p className="feedback-thanks">Thanks for your feedback.</p>
          ) : (
            <>
              <span className="feedback-label">Was this helpful?</span>
              <button
                type="button"
                className="feedback-btn"
                aria-label="Helpful"
                onClick={() => onFeedback(turn.id, "up")}
              >
                👍
              </button>
              <button
                type="button"
                className="feedback-btn"
                aria-label="Not helpful"
                aria-expanded={commentOpen}
                onClick={() => setCommentOpen((v) => !v)}
              >
                👎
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
                What was wrong? Don&apos;t include personal details.
              </label>
              <input
                id={`fb-${turn.id}`}
                value={comment}
                onChange={(e) => setComment(e.target.value.slice(0, 300))}
                placeholder="What was wrong? (optional — no personal details)"
                maxLength={300}
              />
              <button type="submit" className="feedback-btn feedback-send">
                Send
              </button>
            </form>
          )}
        </div>
      )}
    </div>
  );
}

export default function Chat() {
  const [question, setQuestion] = useState("");
  const [turns, setTurns] = useState<Turn[]>([]);
  const [busy, setBusy] = useState(false);
  const [statusText, setStatusText] = useState("Checking approved documents…");
  const [error, setError] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const inputRef = useRef<HTMLTextAreaElement | null>(null);
  const logRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    logRef.current?.scrollTo({ top: logRef.current.scrollHeight, behavior: "smooth" });
  }, [turns, busy]);

  useEffect(() => {
    inputRef.current?.focus();
  }, []);

  async function submit(raw: string) {
    const q = raw.trim();
    if (!q || busy) return;
    const history: HistoryTurn[] = turns
      .filter((t) => !t.streaming && t.text.trim().length > 0)
      .slice(-6)
      .map((t) => ({ role: t.role, content: t.text.slice(0, 600) }));

    setError(null);
    setQuestion("");
    setStatusText("Checking approved documents…");
    setTurns((t) => [...t, { id: nextId++, role: "user", text: q }]);
    setBusy(true);

    const assistantId = nextId++;
    setTurns((t) => [
      ...t,
      { id: assistantId, role: "assistant", text: "", streaming: true, question: q },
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
              ? "The answer was interrupted. Please try again."
              : "I couldn't reach the helpdesk just now. Please try again in a moment.",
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
      abortRef.current = null;
      inputRef.current?.focus();
    }
  }

  function onSubmit(e: FormEvent) {
    e.preventDefault();
    void submit(question);
  }

  function handleFeedback(turnId: number, rating: FeedbackRating, comment?: string) {
    const turn = turns.find((t) => t.id === turnId);
    if (!turn || turn.feedback === "sent" || !turn.question) return;
    // Lock the turn immediately (one submission per answer), then send
    // best-effort — a network failure must never error the chat.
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
            <AssistantBubble key={turn.id} turn={turn} onFeedback={handleFeedback} />
          ),
        )}

        {busy && !turns.some((t) => t.streaming && t.text.length > 0) && (
          <div className="bubble bubble-assistant thinking-bubble" aria-label="Thinking">
            <span className="typing-dots" aria-hidden="true">
              <span />
              <span />
              <span />
            </span>
            <p className="thinking">{statusText}</p>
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
