"use client";

/**
 * Admin dashboard — sign in with Supabase Auth (or a local
 * ADMIN_API_TOKEN), then upload PDFs, preview extracted chunks, and
 * approve/reject/archive documents. Only approved documents are ever
 * visible to students or the chatbot.
 *
 * This route is intentionally not linked from the public UI; staff
 * reach it by typing /admin directly.
 *
 * Security: the session access token is sent to FastAPI, which verifies
 * it server-side. The service-role key never exists in this bundle.
 * The local ADMIN_API_TOKEN (dev only) is kept in React state/memory —
 * never localStorage.
 */

import { useCallback, useEffect, useState } from "react";
import type { FormEvent } from "react";

import {
  deleteDocument,
  listChunks,
  listDocuments,
  reviewDocument,
  uploadDocument,
} from "@/lib/adminApi";
import type { AdminChunk, AdminDocument, DocStatus } from "@/lib/adminApi";
import { getSupabase } from "@/lib/supabase";

const CATEGORIES = [
  "admissions",
  "examinations",
  "notices",
  "syllabus",
  "events",
  "general",
] as const;

export default function AdminPage() {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [apiToken, setApiToken] = useState("");
  const [bearer, setBearer] = useState<string | null>(null);
  const [adminLabel, setAdminLabel] = useState<string>("");
  const [signInError, setSignInError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const [docs, setDocs] = useState<AdminDocument[]>([]);
  const [filter, setFilter] = useState<DocStatus | "">("pending");
  const [loadError, setLoadError] = useState<string | null>(null);
  const [selected, setSelected] = useState<AdminDocument | null>(null);
  const [chunks, setChunks] = useState<AdminChunk[]>([]);

  const [uploadTitle, setUploadTitle] = useState("");
  const [uploadCategory, setUploadCategory] = useState<string>("general");
  const [uploadFile, setUploadFile] = useState<File | null>(null);
  const [uploadMsg, setUploadMsg] = useState<string | null>(null);

  const supabase = getSupabase();

  // Restore a Supabase session if one exists.
  useEffect(() => {
    if (!supabase) return;
    void supabase.auth.getSession().then(({ data }) => {
      const s = data.session;
      if (s) {
        setBearer(s.access_token);
        setAdminLabel(s.user.email ?? "admin");
      }
    });
    const { data: sub } = supabase.auth.onAuthStateChange((_e, session) => {
      if (session) {
        setBearer(session.access_token);
        setAdminLabel(session.user.email ?? "admin");
      } else {
        setBearer(null);
        setAdminLabel("");
      }
    });
    return () => sub.subscription.unsubscribe();
  }, [supabase]);

  const refresh = useCallback(async () => {
    if (!bearer) return;
    setLoadError(null);
    try {
      const list = await listDocuments(bearer, filter || undefined);
      setDocs(list);
      if (selected) {
        const fresh = list.find((d) => d.id === selected.id);
        if (fresh) setSelected(fresh);
      }
    } catch (err) {
      setLoadError((err as Error).message);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [bearer, filter]);

  useEffect(() => {
    // Load the document list whenever the credential/filter changes.
    // (refresh only sets state after the fetch resolves — this effect is
    // the standard fetch-on-dependency-change pattern.)
    if (!bearer) return;
    let cancelled = false;
    void listDocuments(bearer, filter || undefined)
      .then((list) => {
        if (cancelled) return;
        setDocs(list);
        setLoadError(null);
      })
      .catch((err: unknown) => {
        if (!cancelled) setLoadError((err as Error).message);
      });
    return () => {
      cancelled = true;
    };
  }, [bearer, filter]);

  async function signInWithSupabase(e: FormEvent) {
    e.preventDefault();
    if (!supabase) {
      setSignInError("Supabase is not configured (NEXT_PUBLIC_SUPABASE_*).");
      return;
    }
    setBusy(true);
    setSignInError(null);
    const { data, error } = await supabase.auth.signInWithPassword({
      email,
      password,
    });
    setBusy(false);
    if (error || !data.session) {
      setSignInError(error?.message ?? "Sign-in failed.");
      return;
    }
    setBearer(data.session.access_token);
    setAdminLabel(data.user.email ?? email);
    setPassword("");
  }

  function signInWithToken(e: FormEvent) {
    e.preventDefault();
    setSignInError(null);
    if (!apiToken.trim()) {
      setSignInError("Enter the ADMIN_API_TOKEN from apps/api/.env.");
      return;
    }
    setBearer(apiToken.trim());
    setAdminLabel("API token (local dev)");
  }

  async function signOut() {
    if (supabase) await supabase.auth.signOut();
    setBearer(null);
    setAdminLabel("");
    setDocs([]);
    setSelected(null);
  }

  async function openChunks(doc: AdminDocument) {
    if (!bearer) return;
    setSelected(doc);
    setChunks([]);
    try {
      setChunks(await listChunks(bearer, doc.id));
    } catch (err) {
      setLoadError((err as Error).message);
    }
  }

  async function act(doc: AdminDocument, action: "approve" | "reject" | "archive") {
    if (!bearer) return;
    try {
      await reviewDocument(bearer, doc.id, action);
      await refresh();
      if (action !== "approve") setSelected(null);
    } catch (err) {
      setLoadError((err as Error).message);
    }
  }

  async function remove(doc: AdminDocument) {
    if (!bearer) return;
    if (!window.confirm(`Archive "${doc.title}"? It will stop being searchable.`)) return;
    try {
      await deleteDocument(bearer, doc.id);
      setSelected(null);
      await refresh();
    } catch (err) {
      setLoadError((err as Error).message);
    }
  }

  async function onUpload(e: FormEvent) {
    e.preventDefault();
    if (!bearer || !uploadFile) return;
    setUploadMsg(null);
    try {
      const doc = await uploadDocument(
        bearer,
        uploadFile,
        uploadTitle.trim() || uploadFile.name,
        uploadCategory,
      );
      setUploadMsg(`Uploaded "${doc.title}" as pending — review it below before students can see it.`);
      setUploadFile(null);
      setUploadTitle("");
      setFilter("pending");
      await refresh();
    } catch (err) {
      setUploadMsg((err as Error).message);
    }
  }

  if (!bearer) {
    return (
      <div className="admin-wrap">
        <h2>Admin sign-in</h2>
        <p className="admin-note">
          Authorized college staff only. Sign in with your Supabase admin
          account, or (local development only) the ADMIN_API_TOKEN.
        </p>
        {signInError && (
          <p className="error-banner" role="alert">{signInError}</p>
        )}
        <form className="admin-card" onSubmit={signInWithSupabase}>
          <h3>Supabase account</h3>
          <label htmlFor="admin-email">Email</label>
          <input
            id="admin-email"
            type="email"
            autoComplete="username"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            required
          />
          <label htmlFor="admin-password">Password</label>
          <input
            id="admin-password"
            type="password"
            autoComplete="current-password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            required
          />
          <button type="submit" className="send-btn" disabled={busy}>
            {busy ? "Signing in…" : "Sign in"}
          </button>
        </form>
        <form className="admin-card" onSubmit={signInWithToken}>
          <h3>Local dev token</h3>
          <label htmlFor="admin-token">ADMIN_API_TOKEN</label>
          <input
            id="admin-token"
            type="password"
            autoComplete="off"
            value={apiToken}
            onChange={(e) => setApiToken(e.target.value)}
          />
          <button type="submit" className="send-btn send-btn-secondary">
            Use token
          </button>
          <p className="admin-note">
            Kept in memory only. Never share or commit this token.
          </p>
        </form>
      </div>
    );
  }

  return (
    <div className="admin-wrap">
      <div className="admin-topbar">
        <p>
          Signed in as <strong>{adminLabel}</strong>
        </p>
        <button type="button" className="chip" onClick={() => void signOut()}>
          Sign out
        </button>
      </div>

      <section className="admin-card">
        <h3>Upload a document (PDF)</h3>
        <form onSubmit={onUpload} className="upload-form">
          <label htmlFor="up-file">PDF file</label>
          <input
            id="up-file"
            type="file"
            accept="application/pdf,.pdf"
            onChange={(e) => setUploadFile(e.target.files?.[0] ?? null)}
            required
          />
          <label htmlFor="up-title">Title</label>
          <input
            id="up-title"
            type="text"
            value={uploadTitle}
            onChange={(e) => setUploadTitle(e.target.value)}
            placeholder="e.g. Admission notification 2026-27"
          />
          <label htmlFor="up-category">Category</label>
          <select
            id="up-category"
            value={uploadCategory}
            onChange={(e) => setUploadCategory(e.target.value)}
          >
            {CATEGORIES.map((c) => (
              <option key={c} value={c}>{c}</option>
            ))}
          </select>
          <button type="submit" className="send-btn" disabled={!uploadFile}>
            Upload as pending
          </button>
        </form>
        {uploadMsg && <p className="admin-note" role="status">{uploadMsg}</p>}
      </section>

      {loadError && (
        <p className="error-banner" role="alert">{loadError}</p>
      )}

      <section className="admin-card">
        <div className="admin-list-head">
          <h3>Documents</h3>
          <label>
            Status{" "}
            <select
              value={filter}
              onChange={(e) => setFilter(e.target.value as DocStatus | "")}
            >
              <option value="">All</option>
              <option value="pending">Pending review</option>
              <option value="approved">Approved</option>
              <option value="rejected">Rejected</option>
              <option value="archived">Archived</option>
            </select>
          </label>
          <button type="button" className="chip" onClick={() => void refresh()}>
            Refresh
          </button>
        </div>
        {docs.length === 0 ? (
          <p className="admin-note">No documents with this status.</p>
        ) : (
          <ul className="doc-list">
            {docs.map((d) => (
              <li key={d.id} className={selected?.id === d.id ? "is-selected" : ""}>
                <button type="button" className="doc-row" onClick={() => void openChunks(d)}>
                  <span className="doc-title">{d.title}</span>
                  <span className={`doc-status status-${d.status}`}>{d.status}</span>
                  {d.category && <span className="doc-cat">{d.category}</span>}
                </button>
              </li>
            ))}
          </ul>
        )}
      </section>

      {selected && (
        <section className="admin-card" aria-label={`Review ${selected.title}`}>
          <h3>{selected.title}</h3>
          <p className="admin-note">
            Status: <strong>{selected.status}</strong>
            {selected.category ? ` · Category: ${selected.category}` : ""}
            {` · Ingested ${new Date(selected.ingested_at).toLocaleString()}`}
          </p>
          <div className="review-actions">
            <button
              type="button"
              className="send-btn"
              disabled={selected.status === "approved"}
              onClick={() => void act(selected, "approve")}
            >
              Approve (make searchable)
            </button>
            <button
              type="button"
              className="send-btn send-btn-secondary"
              disabled={selected.status === "rejected"}
              onClick={() => void act(selected, "reject")}
            >
              Reject
            </button>
            <button
              type="button"
              className="send-btn send-btn-secondary"
              disabled={selected.status === "archived"}
              onClick={() => void act(selected, "archive")}
            >
              Archive
            </button>
            <button
              type="button"
              className="chip chip-danger"
              onClick={() => void remove(selected)}
            >
              Remove file &amp; archive
            </button>
          </div>

          <h4>Extracted chunks ({chunks.length}) — check page numbers</h4>
          {chunks.length === 0 ? (
            <p className="admin-note">Loading chunks…</p>
          ) : (
            <ol className="chunk-list">
              {chunks.map((c) => (
                <li key={c.chunk_index}>
                  <strong>Chunk {c.chunk_index + 1}</strong>
                  {c.page_number != null && <> · p.{c.page_number}</>}
                  {c.section_title ? ` · ${c.section_title}` : ""}
                  {" · "}
                  {c.has_embedding ? "embedded ✓" : "no embedding"}
                  <p>{c.content}</p>
                </li>
              ))}
            </ol>
          )}
        </section>
      )}
    </div>
  );
}
