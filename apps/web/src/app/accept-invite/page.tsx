"use client";
import { Suspense, useState, type FormEvent } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { AuthCard } from "@/components/auth-card";
import { Button, ErrorBox, TextField } from "@/components/ui";
import { api, demoSession } from "@/lib/api";

function AcceptForm() {
  const router = useRouter();
  const sp = useSearchParams();
  const [token, setToken] = useState(sp.get("token") ?? "");
  const [name, setName] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<unknown>(null);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true); setErr(null);
    try {
      demoSession.clear();
      const r = await api.auth.acceptInvite({ token: token.trim(), name, password });
      if (r.mfa_required) router.push("/mfa?mode=verify&next=/app");
      else if (r.mfa_enroll_required) router.push("/mfa?mode=enroll&next=/app");
      else router.push("/app");
    } catch (e) { setErr(e); setBusy(false); }
  }
  return (
    <AuthCard title="Join your firm" subtitle="Accept the invitation you received. If you already have an account, use the same password.">
      <form onSubmit={submit} className="space-y-4">
        {!sp.get("token") && <TextField label="Invitation code" required value={token} onChange={(e) => setToken(e.target.value)} />}
        <TextField label="Your name" autoComplete="name" required value={name} onChange={(e) => setName(e.target.value)} />
        <TextField label="Password" type="password" autoComplete="new-password" minLength={10} required value={password} onChange={(e) => setPassword(e.target.value)} hint="At least 10 characters." />
        <ErrorBox error={err} />
        <Button type="submit" className="w-full" busy={busy} disabled={!token || !name || password.length < 10}>Accept invitation</Button>
      </form>
    </AuthCard>
  );
}

export default function AcceptInvitePage() { return <Suspense><AcceptForm /></Suspense>; }
