"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { Button, Chip, Dropdown, Label } from "@heroui/react";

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
    <div className="flex items-center gap-3">
      {session && (
        <div className="hidden text-right sm:block">
          <div className="max-w-48 truncate text-xs font-semibold text-default-900">{session.operator.email}</div>
          <div className="mt-1">
            <Chip size="sm" color="success" variant="soft" className="capitalize">{session.operator.role}</Chip>
          </div>
        </div>
      )}
      <Dropdown>
        <Button aria-label="Operator account menu" variant="secondary" size="sm" className="min-w-10 rounded-full px-2">
          <span className="grid size-8 place-items-center rounded-full bg-primary text-xs font-bold text-white">OP</span>
        </Button>
        <Dropdown.Popover placement="bottom end">
          <Dropdown.Menu
            aria-label="Operator account actions"
            onAction={(key) => {
              if (key === "sign-out") void signOut();
            }}
          >
            <Dropdown.Section>
              <Dropdown.Item id="account" textValue="Operator account" isDisabled>
                <Label>Operator account</Label>
              </Dropdown.Item>
              {session && (
                <Dropdown.Item id="identity" textValue={session.operator.email} isDisabled>
                  <Label>{session.operator.email}</Label>
                </Dropdown.Item>
              )}
            </Dropdown.Section>
            <Dropdown.Item id="sign-out" textValue="Sign out" isDisabled={!session || busy} variant="danger">
              <Label>{busy ? "Signing out…" : "Sign out"}</Label>
            </Dropdown.Item>
          </Dropdown.Menu>
        </Dropdown.Popover>
      </Dropdown>
      {error && <span className="max-w-48 text-[10px] leading-4 text-danger" role="alert">{error}</span>}
    </div>
  );
}
