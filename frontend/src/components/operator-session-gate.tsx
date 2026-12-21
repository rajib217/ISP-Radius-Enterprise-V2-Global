"use client";

import { useEffect, useState, type ReactNode } from "react";
import { useRouter } from "next/navigation";

type GateState = "checking" | "ready" | "unavailable";

export function OperatorSessionGate({ children }: { children: ReactNode }) {
  const router = useRouter();
  const [state, setState] = useState<GateState>("checking");

  useEffect(() => {
    const controller = new AbortController();

    async function verifySession() {
      try {
        const response = await fetch("/operator/session", {
          method: "GET",
          credentials: "include",
          cache: "no-store",
          headers: { Accept: "application/json" },
          signal: controller.signal,
        });

        if (response.status === 401) {
          router.replace("/login");
          return;
        }
        if (!response.ok) {
          setState("unavailable");
          return;
        }
        setState("ready");
      } catch {
        if (!controller.signal.aborted) setState("unavailable");
      }
    }

    void verifySession();
    return () => controller.abort();
  }, [router]);

  if (state === "checking") {
    return (
      <main className="grid min-h-screen place-items-center bg-base-200 p-6" data-theme="radiuslight">
        <div className="flex flex-col items-center gap-3 text-center">
          <span className="loading loading-spinner loading-lg text-primary" aria-label="Checking operator session" />
          <p className="text-sm font-semibold text-base-content/65">Verifying secure operator session…</p>
        </div>
      </main>
    );
  }

  if (state === "unavailable") {
    return (
      <main className="grid min-h-screen place-items-center bg-base-200 p-6" data-theme="radiuslight">
        <section className="card w-full max-w-md border border-base-300 bg-base-100 shadow-xl">
          <div className="card-body">
            <div className="badge badge-warning badge-outline">SERVICE UNAVAILABLE</div>
            <h1 className="card-title mt-2">Unable to verify your session</h1>
            <p className="text-sm leading-6 text-base-content/65">
              The operator authentication service did not return a valid response. Your access has not been assumed.
            </p>
            <button className="btn btn-primary mt-3" onClick={() => window.location.reload()} type="button">
              Retry session check
            </button>
          </div>
        </section>
      </main>
    );
  }

  return <>{children}</>;
}
