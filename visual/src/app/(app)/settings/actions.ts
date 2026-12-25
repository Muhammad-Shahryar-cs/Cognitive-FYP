"use server";

import { refresh } from "next/cache";

import { ApiError, backendFetch } from "@/lib/api";
import type { AdLimit } from "@/lib/settings";

export type AdLimitState = { error: string | null; saved: boolean };

export async function saveAdLimitAction(
  _previous: AdLimitState,
  form: FormData,
): Promise<AdLimitState> {
  const amount = String(form.get("amount") ?? "").trim();
  const currency = String(form.get("currency") ?? "").trim().toUpperCase();
  if (!/^\d{1,7}(\.\d{1,2})?$/.test(amount) || Number(amount) <= 0 || Number(amount) > 1_000_000) {
    return { error: "Enter an amount such as 20 or 20.50, up to 1,000,000.", saved: false };
  }
  if (!/^[A-Z]{3}$/.test(currency)) {
    return { error: "Enter the three-letter currency of your ad account, such as USD.", saved: false };
  }
  try {
    await backendFetch<AdLimit>("/workspace/ad-limit", {
      method: "PUT",
      body: JSON.stringify({ amount, currency }),
    });
  } catch (e) {
    return {
      error: e instanceof ApiError ? e.message : "Something went wrong. Please try again.",
      saved: false,
    };
  }
  refresh();
  return { error: null, saved: true };
}
