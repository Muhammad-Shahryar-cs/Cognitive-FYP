"use client";

import { useState, useTransition } from "react";

import { approvePlanAction, rejectPlanAction, type FormState } from "@/app/(app)/command/actions";
import { AdsApprovalDetails } from "@/components/command/ads-approval-details";
import { CalendarApprovalDetails } from "@/components/command/calendar-approval-details";
import { CrmApprovalDetails } from "@/components/command/crm-approval-details";
import { EmailApprovalDetails } from "@/components/command/email-approval-details";
import { NotionApprovalDetails } from "@/components/command/notion-approval-details";
import { SheetApprovalDetails } from "@/components/command/sheet-approval-details";
import { SocialApprovalDetails } from "@/components/command/social-approval-details";
import { Button } from "@/components/ui/button";
import type {
  AdsActionType,
  AdsPayload,
  CalendarActionType,
  CalendarPayload,
  CrmActionType,
  CrmPayload,
  EmailActionType,
  EmailPayload,
  LinkedInPayload,
  NotionActionType,
  NotionPayload,
  SheetActionType,
  SheetPayload,
  SocialActionType,
  SocialPayload,
  WorkflowRun,
  WorkflowStep,
} from "@/lib/command";

const APP_LABEL: Record<string, string> = {
  googlecalendar: "Google Calendar",
  googlesheets: "Google Sheets",
  gmail: "Gmail",
  notion: "Notion",
  hubspot: "HubSpot",
  salesforce: "Salesforce",
  zoho: "Zoho CRM",
  linkedin: "LinkedIn",
  facebook: "Facebook",
  instagram: "Instagram",
  metaads: "Meta Ads",
};

function StepDetails({ step }: { step: WorkflowStep }) {
  const type = step.action_type ?? "";
  if (type.startsWith("calendar.")) {
    return (
      <CalendarApprovalDetails
        actionType={type as CalendarActionType}
        payload={step.payload as unknown as CalendarPayload}
      />
    );
  }
  if (type.startsWith("sheets.")) {
    return (
      <SheetApprovalDetails
        actionType={type as SheetActionType}
        payload={step.payload as unknown as SheetPayload}
      />
    );
  }
  if (type.startsWith("gmail.")) {
    return (
      <EmailApprovalDetails
        actionType={type as EmailActionType}
        payload={step.payload as unknown as EmailPayload}
      />
    );
  }
  if (type.startsWith("crm.")) {
    return (
      <CrmApprovalDetails actionType={type as CrmActionType} payload={step.payload as unknown as CrmPayload} />
    );
  }
  if (type.startsWith("notion.")) {
    return (
      <NotionApprovalDetails
        actionType={type as NotionActionType}
        payload={step.payload as unknown as NotionPayload}
      />
    );
  }
  if (type.startsWith("facebook.") || type.startsWith("instagram.")) {
    return (
      <SocialApprovalDetails
        actionType={type as SocialActionType}
        payload={step.payload as unknown as SocialPayload}
      />
    );
  }
  if (type.startsWith("meta_ads.")) {
    return (
      <AdsApprovalDetails
        actionType={type as AdsActionType}
        payload={step.payload as unknown as AdsPayload}
      />
    );
  }
  if (type === "linkedin.publish_post") {
    return (
      <blockquote className="max-h-96 overflow-y-auto rounded-xl border border-dashed bg-background p-4 text-[15px] leading-relaxed whitespace-pre-wrap">
        {(step.payload as unknown as LinkedInPayload).commentary}
      </blockquote>
    );
  }
  // Apps without a dedicated view still show the exact payload that will be sent.
  return (
    <pre className="max-h-64 overflow-auto rounded-lg border bg-background p-3 text-xs whitespace-pre-wrap">
      {JSON.stringify(step.payload, null, 2)}
    </pre>
  );
}

/** Consent screen for the Manager's whole plan. Approving runs every step once, in order. */
export function PlanCard({ run }: { run: WorkflowRun }) {
  const [error, setError] = useState<string | null>(null);
  const [pending, startTransition] = useTransition();
  const gate = run.approved_gate + 1;
  const act = (fn: () => Promise<FormState>) =>
    startTransition(async () => setError((await fn()).error));

  return (
    <section
      aria-label="Plan waiting for approval"
      className="relative flex flex-col gap-4 overflow-hidden rounded-2xl border bg-card p-5 shadow-[0_24px_60px_-34px_rgba(32,53,45,0.45)] before:absolute before:inset-x-0 before:top-0 before:h-1 before:bg-warning sm:p-6"
    >
      <header className="flex flex-col gap-2">
        <span className="inline-flex w-fit items-center gap-1.5 rounded-full bg-warning-wash px-2.5 py-0.5 text-xs font-medium text-warning-deep">
          <span className="size-1.5 rounded-full bg-warning" aria-hidden />
          Waiting for your approval
        </span>
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <h2 className="heading text-xl">
            {run.steps.length === 1 ? "Approve this change?" : `Approve these ${run.steps.length} changes?`}
          </h2>
          <span className="text-xs text-muted-foreground">
            Fingerprint{" "}
            <code className="rounded bg-muted px-1 py-0.5 font-mono" title={run.plan_hash}>
              {run.plan_hash.slice(0, 12)}
            </code>
          </span>
        </div>
        <p className="text-sm text-muted-foreground">
          Approving runs exactly these steps once, in this order. If any app or value changes
          first, nothing runs and I&apos;ll ask again.
        </p>
      </header>

      <ol className="flex flex-col gap-4">
        {run.steps.map((step, i) => (
          <li key={step.key} className="flex flex-col gap-2">
            <p className="text-sm font-medium">
              {i + 1}. {APP_LABEL[step.toolkit_slug ?? ""] ?? step.toolkit_slug}
              {step.depends_on.length > 0 && (
                <span className="font-normal text-muted-foreground">
                  {" "}
                  · after step{" "}
                  {step.depends_on
                    .map((key) => run.steps.findIndex((s) => s.key === key) + 1)
                    .join(", ")}
                </span>
              )}
            </p>
            <StepDetails step={step} />
          </li>
        ))}
      </ol>

      <div className="flex flex-wrap gap-2 border-t pt-4">
        <Button size="lg" disabled={pending} onClick={() => act(() => approvePlanAction(run.id, run.plan_hash, gate))}>
          {pending ? "Working…" : "Approve all and run"}
        </Button>
        <Button
          size="lg"
          variant="ghost"
          disabled={pending}
          className="text-muted-foreground hover:text-danger-deep"
          onClick={() => act(() => rejectPlanAction(run.id))}
        >
          Reject
        </Button>
      </div>

      {error && (
        <p role="alert" className="rounded-lg bg-danger-wash px-3 py-2 text-sm text-danger-deep">
          {error}
        </p>
      )}
    </section>
  );
}
