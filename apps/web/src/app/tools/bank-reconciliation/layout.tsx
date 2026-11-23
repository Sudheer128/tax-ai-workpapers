import type { Metadata } from "next";

export const metadata: Metadata = {
  title: "Free bank reconciliation checker",
  description: "Compare a bank statement CSV with a ledger CSV and see unmatched and mismatched entries instantly. Files are not stored.",
};

export default function Layout({ children }: { children: React.ReactNode }) { return children; }
