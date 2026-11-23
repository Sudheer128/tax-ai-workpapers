import type { Metadata } from "next";

export const metadata: Metadata = {
  title: "Shared summary",
  description: "Redacted, expiring summary shared by an accounting firm.",
  robots: { index: false, follow: false },
};

export default function Layout({ children }: { children: React.ReactNode }) { return children; }
