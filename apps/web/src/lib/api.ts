/**
 * Typed client for the GPT-SJC FastAPI backend.
 *
 * The backend base URL comes from NEXT_PUBLIC_API_URL (see .env.example).
 * It is a public URL only — never put secrets in it. All API keys and the
 * Supabase service-role key stay server-side in the FastAPI app.
 */

export interface Citation {
  index: number;
  document_id: string;
  document_title: string | null;
  source_url: string | null;
  file_path: string | null;
  category: string | null;
  page_number: number | null;
}

export type DetectedLanguage = "en" | "ml" | "manglish";

export interface AskResponse {
  answer: string;
  citations: Citation[];
  abstained: boolean;
  evidence_used: number;
  language: DetectedLanguage;
}

const API_BASE =
  process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

export async function askQuestion(
  question: string,
  opts?: { topK?: number; category?: string },
  signal?: AbortSignal,
): Promise<AskResponse> {
  const res = await fetch(`${API_BASE}/api/ask`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      question,
      top_k: opts?.topK ?? 5,
      category: opts?.category ?? null,
    }),
    signal,
  });
  if (!res.ok) {
    let detail = `Request failed (${res.status})`;
    try {
      const body: unknown = await res.json();
      if (
        body !== null &&
        typeof body === "object" &&
        "detail" in body &&
        typeof (body as { detail: unknown }).detail === "string"
      ) {
        detail = (body as { detail: string }).detail;
      }
    } catch {
      // keep generic detail
    }
    throw new Error(detail);
  }
  return (await res.json()) as AskResponse;
}

/**
 * Streaming variant: POST /api/ask/stream (SSE). Calls onPartial with the
 * growing answer as chunks arrive, then resolves with the final response.
 * Falls back to the plain endpoint if streaming is unavailable.
 */
export async function askQuestionStream(
  question: string,
  opts: { topK?: number; category?: string } | undefined,
  signal: AbortSignal | undefined,
  onPartial: (partial: AskResponse) => void,
): Promise<AskResponse> {
  let res: Response;
  try {
    res = await fetch(`${API_BASE}/api/ask/stream`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "text/event-stream",
      },
      body: JSON.stringify({
        question,
        top_k: opts?.topK ?? 5,
        category: opts?.category ?? null,
      }),
      signal,
    });
  } catch (err) {
    if ((err as Error).name === "AbortError") throw err;
    return askQuestion(question, opts, signal);
  }

  if (!res.ok || !res.body) {
    return askQuestion(question, opts, signal);
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let last: AskResponse | null = null;

  const flush = (chunk: string) => {
    buffer += chunk;
    let idx: number;
    while ((idx = buffer.indexOf("\n\n")) >= 0) {
      const block = buffer.slice(0, idx);
      buffer = buffer.slice(idx + 2);
      for (const line of block.split("\n")) {
        if (!line.startsWith("data:")) continue;
        const data = line.slice(5).trim();
        if (!data) continue;
        try {
          const parsed = JSON.parse(data) as AskResponse & { done?: boolean };
          if (parsed && typeof parsed.answer === "string") {
            last = parsed;
            onPartial(parsed);
          }
        } catch {
          // ignore malformed keep-alive frames
        }
      }
    }
  };

  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    flush(decoder.decode(value, { stream: true }));
  }
  flush(decoder.decode());

  if (!last) {
    return askQuestion(question, opts, signal);
  }
  return last;
}

export type FeedbackRating = "up" | "down";

export interface FeedbackPayload {
  question: string;
  answer: string;
  rating: FeedbackRating;
  language: DetectedLanguage;
  abstained: boolean;
  citedDocumentIds: string[];
  comment?: string | null;
}

/**
 * Anonymous thumbs up/down on a finished answer. Best-effort by design:
 * callers should treat failure as non-fatal (the answer was already shown).
 */
export async function submitFeedback(payload: FeedbackPayload): Promise<boolean> {
  try {
    const res = await fetch(`${API_BASE}/api/ask/feedback`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        question: payload.question,
        answer: payload.answer,
        rating: payload.rating,
        language: payload.language,
        abstained: payload.abstained,
        cited_document_ids: payload.citedDocumentIds,
        comment: payload.comment ?? null,
      }),
    });
    return res.ok;
  } catch {
    return false;
  }
}
