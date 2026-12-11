/**
 * Admin API client (M8) — talks to FastAPI with the admin's Supabase JWT
 * (verified server-side) or, in local dev, an ADMIN_API_TOKEN entered on
 * the dashboard login (kept in memory only, never persisted).
 */

import type { Citation } from "@/lib/api";

export type DocStatus = "pending" | "approved" | "rejected" | "archived";

export interface AdminDocument {
  id: string;
  title: string;
  source_url: string | null;
  file_path: string | null;
  source_type: string;
  category: string | null;
  published_at: string | null;
  ingested_at: string;
  status: DocStatus;
  content_hash: string | null;
  version: number;
  is_current: boolean;
  reviewed_at?: string | null;
}

export interface AdminChunk {
  chunk_index: number;
  page_number: number | null;
  section_title: string | null;
  content: string;
  has_embedding: boolean;
}

export interface IngestionJob {
  id: string;
  document_id: string | null;
  status: string;
  error_message: string | null;
}

const API_BASE = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

function authHeaders(token: string): Record<string, string> {
  return { Authorization: `Bearer ${token}` };
}

async function expectOk(res: Response): Promise<void> {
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
}

export async function listDocuments(
  token: string,
  status?: DocStatus,
): Promise<AdminDocument[]> {
  const qs = status ? `?status=${status}&limit=200` : "?limit=200";
  const res = await fetch(`${API_BASE}/api/documents${qs}`, {
    headers: authHeaders(token),
  });
  await expectOk(res);
  return (await res.json()) as AdminDocument[];
}

export async function listChunks(
  token: string,
  documentId: string,
): Promise<AdminChunk[]> {
  const res = await fetch(`${API_BASE}/api/documents/${documentId}/chunks`, {
    headers: authHeaders(token),
  });
  await expectOk(res);
  return (await res.json()) as AdminChunk[];
}

export async function uploadDocument(
  token: string,
  file: File,
  title: string,
  category?: string,
): Promise<AdminDocument> {
  const form = new FormData();
  form.append("file", file);
  form.append("title", title);
  if (category) form.append("category", category);
  const res = await fetch(`${API_BASE}/api/documents`, {
    method: "POST",
    headers: authHeaders(token),
    body: form,
  });
  await expectOk(res);
  return (await res.json()) as AdminDocument;
}

export async function reviewDocument(
  token: string,
  documentId: string,
  action: "approve" | "reject" | "archive",
  category?: string,
): Promise<AdminDocument> {
  const res = await fetch(`${API_BASE}/api/documents/${documentId}/review`, {
    method: "POST",
    headers: { ...authHeaders(token), "Content-Type": "application/json" },
    body: JSON.stringify({ action, category: category ?? null }),
  });
  await expectOk(res);
  return (await res.json()) as AdminDocument;
}

export async function deleteDocument(
  token: string,
  documentId: string,
): Promise<void> {
  const res = await fetch(`${API_BASE}/api/documents/${documentId}`, {
    method: "DELETE",
    headers: authHeaders(token),
  });
  await expectOk(res);
}

export type { Citation };
