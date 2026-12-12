import type { Metadata } from "next";
import { Geist } from "next/font/google";
import Script from "next/script";
import type { ReactNode } from "react";
import ThemeToggle from "@/components/ThemeToggle";
import "./globals.css";

const geistSans = Geist({
  variable: "--font-geist-sans",
  subsets: ["latin"],
});

// Runs before first paint: applies the saved theme (or system preference)
// so there is no flash of the wrong mode.
const THEME_INIT = `
try {
  var t = localStorage.getItem("gptsjc-theme");
  if (t !== "light" && t !== "dark") {
    t = window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  }
  document.documentElement.dataset.theme = t;
} catch (e) { document.documentElement.dataset.theme = "light"; }
`;

export const metadata: Metadata = {
  title: "GPT-SJC — Your campus. One answer.",
  description:
    "An independent student-built helpdesk for St. Joseph's College (Autonomous), Devagiri. Answers cite approved college documents; when no source is found, it says so instead of guessing.",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en" className={geistSans.variable} suppressHydrationWarning>
      <head>
        <Script id="theme-init" strategy="beforeInteractive">
          {THEME_INIT}
        </Script>
      </head>
      <body>
        <div className="app-shell">
          <header className="app-header">
            <div className="header-row">
              <div className="brand">
                <h1>GPT-SJC</h1>
                <p className="tagline">Your campus. One answer.</p>
              </div>
              <ThemeToggle />
            </div>
            <p className="prototype-note">
              Independent student-built prototype — <strong>not</strong> an
              official college service. Answers come only from approved
              documents and show their sources. Please verify important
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
