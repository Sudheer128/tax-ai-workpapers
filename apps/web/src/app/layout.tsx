import type { Metadata, Viewport } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: { default: "Evidenced — tax documents to reviewer-ready workpapers", template: "%s · Evidenced" },
  description: "Upload → Analyze → Export evidenced, reviewer-ready workpapers. India-first: bank vs books, AIS/TIS, 26AS / Form 168, GSTR-2B. Every number links to its source.",
};
export const viewport: Viewport = { width: "device-width", initialScale: 1, themeColor: "#1f4f8a" };

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en-IN">
      <body className="min-h-screen antialiased">
        <a href="#main" className="sr-only focus:not-sr-only focus:fixed focus:left-2 focus:top-2 focus:z-50 focus:rounded focus:bg-white focus:px-3 focus:py-2 focus:shadow">Skip to content</a>
        {children}
      </body>
    </html>
  );
}
