import type { Metadata, Viewport } from "next";
import { Inter, Space_Grotesk } from "next/font/google";
import { THEME_BOOT_SCRIPT } from "@/lib/theme-boot";
import "./globals.css";

const inter = Inter({ subsets: ["latin"], variable: "--font-inter", display: "swap" });
const space = Space_Grotesk({ subsets: ["latin"], weight: ["500", "600", "700"], variable: "--font-space", display: "swap" });

export const metadata: Metadata = {
  title: { default: "Evidenced — tax documents to reviewer-ready workpapers", template: "%s · Evidenced" },
  description: "Upload → Analyze → Export evidenced, reviewer-ready workpapers. India-first: bank vs books, AIS/TIS, 26AS / Form 168, GSTR-2B. Every number links to its source.",
};
export const viewport: Viewport = { width: "device-width", initialScale: 1, themeColor: "#0a1f44" };

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    // The boot script may set data-theme before React hydrates.
    <html lang="en-IN" className={`${inter.variable} ${space.variable}`} suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: THEME_BOOT_SCRIPT }} />
      </head>
      <body className="min-h-screen font-sans antialiased">
        <a href="#main" className="sr-only focus:not-sr-only focus:fixed focus:left-2 focus:top-2 focus:z-50 focus:rounded focus:bg-white focus:px-3 focus:py-2 focus:shadow">Skip to content</a>
        {children}
      </body>
    </html>
  );
}
