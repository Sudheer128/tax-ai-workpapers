import type { Metadata } from "next";

export const metadata: Metadata = {
  title: "You're invited",
  description: "Invitation to try evidenced, reviewer-ready tax workpapers.",
  robots: { index: false, follow: true },
};

export default function Layout({ children }: { children: React.ReactNode }) { return children; }
