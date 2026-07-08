import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "TokenPilot — Dashboard",
  description:
    "Per-day cost, savings, cache-hit-rate, router-tier and compression analytics for the TokenPilot gateway.",
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="en" className="dark">
      <head>
        <link rel="preconnect" href="https://rsms.me/" />
        <link rel="stylesheet" href="https://rsms.me/inter/inter.css" />
      </head>
      <body>{children}</body>
    </html>
  );
}
