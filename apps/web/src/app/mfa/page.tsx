"use client";
import { Suspense, useEffect, useState, type FormEvent } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import QRCode from "qrcode";
import { AuthCard, safeNext } from "@/components/auth-card";
import { Button, ErrorBox, Loading, TextField } from "@/components/ui";
import { ApiError, api } from "@/lib/api";

function MfaForm() {
  const router = useRouter();
  const sp = useSearchParams();
  const next = safeNext(sp.get("next"));
  const [mode, setMode] = useState<"enroll" | "verify">(sp.get("mode") === "enroll" ? "enroll" : "verify");
  const [secret, setSecret] = useState<string | null>(null);
  const [qr, setQr] = useState<string | null>(null);
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<unknown>(null);
  const [setupErr, setSetupErr] = useState<unknown>(null);

  useEffect(() => {
    if (mode !== "enroll" || secret) return;
    api.auth.mfaSetup().then(async (s) => {
      setSecret(s.secret);
      setQr(await QRCode.toDataURL(s.otpauth_uri, { margin: 1, width: 220, errorCorrectionLevel: "M" }));
    }).catch((e) => {
      if (e instanceof ApiError && e.status === 409) setMode("verify"); // already enabled
      else if (e instanceof ApiError && e.status === 401) router.replace(`/login?expired=1&next=${encodeURIComponent(next)}`);
      else setSetupErr(e);
    });
  }, [mode, secret, next, router]);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true); setErr(null);
    try {
      if (mode === "enroll") {
        await api.auth.mfaEnable(code.trim());
        await redeemPendingReferral();
      } else await api.auth.mfaVerify(code.trim());
      router.push(next);
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) router.replace(`/login?expired=1&next=${encodeURIComponent(next)}`);
      setErr(e); setBusy(false);
    }
  }

  return (
    <AuthCard title={mode === "enroll" ? "Set up two-factor authentication" : "Two-factor verification"}
      subtitle={mode === "enroll" ? "Scan the code with an authenticator app (Google Authenticator, Microsoft Authenticator, 1Password…), then enter the 6-digit code." : "Enter the 6-digit code from your authenticator app."}>
      {mode === "enroll" && (
        <div className="mb-5">
          {setupErr ? <ErrorBox error={setupErr} /> : !qr ? <Loading label="Generating your secret…" /> : (
            <div className="flex flex-col items-center gap-3">
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img src={qr} alt="QR code for your authenticator app" width={220} height={220} className="rounded border border-slate-200" />
              <details className="w-full text-sm">
                <summary className="cursor-pointer text-slate-700">Can’t scan? Enter the key manually</summary>
                <code data-testid="mfa-secret" className="mt-2 block break-all rounded bg-slate-100 p-2 font-mono text-sm tracking-wider">{secret}</code>
              </details>
            </div>
          )}
        </div>
      )}
      <form onSubmit={submit} className="space-y-4">
        <TextField label="6-digit code" inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{6}" maxLength={6} required
          value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))} autoFocus />
        <ErrorBox error={err} />
        <Button type="submit" className="w-full" busy={busy} disabled={code.length !== 6}>{mode === "enroll" ? "Turn on 2FA and continue" : "Verify"}</Button>
      </form>
    </AuthCard>
  );
}

/** A referral code remembered at signup is redeemed once the new admin has a full session. */
async function redeemPendingReferral() {
  let code: string | null = null;
  try { code = localStorage.getItem("taxai_referral_code"); } catch { return; }
  if (!code) return;
  await api.platform.redeemReferral(code).catch(() => { /* an inactive or own code must not block onboarding */ });
  try { localStorage.removeItem("taxai_referral_code"); } catch { /* ignore */ }
}

export default function MfaPage() { return <Suspense><MfaForm /></Suspense>; }
