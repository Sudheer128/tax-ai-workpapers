/**
 * Firm branding (F-056): colours and logo come from GET /auth/me -> firm.theme. Each firm only ever
 * sees its own theme because it is read from the caller's session; switching firm reloads it.
 * Values are validated (hex colours, https logo) so a theme can never inject arbitrary styles/URLs.
 */
import type { Branding } from "../api/types";

/** `firm.theme` from GET /auth/me (a subset of the firm branding; often `{}`). */
export type FirmTheme = Partial<Branding>;

export interface Theme {
  primary: string;
  onPrimary: string;
  accent: string;
  bg: string;
  card: string;
  text: string;
  muted: string;
  border: string;
  danger: string;
  warning: string;
  success: string;
  aiDraft: string;
  logoUrl: string | null;
  firmName: string;
}

export const DEFAULT_THEME: Theme = {
  primary: "#1F4E79",
  onPrimary: "#FFFFFF",
  accent: "#2E75B6",
  bg: "#F4F6F9",
  card: "#FFFFFF",
  text: "#14202B",
  muted: "#5B6B7A",
  border: "#D9E0E7",
  danger: "#B3261E",
  warning: "#9A6700",
  success: "#1E7B34",
  aiDraft: "#6B4FBB",
  logoUrl: null,
  firmName: "Tax Workpapers",
};

const HEX = /^#([0-9a-f]{3}|[0-9a-f]{6})$/i;

/** Pick dark/white text for contrast on the brand colour (WCAG relative luminance). */
export function onColor(hex: string): string {
  let h = hex.replace("#", "");
  if (h.length === 3) h = h.split("").map((c) => c + c).join("");
  const [r, g, b] = [0, 2, 4].map((i) => {
    const v = parseInt(h.slice(i, i + 2), 16) / 255;
    return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
  });
  const L = 0.2126 * r + 0.7152 * g + 0.0722 * b;
  return L > 0.4 ? "#14202B" : "#FFFFFF";
}

export function themeFrom(firmName: string | undefined, t: FirmTheme | null | undefined): Theme {
  const primary = typeof t?.primary_color === "string" && HEX.test(t.primary_color) ? t.primary_color : DEFAULT_THEME.primary;
  const accent = typeof t?.accent_color === "string" && HEX.test(t.accent_color) ? t.accent_color : primary;
  const logo = typeof t?.logo_url === "string" && /^https:\/\//.test(t.logo_url) ? t.logo_url : null;
  return { ...DEFAULT_THEME, primary, accent, onPrimary: onColor(primary), logoUrl: logo, firmName: firmName ?? DEFAULT_THEME.firmName };
}
