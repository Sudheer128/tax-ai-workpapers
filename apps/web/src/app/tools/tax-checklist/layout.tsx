import type { Metadata } from "next";

export const metadata: Metadata = {
  title: "Tax document checklist by financial year",
  description: "Interactive checklist of documents to collect for income tax, GST, TDS and audit engagements, versioned by financial year (Income-tax Act 1961 and 2025).",
};

export default function Layout({ children }: { children: React.ReactNode }) { return children; }
