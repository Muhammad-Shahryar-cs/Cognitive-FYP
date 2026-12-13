"use client";

import { AnimatePresence, motion, useReducedMotion } from "motion/react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useReducer, useRef } from "react";

import type { DashboardSummary, WorkingTask } from "@/lib/dashboard-types";
import { useElapsed } from "@/lib/use-elapsed";

const POLL_MS = 2000;
const SLOW_POLL_MS = 6000;

type State = { working: WorkingTask[]; failures: number };
type Action = { type: "loaded"; working: WorkingTask[] } | { type: "failed" };

function reducer(state: State, action: Action): State {
  if (action.type === "failed") return { ...state, failures: state.failures + 1 };
  return { working: action.working, failures: 0 };
}

function Working({ task, more }: { task: WorkingTask; more: number }) {
  const elapsed = useElapsed(task.started_at, null, true);
  return (
    <Link
      href={`/command?chat=${task.chat_id}`}
      className="group flex min-w-0 items-center gap-3 rounded-full py-1 pr-1 text-[15px] text-white"
    >
      <span className="relative flex size-2.5 shrink-0" aria-hidden>
        <span className="absolute inline-flex size-full animate-ping rounded-full bg-[#d9b98a] opacity-70 motion-reduce:animate-none" />
        <span className="relative inline-flex size-2.5 rounded-full bg-[#d9b98a]" />
      </span>
      <span className="min-w-0 truncate">
        <span className="font-medium">{task.agent ?? "Manager"}</span>
        <span className="text-[#c9d6cd]"> is {lower(task.step ?? "getting started")}</span>
      </span>
      {elapsed && <span className="shrink-0 text-sm tabular-nums text-[#c9d6cd]">{elapsed}</span>}
      {more > 0 && <span className="shrink-0 text-sm text-[#c9d6cd]">and {more} more</span>}
      <span className="shrink-0 text-sm font-medium text-[#d9b98a] underline-offset-4 group-hover:underline">
        Watch
      </span>
    </Link>
  );
}

const lower = (text: string) => text.charAt(0).toLowerCase() + text.slice(1);

/** One line in the hero: what the AI team is doing now. Polls only while work runs. */
export function LiveStrip({ initial }: { initial: WorkingTask[] }) {
  const [state, dispatch] = useReducer(reducer, { working: initial, failures: 0 });
  const router = useRouter();
  const reduce = useReducedMotion();
  const failures = useRef(0);
  const working = state.working.length > 0;
  const wasWorking = useRef(working);

  useEffect(() => {
    failures.current = state.failures;
  }, [state.failures]);

  // A fresh server render (router.refresh) brings new data.
  useEffect(() => {
    dispatch({ type: "loaded", working: initial });
  }, [initial]);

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
          const res = await fetch("/api/dashboard/summary", { cache: "no-store", signal: controller.signal });
          if (!res.ok) throw new Error(String(res.status));
          dispatch({ type: "loaded", working: ((await res.json()) as DashboardSummary).working });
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
  }, [working]);

  // When the work ends, refresh so the numbers and posts update.
  useEffect(() => {
    if (wasWorking.current && !working) router.refresh();
    wasWorking.current = working;
  }, [working, router]);

  const first = state.working[0];
  return (
    <div aria-live="polite" className="min-h-8">
      <AnimatePresence mode="wait" initial={false}>
        <motion.div
          key={first ? first.task_id : "idle"}
          initial={reduce ? false : { opacity: 0, y: 4 }}
          animate={{ opacity: 1, y: 0 }}
          exit={reduce ? { opacity: 0 } : { opacity: 0, y: -4 }}
          transition={{ duration: 0.2 }}
        >
          {first ? (
            <Working task={first} more={state.working.length - 1} />
          ) : (
            <p className="flex items-center gap-3 py-1 text-[15px] text-[#c9d6cd]">
              <span className="size-2.5 rounded-full bg-[#8fb39b]" aria-hidden />
              Your team is ready for the next job.
            </p>
          )}
        </motion.div>
      </AnimatePresence>
      {state.failures > 2 && <p className="mt-1 text-xs text-[#c9d6cd]">Reconnecting…</p>}
    </div>
  );
}
