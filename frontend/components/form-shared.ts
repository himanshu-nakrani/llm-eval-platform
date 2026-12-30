"use client";

import { useRouter } from "next/navigation";
import { useEffect } from "react";

import type { ActionState } from "@/lib/types";

export const initialActionState: ActionState = { status: "idle" };

export function useRefreshOnSuccess(state: ActionState): void {
  const router = useRouter();
  useEffect(() => {
    if (state.status === "success") {
      router.refresh();
    }
  }, [router, state]);
}
