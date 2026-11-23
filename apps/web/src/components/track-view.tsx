"use client";
import { useEffect } from "react";
import { track, type FunnelEvent } from "@/lib/analytics";

export function TrackView({ event, props }: { event: FunnelEvent; props?: Record<string, string | number | boolean> }) {
  useEffect(() => { track(event, props); }, [event]); // eslint-disable-line react-hooks/exhaustive-deps
  return null;
}
