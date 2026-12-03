"use client";
import { Suspense, useState, type FormEvent } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { AuthCard } from "@/components/auth-card";
import { Button, ErrorBox, TextField } from "@/components/ui";
import { api, demoSession } from "@/lib/api";
import { track } from "@/lib/analytics";

function SignupForm() {
  const router = useRouter();
  const sp = useSearchParams();
  const [f, setF] = useState({ firm_name: "", name: "", email: "", password: "" });
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<unknown>(null);
  const pwShort = f.password.length > 0 && f.password.length < 10;

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true); setErr(null);
    try {
      demoSession.clear();
      const r = await api.auth.signup(f);
      let ref: string | null = sp.get("ref");
      try { ref = ref ?? localStorage.getItem("taxai_referral_code"); } catch { /* ignore */ }
      track("signup_completed", { source: ref ? "referral" : "direct" });
      // The code is redeemed right after MFA enrolment (redeem needs a full session).
      if (ref) { try { localStorage.setItem("taxai_referral_code", ref); } catch { /* ignore */ } }
      router.push(r.mfa_enroll_required ? "/mfa?mode=enroll&next=/app" : "/app");
    } catch (e) { setErr(e); setBusy(false); }
  }
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement>) => setF({ ...f, [k]: e.target.value });

  return (
    <AuthCard title="Create your firm account" subtitle="You’ll be the firm admin. Two-factor authentication is set up next."
      footer={<>Already have an account? <Link className="font-medium text-brand underline" href="/login">Log in</Link></>}>
      <form onSubmit={submit} className="space-y-4" noValidate>
        <TextField label="Firm name" autoComplete="organization" required value={f.firm_name} onChange={set("firm_name")} />
        <TextField label="Your name" autoComplete="name" required value={f.name} onChange={set("name")} />
        <TextField label="Work email" type="email" autoComplete="email" required value={f.email} onChange={set("email")} />
        <TextField label="Password" type="password" autoComplete="new-password" required minLength={10} value={f.password} onChange={set("password")}
          hint="At least 10 characters." error={pwShort ? "Use at least 10 characters." : undefined} />
        <ErrorBox error={err} />
        <Button type="submit" className="w-full" busy={busy} disabled={!f.firm_name || !f.name || !f.email || f.password.length < 10}>Create account</Button>
        <p className="text-xs text-slate-600">Use synthetic documents until your firm completes security onboarding. We never file returns automatically.</p>
      </form>
    </AuthCard>
  );
}

export default function SignupPage() { return <Suspense><SignupForm /></Suspense>; }
