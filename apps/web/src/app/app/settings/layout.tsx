"use client";
import type { ReactNode } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import type { Permission } from "@taxai/shared-ts";
import { useSession } from "@/lib/session";
import { cx } from "@/components/ui";

const ITEMS: [string, string, Permission][] = [
  ["", "Security & firm", "read"], ["members", "Members & roles", "read"], ["ai", "AI controls", "read"], ["branding", "Branding & domain", "read"],
  ["billing", "Billing & usage", "read"], ["integrations", "Integrations", "read"], ["developers", "API & webhooks", "admin"],
  ["templates", "Template builder", "write"], ["marketplace", "Template marketplace", "read"], ["audit", "Audit log", "review"],
  ["analytics", "Analytics & KPIs", "review"], ["referrals", "Referrals", "read"],
];

export default function SettingsLayout({ children }: { children: ReactNode }) {
  const path = usePathname();
  const { can } = useSession();
  return (
    <div className="grid gap-6 lg:grid-cols-[220px_1fr]">
      <nav aria-label="Settings">
        <h1 className="mb-2 text-lg font-semibold">Settings</h1>
        <ul className="flex gap-1 overflow-x-auto lg:flex-col">
          {ITEMS.filter(([, , p]) => can(p)).map(([seg, label]) => {
            const href = seg ? `/app/settings/${seg}` : "/app/settings";
            const active = seg ? path.startsWith(href) : path === href;
            return <li key={seg}><Link href={href} aria-current={active ? "page" : undefined} className={cx("block whitespace-nowrap rounded-md px-3 py-1.5 text-sm", active ? "bg-slate-200 font-semibold" : "text-slate-700 hover:bg-slate-100")}>{label}</Link></li>;
          })}
        </ul>
      </nav>
      <div className="min-w-0 space-y-5">{children}</div>
    </div>
  );
}
