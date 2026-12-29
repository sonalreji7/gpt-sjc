"use client";

import Link from "next/link";
import { useCallback, useRef, useState } from "react";
import Chat from "@/components/Chat";
import type { ChatHandle } from "@/components/Chat";
import { BrandMark } from "@/components/ImmersiveIntro";
import ThemeToggle from "@/components/ThemeToggle";

export default function ChatPage() {
  const chatRef = useRef<ChatHandle | null>(null);
  const [hasTurns, setHasTurns] = useState(false);

  const handleTurnsChange = useCallback((count: number) => {
    setHasTurns(count > 0);
  }, []);

  return (
    <div className="chat-page-shell">
      <div className="chat-page-atmosphere" aria-hidden="true">
        <div className="chat-page-glow" />
        <div className="chat-page-fluted" />
        <div className="chat-page-grain" />
      </div>

      <header className="chat-page-nav">
        <div className="chat-page-nav-inner">
          <div className="chat-nav-left">
            <Link href="/" className="chat-back-link mono-meta">
              <span aria-hidden="true">&larr;</span> Home
            </Link>
            <span className="chat-nav-divider" aria-hidden="true" />
            <Link href="/" className="nav-brand">
              <BrandMark size={16} />
              <span>GPT-SJC</span>
            </Link>
          </div>

          <div className="chat-nav-status mono-meta">
            <span className="accent-square accent-square-sm" aria-hidden="true" />
            APPROVED CORPUS ONLY
          </div>

          <div className="chat-nav-right">
            {hasTurns && (
              <button
                type="button"
                className="chat-new-btn mono-meta"
                onClick={() => chatRef.current?.reset()}
              >
                New chat
              </button>
            )}
            <ThemeToggle />
          </div>
        </div>
      </header>

      <main className="chat-page-main">
        <Chat ref={chatRef} fullPage onTurnsChange={handleTurnsChange} />
      </main>
    </div>
  );
}
