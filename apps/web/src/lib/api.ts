/**
 * Typed client for the GPT-Sjc FastAPI backend (M7).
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
  section_title: string | null;
  section_path: string | null;
  published_at: string | null;
  last_verified_at: string | null;
}

export type LiveCheckStatus =
  | "verified_unchanged"
  | "changed"
  | "unavailable"
  | null;

export type DetectedLanguage = "en" | "ml" | "manglish";

export interface AskResponse {
  answer: string;
  citations: Citation[];
  abstained: boolean;
  evidence_used: number;
  language: DetectedLanguage;
  query_category: string | null;
  requires_live_check: boolean;
  live_check_status: LiveCheckStatus;
  is_general_knowledge: boolean;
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
