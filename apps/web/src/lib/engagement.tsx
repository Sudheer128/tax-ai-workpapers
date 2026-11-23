"use client";
import { createContext, useContext } from "react";
import type { Engagement } from "@taxai/shared-ts";

export const EngagementCtx = createContext<{ engagement: Engagement; reload: () => Promise<void> } | null>(null);
export function useEngagement() {
  const v = useContext(EngagementCtx);
  if (!v) throw new Error("useEngagement outside engagement layout");
  return v;
}
