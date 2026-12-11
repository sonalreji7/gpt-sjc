/**
 * Supabase browser client (M8 admin dashboard).
 *
 * Uses ONLY the anon/publishable key (public by design, protected by RLS).
 * The service-role key must never appear in frontend code — all privileged
 * writes go through the FastAPI backend, which verifies the admin's
 * Supabase JWT server-side (see apps/api/app/services/auth.py).
 */

import { createClient } from "@supabase/supabase-js";
import type { SupabaseClient } from "@supabase/supabase-js";

let cached: SupabaseClient | null = null;

export function supabaseConfigured(): boolean {
  return Boolean(
    process.env.NEXT_PUBLIC_SUPABASE_URL &&
      process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY,
  );
}

export function getSupabase(): SupabaseClient | null {
  if (!supabaseConfigured()) return null;
  cached ??= createClient(
    process.env.NEXT_PUBLIC_SUPABASE_URL as string,
    process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY as string,
  );
  return cached;
}
