"use client";

import { Check, ChevronRight, CornerDownRight, Loader2, Square } from "lucide-react";
import { AnimatePresence, motion, useReducedMotion } from "motion/react";
import { useRouter } from "next/navigation";
import { useEffect, useReducer, useRef, useState, useTransition } from "react";

import { cancelTaskAction } from "@/app/(app)/command/actions";
import { LogoMark } from "@/components/brand/logo";
import { WORKING, type Activity, type ActivityStep } from "@/lib/activity-types";
import { cn } from "@/lib/utils";

const POLL_MS = 1200;
const SLOW_POLL_MS = 4000; // after a failed poll, back off

/** Each agent gets one steady colour, so the user can follow who is working. */
const AGENT_TONE: Record<string, string> = {
  Manager: "bg-indigo-wash text-indigo-deep",
  Inbox: "bg-coral-wash text-[#b23a1f]",
  Calendar: "bg-mint-wash text-emerald-700",
  Sheets: "bg-mint-wash text-emerald-800",
  CRM: "bg-amber-wash text-amber-700",
  Notion: "bg-muted text-ink",
  Writer: "bg-indigo-wash text-indigo",
  Publisher: "bg-amber-wash text-amber-800",
};
const tone = (agent: string) => AGENT_TONE[agent] ?? "bg-muted text-muted-foreground";

// ---------- state ----------
type State = { activity: Activity; failures: number };
type Action = { type: "loaded"; activity: Activity } | { type: "failed" };

function reducer(state: State, action: Action): State {
  if (action.type === "failed") return { ...state, failures: state.failures + 1 };
  return { activity: action.activity, failures: 0 };
}

function useLiveActivity(initial: Activity): State {
  const [state, dispatch] = useReducer(reducer, { activity: initial, failures: 0 });
  const router = useRouter();
  const working = WORKING.has(state.activity.status);
  const wasWorking = useRef(working);
  const failures = useRef(0);
  useEffect(() => {
    failures.current = state.failures;
  }, [state.failures]);
  const stepCount = state.activity.steps.length;
  const seenSteps = useRef(stepCount);

  // Poll while the team works; pause while the tab is hidden.
  useEffect(() => {
    if (!working) return;
    let timer: ReturnType<typeof setTimeout>;
    let controller: AbortController | null = null;
    let stopped = false;

    const poll = async (): Promise<void> => {
      if (stopped) return;
      if (document.visibilityState === "visible") {
        controller = new AbortController();
        try {
          const res = await fetch(`/api/tasks/${initial.task_id}/activity`, {
            cache: "no-store",
            signal: controller.signal,
          });
          if (!res.ok) throw new Error(String(res.status));
          dispatch({ type: "loaded", activity: (await res.json()) as Activity });
        } catch (e) {
          if ((e as Error).name === "AbortError") return;
          dispatch({ type: "failed" });
        }
      }
      timer = setTimeout(poll, failures.current > 2 ? SLOW_POLL_MS : POLL_MS);
    };
    timer = setTimeout(poll, POLL_MS);
    return () => {
      stopped = true;
      clearTimeout(timer);
      controller?.abort();
    };
  }, [working, initial.task_id]);

  // When the work ends, reload the page data once: the reply, plan card or approval appears.
  useEffect(() => {
    if (wasWorking.current && !working) router.refresh();
    wasWorking.current = working;
  }, [working, router]);

  // A new step can bring new page data (a draft, a published post): refresh, at most per step.
  useEffect(() => {
    if (working && stepCount > seenSteps.current) router.refresh();
    seenSteps.current = stepCount;
  }, [stepCount, working, router]);

  // A fresh server render (e.g. after sending a reply) wins over stale local state.
  useEffect(() => {
    dispatch({ type: "loaded", activity: initial });
  }, [initial]);

  return state;
}

/** The API sends UTC times without a zone marker; read them as UTC, not local time. */
function utc(iso: string): number {
  return new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? iso : `${iso}Z`).getTime();
}

function formatSeconds(ms: number): string {
  const seconds = Math.max(0, Math.round(ms / 1000));
  return seconds < 60 ? `${seconds}s` : `${Math.floor(seconds / 60)}m ${seconds % 60}s`;
}

/** Elapsed time: ticks every second while running (client clock only, so no hydration
 * mismatch); a finished task shows its fixed duration. */
function useElapsed(from: string, to: string | null, running: boolean): string {
  const [now, setNow] = useState<number | null>(null);
  useEffect(() => {
    if (!running) return;
    const tick = () => setNow(Date.now());
    const first = setTimeout(tick, 0);
    const id = setInterval(tick, 1000);
    return () => {
      clearTimeout(first);
      clearInterval(id);
    };
  }, [running]);
  const start = utc(from);
  if (!running) return to ? formatSeconds(utc(to) - start) : "";
  return now === null ? "" : formatSeconds(now - start);
}

// ---------- view ----------
function StepRow({ step, current }: { step: ActivityStep; current: boolean }) {
  const reduce = useReducedMotion();
  return (
    <motion.li
      initial={reduce ? false : { opacity: 0, y: 4 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.2 }}
      className="flex items-start gap-2.5 text-[13px] leading-snug"
    >
      <span className="mt-0.5 flex size-4 shrink-0 items-center justify-center" aria-hidden>
        {current ? (
          <Loader2 className="size-3.5 animate-spin text-indigo" />
        ) : step.kind === "handoff" ? (
          <CornerDownRight className="size-3.5 text-muted-foreground" />
        ) : (
          <Check className="size-3.5 text-emerald-600" />
        )}
      </span>
      <span className={cn("rounded-md px-1.5 py-px text-[11px] font-medium", tone(step.agent))}>
        {step.agent}
      </span>
      <span className={cn("min-w-0", current ? "text-foreground" : "text-muted-foreground")}>
        {step.kind === "handoff" && step.source ? (
          <span className="text-muted-foreground">from {step.source}: </span>
        ) : null}
        {step.text}
      </span>
    </motion.li>
  );
}

function Ledger({ steps, working }: { steps: ActivityStep[]; working: boolean }) {
  return (
    <ol className="flex flex-col gap-1.5">
      <AnimatePresence initial={false}>
        {steps.map((s, i) => (
          <StepRow key={s.id} step={s} current={working && i === steps.length - 1} />
        ))}
      </AnimatePresence>
    </ol>
  );
}

/**
 * What the AI team is doing for one message: a live step ledger while it works, then one
 * folded summary row ("Worked for 42s · Manager → Inbox → Sheets").
 */
export function AgentActivity({ initial }: { initial: Activity }) {
  const { activity, failures } = useLiveActivity(initial);
  const working = WORKING.has(activity.status);
  const finished = activity.finished_at ?? activity.steps.at(-1)?.at ?? null;
  const elapsed = useElapsed(activity.started_at, finished, working);
  const [stopping, startStop] = useTransition();
  const { steps } = activity;
  const current = steps.at(-1);

  if (!working && steps.length === 0) return null;

  if (working) {
    const headline =
      activity.status === "QUEUED"
        ? "Getting the team ready…"
        : activity.status === "APPROVED" || activity.status === "EXECUTING"
          ? "Making the approved changes…"
          : current
            ? current.text
            : "Understanding your request…";
    return (
      <div
        className="flex max-w-[90%] items-start gap-3 self-start"
        role="status"
        aria-live="polite"
        aria-label="The AI team is working"
      >
        <span className="relative mt-0.5 flex size-7 shrink-0 items-center justify-center rounded-full border bg-card">
          <LogoMark className="size-4" />
          <span className="absolute -inset-0.5 animate-ping rounded-full border border-indigo/30" aria-hidden />
        </span>
        <div className="flex min-w-0 flex-col gap-2.5 rounded-2xl rounded-tl-md border bg-card px-4 py-3">
          <div className="flex items-center gap-3">
            {current && (
              <span className={cn("rounded-md px-1.5 py-px text-[11px] font-medium", tone(current.agent))}>
                {current.agent}
              </span>
            )}
            <p className="min-w-0 flex-1 truncate text-[15px] font-medium">{headline}</p>
            <span className="text-xs tabular-nums text-muted-foreground">{elapsed}</span>
            {activity.status !== "EXECUTING" && (
              <button
                type="button"
                disabled={stopping}
                onClick={() => startStop(async () => void (await cancelTaskAction(activity.task_id)))}
                className="inline-flex h-7 items-center gap-1 rounded-lg border px-2 text-xs text-muted-foreground transition-colors hover:border-coral/50 hover:text-[#b23a1f] disabled:opacity-50"
              >
                <Square className="size-3" aria-hidden /> {stopping ? "Stopping…" : "Stop"}
              </button>
            )}
          </div>
          {steps.length > 0 && <Ledger steps={steps} working />}
          {failures > 2 && (
            <p className="text-xs text-muted-foreground">Reconnecting to see progress…</p>
          )}
        </div>
      </div>
    );
  }

  const agents = [...new Set(steps.map((s) => s.agent))];
  return (
    <details className="group max-w-[90%] self-start pl-10 text-[13px]">
      <summary className="flex cursor-pointer list-none items-center gap-1.5 text-muted-foreground transition-colors hover:text-foreground [&::-webkit-details-marker]:hidden">
        <ChevronRight className="size-3.5 transition-transform group-open:rotate-90" aria-hidden />
        <span>
          {elapsed ? `Worked for ${elapsed}` : "Worked"} · {agents.join(" → ")} · {steps.length}{" "}
          {steps.length === 1 ? "step" : "steps"}
        </span>
      </summary>
      <div className="mt-2 rounded-xl border bg-card/60 px-3 py-2.5">
        <Ledger steps={steps} working={false} />
      </div>
    </details>
  );
}
