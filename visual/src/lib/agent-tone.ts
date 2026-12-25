/** Each agent gets one steady colour, so the user can follow who is working. */
const AGENT_TONE: Record<string, string> = {
  Manager: "bg-brand-wash text-brand-deep",
  Inbox: "bg-attention-wash text-attention-deep",
  Calendar: "bg-success-wash text-success-deep",
  Sheets: "bg-success-wash text-success-deep",
  CRM: "bg-warning-wash text-warning-deep",
  Notion: "bg-muted text-ink",
  Writer: "bg-brand-wash text-brand-deep",
  Publisher: "bg-attention-wash text-attention-deep",
  "Ad Designer": "bg-brand-wash text-brand-deep",
  "Campaign Planner": "bg-warning-wash text-warning-deep",
  "Ads Operator": "bg-attention-wash text-attention-deep",
  "Performance Analyst": "bg-success-wash text-success-deep",
};

export const agentTone = (agent: string) => AGENT_TONE[agent] ?? "bg-muted text-muted-foreground";

/** API timestamps are naive UTC (no Z); read them as UTC. */
export function utc(iso: string): number {
  return new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? iso : `${iso}Z`).getTime();
}

export function formatSeconds(ms: number): string {
  const seconds = Math.max(0, Math.round(ms / 1000));
  return seconds < 60 ? `${seconds}s` : `${Math.floor(seconds / 60)}m ${seconds % 60}s`;
}
