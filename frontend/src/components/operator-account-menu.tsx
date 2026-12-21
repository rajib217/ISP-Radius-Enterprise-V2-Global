"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";

type SessionInfo = {
  operator: { email: string; role: string };
  csrf_token: string;
};

export function OperatorAccountMenu() {
  const router = useRouter();
  const [session, setSession] = useState<SessionInfo | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    fetch("/operator/session", {
      credentials: "include",
      cache: "no-store",
      headers: { Accept: "application/json" },
      signal: controller.signal,
    }).then(async (response) => {
      if (!response.ok) return;
      const data = await response.json() as SessionInfo;
      if (!controller.signal.aborted) setSession(data);
    }).catch(() => {
      // The session gate owns the blocking authentication state.
    });
    return () => controller.abort();
  }, []);

  async function signOut() {
    if (!session?.csrf_token || busy) return;
    setBusy(true);
    setError("");
    try {
      const response = await fetch("/operator/logout", {
        method: "POST",
        credentials: "include",
        cache: "no-store",
        headers: {
          Accept: "application/json",
          "X-CSRF-Token": session.csrf_token,
        },
      });
      if (response.status !== 204) {
        setError(response.status === 403
          ? "Security check failed. Refresh the page and try again."
          : "Sign out could not be completed. Please retry.");
        setBusy(false);
        return;
      }
      router.replace("/login");
      router.refresh();
    } catch {
      setError("The authentication service could not be reached. Your session may still be active.");
      setBusy(false);
    }
  }

  return (
    <div className="flex items-center gap-2">
      {session && (
        <div className="hidden text-right sm:block">
          <div className="max-w-48 truncate text-[11px] font-bold">{session.operator.email}</div>
          <div className="mt-0.5 text-[9px] font-semibold uppercase tracking-wider text-base-content/45">{session.operator.role}</div>
        </div>
      )}
      <div className="dropdown dropdown-end">
        <button className="btn btn-ghost btn-circle btn-sm" type="button" aria-label="Operator account menu">
          <div className="avatar placeholder">
            <div className="w-9 rounded-full bg-secondary text-xs font-bold text-secondary-content ring-2 ring-base-200">OP</div>
          </div>
        </button>
        <ul className="menu dropdown-content z-30 mt-3 w-52 rounded-box border border-base-300 bg-base-100 p-2 shadow-xl">
          <li className="menu-title">Operator account</li>
          {session && <li><span className="pointer-events-none text-xs">{session.operator.email}</span></li>}
          <li>
            <button type="button" disabled={!session || busy} onClick={() => void signOut()}>
              {busy ? "Signing out…" : "Sign out"}
            </button>
          </li>
        </ul>
      </div>
      {error && <span className="max-w-48 text-[10px] leading-4 text-error" role="alert">{error}</span>}
    </div>
  );
}
