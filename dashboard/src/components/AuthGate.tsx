"use client";

import { useRouter } from "next/navigation";
import { useEffect } from "react";
import { getApiKey } from "@/lib/api";

/**
 * Client-side auth gate. We don't ship a real session model for the
 * MVP — the user's ``tp_…`` API key lives in localStorage. This
 * component renders nothing; it just redirects to ``/login`` if the
 * key is missing.
 */
export function AuthGate({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  useEffect(() => {
    if (getApiKey() === null) {
      router.replace("/login");
    }
  }, [router]);
  return <>{children}</>;
}
