/**
 * Lightweight same-tab handoff between the landing page and /chat.
 *
 * Uses sessionStorage so student questions stay out of URL query strings
 * (and server logs), survive Next.js App Router navigation cleanly, and
 * are consumed once on arrival without re-firing on page refresh.
 */

const PENDING_PROMPT_KEY = "gptsjc-pending-prompt";
const INTRO_SEEN_KEY = "gptsjc-intro-seen";

export function savePendingPrompt(prompt: string): void {
  const trimmed = prompt.trim();
  if (!trimmed) return;
  try {
    sessionStorage.setItem(PENDING_PROMPT_KEY, trimmed);
  } catch {
    // storage unavailable (private mode) — user still lands on /chat
  }
}

export function consumePendingPrompt(): string | null {
  try {
    const value = sessionStorage.getItem(PENDING_PROMPT_KEY);
    if (!value) return null;
    sessionStorage.removeItem(PENDING_PROMPT_KEY);
    return value.trim() || null;
  } catch {
    return null;
  }
}

export function markIntroSeen(): void {
  try {
    sessionStorage.setItem(INTRO_SEEN_KEY, "1");
  } catch {
    // ignore storage errors
  }
}

export function hasSeenIntro(): boolean {
  try {
    return sessionStorage.getItem(INTRO_SEEN_KEY) === "1";
  } catch {
    return false;
  }
}
