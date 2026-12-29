"use client";

import { useState, type FormEvent } from "react";
import { useRouter } from "next/navigation";
import { Alert, Button, Card, Chip, Input, ListBox, Select, Spinner } from "@heroui/react";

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
  switch (response.status) {
    case 400:
    case 422:
      return "Some sign-in information is invalid. Review the fields and try again.";
    case 401:
      return "The sign-in details or verification code were not accepted.";
    case 403:
      return "Additional security verification is required or this sign-in is not permitted.";
    case 409:
      return "The sign-in request conflicts with the current account state. Restart sign-in.";
    case 429:
      return "Too many attempts. Please wait before trying again.";
    case 503:
      return "The authentication service is temporarily unavailable. Please try again later.";
    default:
      return "We could not complete sign-in. Check your details and try again.";
  }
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

      <Card className="rounded-2xl border border-default-200 bg-surface shadow-2xl shadow-slate-950/10">
        <Card.Content className="flex flex-col p-6 sm:p-8">
          <div className="mb-2">
            <Chip color="accent" variant="soft" size="sm">SECURE ACCESS</Chip>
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
            <Alert className="mt-2" status="danger" role="alert">
              <Alert.Indicator />
              <Alert.Content><Alert.Description>{error}</Alert.Description></Alert.Content>
            </Alert>
          )}

          {!mfa ? (
            <form className="mt-4 space-y-4" onSubmit={submitPassword}>
              <label className="flex w-full flex-col gap-2">
                <span className="text-xs font-bold">Work email</span>
                <Input className="w-full" autoComplete="username" type="email" required maxLength={254} value={email} onChange={(event) => setEmail(event.target.value)} placeholder="operator@isp.example" />
              </label>
              <label className="flex w-full flex-col gap-2">
                <span className="text-xs font-bold">Password</span>
                <Input className="w-full" autoComplete="current-password" type="password" required maxLength={1024} value={password} onChange={(event) => setPassword(event.target.value)} placeholder="Enter your password" />
              </label>
              {tenants.length > 0 && (
                <Select className="w-full" variant="secondary" placeholder="Select a workspace" value={tenantId || null} onChange={(value) => setTenantId(typeof value === "string" ? value : "")} isRequired>
                  <Select.Trigger className="min-h-11 rounded-lg border border-default-300 bg-surface px-3">
                    <Select.Value />
                    <Select.Indicator />
                  </Select.Trigger>
                  <Select.Popover>
                    <ListBox>
                      {tenants.map((tenant) => <ListBox.Item key={tenant.tenant_id} id={tenant.tenant_id} textValue={`${tenant.tenant_id} ${tenant.role}`}>
                        {tenant.tenant_id} · {tenant.role}
                      </ListBox.Item>)}
                    </ListBox>
                  </Select.Popover>
                </Select>
              )}
              <Button className="mt-2 w-full" size="lg" isDisabled={busy} type="submit">
                {busy ? <Spinner size="sm" /> : null}
                Sign in securely
              </Button>
            </form>
          ) : (
            <div className="mt-5 space-y-4">
              {mfa.method === "webauthn" ? (
                <Button className="w-full" size="lg" isDisabled={busy} onPress={() => void submitPasskey()} type="button">
                  {busy ? <Spinner size="sm" /> : <span aria-hidden="true">⌘</span>}
                  Continue with passkey
                </Button>
              ) : (
                <form onSubmit={(event) => { event.preventDefault(); if (mfa.challenge) void submitTotp(mfa.challenge, recoveryMode); }} className="space-y-4">
                  <label className="flex flex-col gap-2">
                    <span className="text-xs font-bold">{recoveryMode ? "Recovery code" : "Authenticator code"}</span>
                    <Input className="w-full text-center font-mono text-lg tracking-[.25em]" autoComplete="one-time-code" inputMode={recoveryMode ? "text" : "numeric"} required maxLength={recoveryMode ? 64 : 16} value={code} onChange={(event) => setCode(event.target.value)} placeholder={recoveryMode ? "Enter recovery code" : "000000"} />
                  </label>
                  <Button className="w-full" size="lg" isDisabled={busy} type="submit">
                    {busy ? <Spinner size="sm" /> : null}
                    Verify and continue
                  </Button>
                </form>
              )}

              <div className="flex flex-wrap justify-center gap-x-4 gap-y-2 text-xs">
                {mfa.method === "webauthn" && mfa.totp_fallback && (
                  <Button size="sm" variant="tertiary" onPress={() => switchToFallback("totp")}>Use authenticator app</Button>
                )}
                {mfa.recovery_fallback && (
                  <Button size="sm" variant="tertiary" onPress={() => switchToFallback("recovery")}>Use recovery code</Button>
                )}
                <Button size="sm" variant="tertiary" onPress={() => { setMfa(null); setCode(""); setRecoveryMode(false); setError(""); }}>Back to sign in</Button>
              </div>
              <p className="text-center text-[10px] leading-5 text-base-content/45">Verification challenges expire after five minutes and cannot be reused.</p>
            </div>
          )}

          <div className="my-4 flex items-center gap-3 text-[9px] font-bold tracking-wider text-default-400"><span className="h-px flex-1 bg-default-200" />PROTECTED OPERATOR ACCESS<span className="h-px flex-1 bg-default-200" /></div>
          <div className="flex items-center justify-center gap-2 text-[10px] text-base-content/45">
            <span aria-hidden="true">▣</span> Secure session · MFA protected · Backend authorized
          </div>
        </Card.Content>
      </Card>
      <p className="mt-5 text-center text-[10px] leading-5 text-base-content/40">
        Access is monitored and audited. Never share your password, authenticator code or recovery codes.
      </p>
    </div>
  );
}
