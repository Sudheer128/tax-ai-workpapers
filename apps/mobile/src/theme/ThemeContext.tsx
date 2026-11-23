import React, { createContext, useContext, useMemo } from "react";
import type { FirmTheme } from "../api/types";
import { DEFAULT_THEME, themeFrom, type Theme } from "./themeCore";

export { DEFAULT_THEME, onColor, themeFrom, type Theme } from "./themeCore";

const ThemeCtx = createContext<Theme>(DEFAULT_THEME);

export function ThemeProvider({
  firmName,
  theme,
  children,
}: {
  firmName?: string;
  theme?: FirmTheme | null;
  children: React.ReactNode;
}) {
  const value = useMemo(() => themeFrom(firmName, theme), [firmName, theme]);
  return <ThemeCtx.Provider value={value}>{children}</ThemeCtx.Provider>;
}

export const useTheme = () => useContext(ThemeCtx);
