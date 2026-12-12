import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "FloatChat — Intelligent Ocean Data Exploration",
  description: "Explore real Argo float observations from Argovis with natural-language search.",
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
