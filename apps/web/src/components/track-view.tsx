"use client";
import { useEffect } from "react";
import { track, type EventProps, type FunnelEvent } from "@/lib/analytics";

export function TrackView({ event, props }: { event: FunnelEvent; props?: EventProps }) {
  useEffect(() => { track(event, props); }, [event]); // eslint-disable-line react-hooks/exhaustive-deps
  return null;
}
