import type { Metadata } from "next";
import { GeistMono } from "geist/font/mono";
import { GeistPixelLine } from "geist/font/pixel/line";
import { GeistSans } from "geist/font/sans";
import Script from "next/script";
import type { ReactNode } from "react";
import "./globals.css";

// Runs before first paint: applies the saved theme (defaults to dark so
// the monochrome glass landing page renders cleanly without flashing).
const THEME_INIT = `
try {
  var t = localStorage.getItem("gptsjc-theme");
  if (t !== "light" && t !== "dark") {
    t = "dark";
  }
  document.documentElement.dataset.theme = t;
} catch (e) { document.documentElement.dataset.theme = "dark"; }
`;

export const metadata: Metadata = {
  title: "GPT-SJC — Your campus. One answer.",
  description:
    "An independent student-built campus helpdesk for St. Joseph's College (Autonomous), Devagiri. Grounded answers citing approved college documents, with honest abstention when evidence is missing.",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html
      lang="en"
      className={`${GeistSans.variable} ${GeistMono.variable} ${GeistPixelLine.variable}`}
      suppressHydrationWarning
    >
      <head>
        <Script id="theme-init" strategy="beforeInteractive">
          {THEME_INIT}
        </Script>
      </head>
      <body>{children}</body>
    </html>
  );
}
