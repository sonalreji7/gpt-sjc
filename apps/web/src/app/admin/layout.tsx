import Link from "next/link";
import type { ReactNode } from "react";
import ThemeToggle from "@/components/ThemeToggle";

export default function AdminLayout({ children }: { children: ReactNode }) {
  return (
    <div className="admin-shell">
      <header className="admin-header">
        <div className="admin-header-row">
          <div>
            <Link href="/" className="admin-back mono-meta">
              &larr; BACK TO GPT-SJC
            </Link>
            <h1 className="admin-brand-title">GPT-SJC Admin</h1>
          </div>
          <ThemeToggle />
        </div>
      </header>
      <main className="admin-main">{children}</main>
    </div>
  );
}
