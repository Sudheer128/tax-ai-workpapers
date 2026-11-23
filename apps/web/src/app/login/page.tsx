"use client";
import { Suspense, useState, type FormEvent } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { AuthCard, safeNext } from "@/components/auth-card";
import { Button, ErrorBox, TextField } from "@/components/ui";
import { api, demoSession } from "@/lib/api";

function LoginForm() {
  const router = useRouter();
  const sp = useSearchParams();
  const next = safeNext(sp.get("next"));
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<unknown>(null);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true); setErr(null);
    try {
      demoSession.clear();
      const r = await api.auth.login({ email, password });
      const q = `next=${encodeURIComponent(next)}`;
      if (r.mfa_required) router.push(`/mfa?mode=verify&${q}`);
      else if (r.mfa_enroll_required) router.push(`/mfa?mode=enroll&${q}`);
      else router.push(next);
    } catch (e) { setErr(e); setBusy(false); }
  }

  return (
    <AuthCard title="Log in" subtitle={sp.get("expired") ? "Your session ended. Please log in again." : "Welcome back."}
      footer={<>New firm? <Link className="font-medium text-brand underline" href="/signup">Create an account</Link> · <Link className="underline" href="/#try">Try without signing up</Link></>}>
      <form onSubmit={submit} className="space-y-4" noValidate>
        <TextField label="Work email" type="email" autoComplete="email" required value={email} onChange={(e) => setEmail(e.target.value)} />
        <TextField label="Password" type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} />
        <ErrorBox error={err} />
        <Button type="submit" className="w-full" busy={busy} disabled={!email || !password}>Log in</Button>
      </form>
    </AuthCard>
  );
}

export default function LoginPage() { return <Suspense><LoginForm /></Suspense>; }
