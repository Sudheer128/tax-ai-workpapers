"use client";
import { createContext, useContext, type ReactNode } from "react";
import { can as roleCan, type Me, type Permission } from "@taxai/shared-ts";

export interface Session {
  me: Me;
  can: (p: Permission) => boolean;
  reload: () => Promise<void>;
}
const SessionCtx = createContext<Session | null>(null);

export function SessionProvider({ me, reload, children }: { me: Me; reload: () => Promise<void>; children: ReactNode }) {
  return <SessionCtx.Provider value={{ me, reload, can: (p) => roleCan(me.role, p) }}>{children}</SessionCtx.Provider>;
}
export function useSession(): Session {
  const s = useContext(SessionCtx);
  if (!s) throw new Error("useSession must be used inside the app shell");
  return s;
}
export const ROLE_LABEL: Record<string, string> = { firm_admin: "Firm admin", preparer: "Preparer", reviewer: "Reviewer", client: "Client" };
