"use client";

import { useState, type FormEvent } from "react";
import { useRouter } from "next/navigation";

type TenantChoice = { tenant_id: string; role: string };
type LoginResult = {
  mfa_required?: boolean;
  method?: "webauthn" | "totp" | "recovery";
  challenge?: string;
  publicKey?: PublicKeyCredentialRequestOptionsJSON;
  totp_fallback?: { method: "totp"; challenge: string };
  recovery_fallback?: { method: "recovery"; challenge: string };
};
type PublicKeyCredentialRequestOptionsJSON = Omit<PublicKeyCredentialRequestOptions, "challenge" | "allowCredentials"> & {
  challenge: string;
  allowCredentials?: Array<Omit<PublicKeyCredentialDescriptor, "id"> & { id: string }>;
};

function decodeBase64Url(value: string): ArrayBuffer {
  const normalized = value.replace(/-/g, "+").replace(/_/g, "/");
  const binary = atob(normalized.padEnd(Math.ceil(normalized.length / 4) * 4, "="));
  const bytes = Uint8Array.from(binary, (character) => character.charCodeAt(0));
  return bytes.buffer;
}

function encodeBase64Url(value: ArrayBuffer): string {
  const bytes = new Uint8Array(value);
  let binary = "";
  bytes.forEach((byte) => { binary += String.fromCharCode(byte); });
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/g, "");
}

async function readError(response: Response): Promise<string> {
  try {
    const body = await response.json() as { detail?: unknown };
    if (typeof body.detail === "string") return body.detail;
    if (body.detail && typeof body.detail === "object" && "message" in body.detail) {
      const message = (body.detail as { message?: unknown }).message;
      if (typeof message === "string") return message;
    }
  } catch { /* Use the safe generic message below. */ }
  return response.status === 429
    ? "Too many attempts. Please wait before trying again."
    : "We could not complete sign-in. Check your details and try again.";
}

async function postJson<T>(path: string, payload: unknown): Promise<{ response: Response; data: T | null }> {
  const response = await fetch(path, {
    method: "POST",
    credentials: "include",
    cache: "no-store",
    headers: { "Content-Type": "application/json", Accept: "application/json" },
    body: JSON.stringify(payload),
  });
  const data = response.status === 204 ? null : await response.json().catch(() => null) as T | null;
  return { response, data };
}

export function LoginForm() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [tenantId, setTenantId] = useState("");
  const [tenants, setTenants] = useState<TenantChoice[]>([]);
  const [mfa, setMfa] = useState<LoginResult | null>(null);
  const [code, setCode] = useState("");
  const [recoveryMode, setRecoveryMode] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function finishLogin() {
    const response = await fetch("/operator/session", {
      credentials: "include",
      cache: "no-store",
      headers: { Accept: "application/json" },
    });
    if (!response.ok) throw new Error("Authentication completed but the operator session could not be verified.");
    router.replace("/");
    router.refresh();
  }

  async function submitPassword(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError("");
    setBusy(true);
    try {
      const payload: Record<string, string> = { email: email.trim(), password };
      if (tenantId) payload.tenant_id = tenantId;
      const { response, data } = await postJson<LoginResult & { detail?: { tenants?: TenantChoice[] } }>(
        "/operator/login",
        payload,
      );

      if (response.status === 409 && data?.detail && typeof data.detail === "object" && "tenants" in data.detail) {
        const choices = data.detail.tenants;
        if (Array.isArray(choices) && choices.length > 0) {
          setTenants(choices);
          setError("This account belongs to multiple workspaces. Select the workspace you want to enter.");
          return;
        }
      }
      if (!response.ok) throw new Error(await readError(response));
      if (data?.mfa_required) {
        setMfa(data);
        return;
      }
      await finishLogin();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Unable to sign in.");
    } finally {
      setBusy(false);
    }
  }

  async function submitTotp(challenge: string, recovery: boolean) {
    setError("");
    setBusy(true);
    try {
      const endpoint = recovery ? "/operator/login/recovery/verify" : "/operator/login/totp/verify";
      const { response } = await postJson(endpoint, { challenge, code: code.trim() });
      if (!response.ok) throw new Error(await readError(response));
      await finishLogin();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "MFA verification failed.");
    } finally {
      setBusy(false);
    }
  }

  async function submitPasskey() {
    if (!mfa?.publicKey || !mfa.challenge) return;
    if (!("credentials" in navigator) || !("PublicKeyCredential" in window)) {
      setError("Passkeys are not supported by this browser. Use your authenticator or recovery code.");
      return;
    }
    setError("");
    setBusy(true);
    try {
      const options = mfa.publicKey;
      const publicKey: PublicKeyCredentialRequestOptions = {
        ...options,
        challenge: decodeBase64Url(options.challenge),
        allowCredentials: options.allowCredentials?.map((item) => ({
          ...item,
          id: decodeBase64Url(item.id),
        })),
      };
      const credential = await navigator.credentials.get({ publicKey }) as PublicKeyCredential | null;
      if (!credential) throw new Error("Passkey verification was cancelled.");
      const assertion = credential.response as AuthenticatorAssertionResponse;
      const credentialPayload = {
        id: credential.id,
        rawId: encodeBase64Url(credential.rawId),
        type: credential.type,
        response: {
          clientDataJSON: encodeBase64Url(assertion.clientDataJSON),
          authenticatorData: encodeBase64Url(assertion.authenticatorData),
          signature: encodeBase64Url(assertion.signature),
          userHandle: assertion.userHandle ? encodeBase64Url(assertion.userHandle) : null,
        },
        clientExtensionResults: credential.getClientExtensionResults(),
      };
      const { response } = await postJson("/operator/login/webauthn/verify", {
        challenge: mfa.challenge,
        credential: credentialPayload,
      });
      if (!response.ok) throw new Error(await readError(response));
      await finishLogin();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Passkey verification failed.");
    } finally {
      setBusy(false);
    }
  }

  function switchToFallback(kind: "totp" | "recovery") {
    if (!mfa) return;
    const fallback = kind === "totp" ? mfa.totp_fallback : mfa.recovery_fallback;
    if (!fallback) return;
    setMfa({ mfa_required: true, method: kind, challenge: fallback.challenge });
    setRecoveryMode(kind === "recovery");
    setCode("");
    setError("");
  }

  return (
    <div className="relative z-10 w-full max-w-[440px]">
      <div className="mb-7 flex items-center gap-3">
        <div className="grid size-12 place-items-center rounded-2xl bg-primary text-xl font-black text-primary-content shadow-lg shadow-blue-950/20">R</div>
        <div>
          <div className="text-base font-extrabold tracking-tight text-base-content">RADIUS Enterprise</div>
          <div className="mt-1 text-[9px] font-extrabold tracking-[.2em] text-base-content/45">GLOBAL OPERATOR CONSOLE</div>
        </div>
      </div>

      <section className="card border border-base-300/80 bg-base-100 shadow-2xl shadow-slate-950/10">
        <div className="card-body p-6 sm:p-8">
          <div className="mb-2">
            <div className="badge badge-primary badge-outline text-[9px] font-bold tracking-wider">SECURE ACCESS</div>
            <h1 className="mt-4 text-2xl font-extrabold tracking-tight">
              {mfa ? "Verify it’s you" : "Welcome back"}
            </h1>
            <p className="mt-2 text-sm leading-6 text-base-content/55">
              {mfa?.method === "webauthn"
                ? "Use your registered passkey to securely access your workspace."
                : mfa
                  ? recoveryMode ? "Enter one unused recovery code." : "Enter the current code from your authenticator app."
                  : "Sign in to manage subscriber access and network operations."}
            </p>
          </div>

          {error && (
            <div className="alert alert-error mt-2 items-start text-xs" role="alert">
              <span aria-hidden="true">!</span><span>{error}</span>
            </div>
          )}

          {!mfa ? (
            <form className="mt-4 space-y-4" onSubmit={submitPassword}>
              <label className="form-control w-full gap-2">
                <span className="label-text text-xs font-bold">Work email</span>
                <input className="input input-bordered w-full bg-base-100" autoComplete="username" type="email" required maxLength={254} value={email} onChange={(event) => setEmail(event.target.value)} placeholder="operator@isp.example" />
              </label>
              <label className="form-control w-full gap-2">
                <span className="label-text text-xs font-bold">Password</span>
                <input className="input input-bordered w-full bg-base-100" autoComplete="current-password" type="password" required maxLength={1024} value={password} onChange={(event) => setPassword(event.target.value)} placeholder="Enter your password" />
              </label>
              {tenants.length > 0 && (
                <label className="form-control w-full gap-2">
                  <span className="label-text text-xs font-bold">Workspace</span>
                  <select className="select select-bordered w-full bg-base-100" required value={tenantId} onChange={(event) => setTenantId(event.target.value)}>
                    <option value="">Select a workspace</option>
                    {tenants.map((tenant) => <option key={tenant.tenant_id} value={tenant.tenant_id}>{tenant.tenant_id} · {tenant.role}</option>)}
                  </select>
                </label>
              )}
              <button className="btn btn-primary mt-2 w-full" disabled={busy} type="submit">
                {busy ? <span className="loading loading-spinner loading-sm" /> : null}
                Sign in securely
              </button>
            </form>
          ) : (
            <div className="mt-5 space-y-4">
              {mfa.method === "webauthn" ? (
                <button className="btn btn-primary w-full" disabled={busy} onClick={() => void submitPasskey()} type="button">
                  {busy ? <span className="loading loading-spinner loading-sm" /> : <span aria-hidden="true">⌘</span>}
                  Continue with passkey
                </button>
              ) : (
                <form onSubmit={(event) => { event.preventDefault(); if (mfa.challenge) void submitTotp(mfa.challenge, recoveryMode); }} className="space-y-4">
                  <label className="form-control gap-2">
                    <span className="label-text text-xs font-bold">{recoveryMode ? "Recovery code" : "Authenticator code"}</span>
                    <input className="input input-bordered w-full bg-base-100 text-center font-mono text-lg tracking-[.25em]" autoComplete="one-time-code" inputMode={recoveryMode ? "text" : "numeric"} required maxLength={recoveryMode ? 64 : 16} value={code} onChange={(event) => setCode(event.target.value)} placeholder={recoveryMode ? "Enter recovery code" : "000000"} />
                  </label>
                  <button className="btn btn-primary w-full" disabled={busy} type="submit">
                    {busy ? <span className="loading loading-spinner loading-sm" /> : null}
                    Verify and continue
                  </button>
                </form>
              )}

              <div className="flex flex-wrap justify-center gap-x-4 gap-y-2 text-xs">
                {mfa.method === "webauthn" && mfa.totp_fallback && (
                  <button className="link link-hover text-primary" type="button" onClick={() => switchToFallback("totp")}>Use authenticator app</button>
                )}
                {mfa.recovery_fallback && (
                  <button className="link link-hover text-primary" type="button" onClick={() => switchToFallback("recovery")}>Use recovery code</button>
                )}
                <button className="link link-hover text-base-content/60" type="button" onClick={() => { setMfa(null); setCode(""); setRecoveryMode(false); setError(""); }}>Back to sign in</button>
              </div>
              <p className="text-center text-[10px] leading-5 text-base-content/45">Verification challenges expire after five minutes and cannot be reused.</p>
            </div>
          )}

          <div className="divider my-4 text-[9px] font-bold tracking-wider text-base-content/35">PROTECTED OPERATOR ACCESS</div>
          <div className="flex items-center justify-center gap-2 text-[10px] text-base-content/45">
            <span aria-hidden="true">▣</span> Secure session · MFA protected · Backend authorized
          </div>
        </div>
      </section>
      <p className="mt-5 text-center text-[10px] leading-5 text-base-content/40">
        Access is monitored and audited. Never share your password, authenticator code or recovery codes.
      </p>
    </div>
  );
}
