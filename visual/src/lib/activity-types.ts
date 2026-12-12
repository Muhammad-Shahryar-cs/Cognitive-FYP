import type { TaskStatus } from "@/lib/command";

/** One step the AI team took, in plain words (from the task's audit events). */
export type ActivityStep = {
  id: string;
  agent: string; // "Manager", "Inbox", "Writer", ...
  kind: "thinking" | "handoff" | "tool";
  text: string;
  source: string | null; // for a handoff: who passed the work on
  at: string;
};

export type Activity = {
  task_id: string;
  status: TaskStatus;
  route_label: string | null;
  started_at: string;
  finished_at: string | null;
  steps: ActivityStep[];
};

export const WORKING: ReadonlySet<TaskStatus> = new Set(["QUEUED", "RUNNING", "APPROVED", "EXECUTING"]);
