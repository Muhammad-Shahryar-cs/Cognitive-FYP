import "server-only";

import { backendFetch } from "@/lib/api";
import type { Task } from "@/lib/command";
import type { Activity, ActivityStep } from "@/lib/activity-types";

type AuditEvent = {
  id: string;
  event: string;
  actor: string;
  detail: Record<string, unknown>;
  created_at: string;
};

/** Fixed wording for events written outside the agent team (content pipeline, approvals). */
const SYSTEM_STEPS: Record<string, { agent: string; text: string }> = {
  "manager.unavailable": { agent: "Manager", text: "The AI team is busy, using the quick router" },
  "research.completed": { agent: "Researcher", text: "Research done" },
  "draft.ready": { agent: "Writer", text: "Draft ready" },
  "review.completed": { agent: "Reviewer", text: "Draft reviewed" },
  "workflow.step_started": { agent: "Runner", text: "Running an approved step" },
  "publish.started": { agent: "Publisher", text: "Publishing" },
  "publish.succeeded": { agent: "Publisher", text: "Published" },
  "publish.failed": { agent: "Publisher", text: "Publishing failed" },
  "publish.needs_check": { agent: "Publisher", text: "Publishing needs a check" },
};

function toStep(e: AuditEvent): ActivityStep | null {
  const d = e.detail ?? {};
  if (e.event === "team.step") {
    const kind = d.kind === "handoff" || d.kind === "tool" ? d.kind : "thinking";
    return {
      id: e.id,
      agent: String(d.agent ?? "Manager"),
      kind,
      text: String(d.text ?? ""),
      source: typeof d.source === "string" ? d.source : null,
      at: e.created_at,
    };
  }
  if (e.event === "route.selected" && d.mode !== "manager" && typeof d.specialist === "string") {
    return {
      id: e.id, agent: "Manager", kind: "handoff", text: `Chose ${d.specialist}`,
      source: null, at: e.created_at,
    };
  }
  const fixed = SYSTEM_STEPS[e.event];
  return fixed ? { id: e.id, ...fixed, kind: "tool", source: null, at: e.created_at } : null;
}

export function activityFrom(task: Task, events: AuditEvent[]): Activity {
  return {
    task_id: task.id,
    status: task.status,
    route_label: task.route_label,
    started_at: task.created_at,
    finished_at: task.completed_at,
    steps: events.map(toStep).filter((s): s is ActivityStep => s !== null),
  };
}

export async function getActivity(taskId: string): Promise<Activity> {
  const id = encodeURIComponent(taskId);
  const [task, events] = await Promise.all([
    backendFetch<Task>(`/tasks/${id}`),
    backendFetch<AuditEvent[]>(`/tasks/${id}/events`),
  ]);
  return activityFrom(task, events);
}
