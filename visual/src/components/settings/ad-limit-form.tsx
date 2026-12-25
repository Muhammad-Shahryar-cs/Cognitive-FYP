"use client";

import { useActionState } from "react";

import { saveAdLimitAction, type AdLimitState } from "@/app/(app)/settings/actions";
import { Button } from "@/components/ui/button";

const initial: AdLimitState = { error: null, saved: false };
const field =
  "h-10 rounded-lg border bg-background px-3 text-sm outline-none focus-visible:border-brand focus-visible:ring-2 focus-visible:ring-brand/30";

export function AdLimitForm({ amount, currency }: { amount: number | null; currency: string | null }) {
  const [state, save, saving] = useActionState(saveAdLimitAction, initial);
  return (
    <form action={save} className="flex flex-col gap-3">
      <div className="flex flex-wrap items-end gap-3">
        <label className="flex flex-col gap-1.5 text-sm font-medium">
          Most to spend per day
          <input
            name="amount"
            inputMode="decimal"
            required
            placeholder="20"
            defaultValue={amount ?? ""}
            aria-describedby="ad-limit-status"
            className={`${field} w-40 tabular-nums`}
          />
        </label>
        <label className="flex flex-col gap-1.5 text-sm font-medium">
          Currency
          <input
            name="currency"
            required
            maxLength={3}
            placeholder="USD"
            defaultValue={currency ?? ""}
            autoCapitalize="characters"
            className={`${field} w-24 uppercase`}
          />
        </label>
        <Button type="submit" size="lg" disabled={saving}>
          {saving ? "Saving…" : "Save limit"}
        </Button>
      </div>
      <p id="ad-limit-status" role="status" className="text-sm">
        {state.error && <span className="text-danger-deep">{state.error}</span>}
        {state.saved && !saving && <span className="text-success-deep">Limit saved.</span>}
      </p>
    </form>
  );
}
