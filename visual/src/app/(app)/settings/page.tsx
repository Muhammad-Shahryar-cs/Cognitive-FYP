import type { Metadata } from "next";
import { Suspense } from "react";

import { AdLimitForm } from "@/components/settings/ad-limit-form";
import { requireOnboarded } from "@/lib/onboarding";
import { getAdLimit } from "@/lib/settings";

export const metadata: Metadata = { title: "Settings · Cognitive Mesh" };

async function AdLimit() {
  const limit = await getAdLimit();
  return (
    <>
      {limit.amount === null && (
        <p className="rounded-xl bg-warning-wash px-4 py-3 text-sm text-warning-deep">
          No limit is set, so your team can&apos;t run any campaign yet.
        </p>
      )}
      <AdLimitForm amount={limit.amount} currency={limit.currency} />
    </>
  );
}

export default async function SettingsPage() {
  await requireOnboarded();
  return (
    <main className="mx-auto flex w-full max-w-3xl flex-col gap-8 px-4 py-8 sm:px-8 lg:py-12">
      <h1 className="heading text-[clamp(2rem,4vw,2.8rem)]">Settings</h1>
      <section
        aria-labelledby="ad-spending"
        className="flex flex-col gap-4 rounded-2xl border bg-card p-5 sm:p-6"
      >
        <div className="flex flex-col gap-1">
          <h2 id="ad-spending" className="text-lg font-semibold tracking-tight">
            Ad spending
          </h2>
          <p className="max-w-prose text-sm text-muted-foreground">
            The daily budgets of all active campaigns in an ad account can&apos;t add up to more
            than this. Your team can&apos;t change it. Use the currency of your Meta ad account.
          </p>
        </div>
        <Suspense fallback={<div className="h-16 animate-pulse rounded-lg bg-muted" aria-busy />}>
          <AdLimit />
        </Suspense>
        <p className="max-w-prose text-xs text-muted-foreground">
          Changes you make yourself in Meta Ads Manager aren&apos;t limited. Campaigns with a total
          budget instead of a daily one aren&apos;t counted.
        </p>
      </section>
    </main>
  );
}
