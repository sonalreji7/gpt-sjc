import type { Metadata } from "next";
import { Geist } from "next/font/google";
import Link from "next/link";
import type { ReactNode } from "react";
import "./globals.css";

const geistSans = Geist({
  variable: "--font-geist-sans",
  subsets: ["latin"],
});

export const metadata: Metadata = {
  title: "GPT-Sjc — Your campus. One answer.",
  description:
    "An independent student-built helpdesk prototype for St. Joseph's College (Autonomous), Devagiri. Answers cite approved college documents; when no source is found, it says so instead of guessing.",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en" className={geistSans.variable}>
      <body>
        <div className="app-shell">
          <header className="app-header">
            <div className="header-row">
              <h1>GPT-Sjc</h1>
              <nav aria-label="Primary">
                <Link href="/" className="header-link">Ask</Link>
                <Link href="/admin" className="header-link">Admin</Link>
              </nav>
            </div>
            <p className="tagline-ml" lang="ml">
              നിങ്ങളുടെ ക്യാമ്പസ്. എല്ലാ ഉത്തരങ്ങളും ഒരിടത്ത്.
            </p>
            <p className="prototype-note">
              Independent student-built prototype — <strong>not</strong> an
              official college service. Answers come only from approved
              documents and show their sources; please verify important
              dates and deadlines with the college office.
            </p>
          </header>
          <main className="app-main">{children}</main>
          <footer className="app-footer">
            St. Joseph&apos;s College (Autonomous), Devagiri · Built for
            students, sources always shown.
          </footer>
        </div>
      </body>
    </html>
  );
}
