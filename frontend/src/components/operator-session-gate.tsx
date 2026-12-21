"use client";

import { useEffect, useState, type ReactNode } from "react";
import { useRouter } from "next/navigation";
import { Alert, Button, Card, Chip, Spinner } from "@heroui/react";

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
          <Spinner size="lg" aria-label="Checking operator session" />
          <p className="text-sm font-semibold text-base-content/65">Verifying secure operator session…</p>
        </div>
      </main>
    );
  }

  if (state === "unavailable") {
    return (
      <main className="grid min-h-screen place-items-center bg-base-200 p-6" data-theme="radiuslight">
        <Card className="w-full max-w-md border border-default-200 bg-surface shadow-xl">
          <Card.Content className="flex flex-col gap-4 p-6">
            <Chip color="warning" variant="soft">SERVICE UNAVAILABLE</Chip>
            <h1 className="text-xl font-bold">Unable to verify your session</h1>
            <p className="text-sm leading-6 text-default-500">
              The operator authentication service did not return a valid response. Your access has not been assumed.
            </p>
            <Alert status="warning">
              <Alert.Indicator />
              <Alert.Content>
                <Alert.Title>Access remains blocked</Alert.Title>
                <Alert.Description>Retry when the authentication service is available.</Alert.Description>
              </Alert.Content>
            </Alert>
            <Button className="mt-1 w-full" onPress={() => window.location.reload()}>
              Retry session check
            </Button>
          </Card.Content>
        </Card>
      </main>
    );
  }

  return <>{children}</>;
}
