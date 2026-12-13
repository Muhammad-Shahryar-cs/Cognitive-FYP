/** Shapes of GET /api/dashboard/summary (logic/src/cognitive_mesh/api/dashboard.py). */

export const AREAS = ["social", "email", "crm", "calendar", "sheets", "notion"] as const;
export type Area = (typeof AREAS)[number];

export const AREA_LABEL: Record<Area, string> = {
  social: "Social",
  email: "Email",
  crm: "CRM",
  calendar: "Calendar",
  sheets: "Sheets",
  notion: "Notion",
};

export type DashboardDay = { date: string } & Record<Area, number>;

export type PublishedPost = {
  id: string;
  task_id: string;
  chat_id: string;
  platform: string; // linkedin | facebook | instagram
  status: "PUBLISHED" | "FAILED" | "NEEDS_CHECK";
  text: string;
  image_url: string | null;
  account: string | null;
  external_url: string | null;
  created_at: string;
};

export type AgentStat = { agent: string; jobs: number; last_active: string };

export type WorkingTask = {
  task_id: string;
  chat_id: string;
  request: string;
  agent: string | null;
  step: string | null;
  started_at: string;
};

export type DashboardSummary = {
  posts_published: number;
  actions_done: number;
  tasks_done: number;
  waiting: number;
  days: DashboardDay[];
  posts: PublishedPost[];
  team: AgentStat[];
  working: WorkingTask[];
};

export const PLATFORM_NAME: Record<string, string> = {
  linkedin: "LinkedIn",
  facebook: "Facebook",
  instagram: "Instagram",
};

export const dayTotal = (d: DashboardDay) => AREAS.reduce((n, a) => n + d[a], 0);
