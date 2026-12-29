"use client";

import Link from "next/link";
import { FormEvent, useState } from "react";
import { useRouter } from "next/navigation";
import { requestPortalCode, SubscriberPortalError, verifyPortalCode } from "../../../lib/subscriber-portal-api";

export default function SubscriberPortalLoginPage() {
  const router = useRouter();
  const [tenant, setTenant] = useState("");
  const [username, setUsername] = useState("");
  const [code, setCode] = useState("");
  const [challengeId, setChallengeId] = useState("");
  const [step, setStep] = useState<"identity" | "code">("identity");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function submitIdentity(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true); setError("");
    try {
      const result = await requestPortalCode(tenant.trim(), username.trim());
      setChallengeId(result.challenge_id);
      setStep("code");
    } catch (reason) {
      setError(reason instanceof SubscriberPortalError ? reason.message : "Could not request a sign-in code.");
    } finally { setBusy(false); }
  }

  async function submitCode(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true); setError("");
    try {
      await verifyPortalCode(challengeId, code.trim());
      router.replace("/portal");
    } catch (reason) {
      setError(reason instanceof SubscriberPortalError ? reason.message : "The code could not be verified.");
    } finally { setBusy(false); }
  }

  return (
    <main className="relative flex min-h-screen items-center justify-center overflow-hidden bg-[#f3f6fb] px-4 py-12 text-slate-900">
      <div aria-hidden="true" className="pointer-events-none absolute -left-32 -top-36 size-[28rem] rounded-full bg-blue-200/50 blur-3xl" />
      <div aria-hidden="true" className="pointer-events-none absolute -bottom-48 -right-28 size-[32rem] rounded-full bg-cyan-100/70 blur-3xl" />
      <section className="relative grid w-full max-w-5xl overflow-hidden rounded-[2rem] border border-white/80 bg-white shadow-[0_30px_100px_-40px_rgba(15,35,70,.32)] md:grid-cols-[1.02fr_.98fr]">
        <div className="hidden flex-col justify-between bg-[#142440] p-12 text-white md:flex">
          <div>
            <div className="mb-12 flex items-center gap-3">
              <div className="grid size-11 place-items-center rounded-2xl bg-blue-500 text-xl font-black">R</div>
              <div><p className="font-bold tracking-tight">RADIUS Enterprise</p><p className="mt-1 text-[10px] font-bold tracking-[.22em] text-blue-200/70">SUBSCRIBER PORTAL</p></div>
            </div>
            <p className="mb-5 text-xs font-bold uppercase tracking-[.2em] text-blue-300">Your connection, in control</p>
            <h1 className="max-w-sm text-4xl font-semibold leading-[1.15] tracking-tight">Everything about your internet service, in one place.</h1>
            <p className="mt-6 max-w-sm text-sm leading-7 text-slate-300">View invoices, keep payment receipts close, and manage your account securely.</p>
          </div>
          <p className="text-xs text-slate-400">Secure access · Private documents · Available anywhere</p>
        </div>
        <div className="p-7 sm:p-12 lg:p-14">
          <div className="mb-10 flex items-center gap-3 md:hidden">
            <div className="grid size-10 place-items-center rounded-xl bg-blue-600 font-black text-white">R</div>
            <div><p className="font-bold">RADIUS Enterprise</p><p className="text-[10px] font-bold tracking-[.18em] text-slate-500">SUBSCRIBER PORTAL</p></div>
          </div>
          <div className="mb-8">
            <p className="mb-3 text-xs font-bold uppercase tracking-[.18em] text-blue-700">Welcome</p>
            <h2 className="text-3xl font-semibold tracking-tight">{step === "identity" ? "Sign in to your account" : "Check your inbox"}</h2>
            <p className="mt-3 text-sm leading-6 text-slate-500">{step === "identity" ? "Enter your provider workspace and subscriber username. We’ll send a one-time code to your verified contact." : "Enter the one-time code sent to your verified contact. The code expires after five minutes."}</p>
          </div>
          {step === "identity" ? (
            <form onSubmit={submitIdentity} className="space-y-5">
              <label className="block"><span className="mb-2 block text-sm font-semibold">Provider workspace</span><input required maxLength={63} autoComplete="organization" value={tenant} onChange={(e) => setTenant(e.target.value)} placeholder="e.g. my-internet-provider" className="h-12 w-full rounded-xl border border-slate-200 bg-slate-50 px-4 text-sm outline-none transition focus:border-blue-500 focus:bg-white focus:ring-4 focus:ring-blue-500/10" /></label>
              <label className="block"><span className="mb-2 block text-sm font-semibold">Subscriber username</span><input required maxLength={128} autoComplete="username" value={username} onChange={(e) => setUsername(e.target.value)} placeholder="Your subscriber ID or username" className="h-12 w-full rounded-xl border border-slate-200 bg-slate-50 px-4 text-sm outline-none transition focus:border-blue-500 focus:bg-white focus:ring-4 focus:ring-blue-500/10" /></label>
              <button disabled={busy} className="flex h-12 w-full items-center justify-center rounded-xl bg-blue-600 px-5 text-sm font-bold text-white shadow-lg shadow-blue-600/20 transition hover:bg-blue-700 disabled:cursor-wait disabled:opacity-60">{busy ? "Sending secure code…" : "Continue with one-time code"}<span className="ml-2" aria-hidden="true">→</span></button>
            </form>
          ) : (
            <form onSubmit={submitCode} className="space-y-5">
              <label className="block"><span className="mb-2 block text-sm font-semibold">One-time verification code</span><input required inputMode="numeric" autoComplete="one-time-code" maxLength={32} value={code} onChange={(e) => setCode(e.target.value)} placeholder="Enter your code" className="h-14 w-full rounded-xl border border-slate-200 bg-slate-50 px-4 text-center text-xl font-bold tracking-[.35em] outline-none transition focus:border-blue-500 focus:bg-white focus:ring-4 focus:ring-blue-500/10" /></label>
              <button disabled={busy} className="h-12 w-full rounded-xl bg-blue-600 px-5 text-sm font-bold text-white shadow-lg shadow-blue-600/20 transition hover:bg-blue-700 disabled:opacity-60">{busy ? "Verifying…" : "Verify and sign in"}</button>
              <button type="button" onClick={() => { setStep("identity"); setCode(""); setChallengeId(""); setError(""); }} className="w-full py-2 text-sm font-semibold text-slate-500 hover:text-blue-700">Use a different account</button>
            </form>
          )}
          {error && <p role="alert" className="mt-5 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-700">{error}</p>}
          <p className="mt-8 text-center text-xs leading-5 text-slate-400">Need help accessing your account? Contact your internet service provider.</p>
          <div className="mt-6 text-center"><Link href="/" className="text-xs font-semibold text-slate-400 hover:text-slate-700">← Back to operator console</Link></div>
        </div>
      </section>
    </main>
  );
}
