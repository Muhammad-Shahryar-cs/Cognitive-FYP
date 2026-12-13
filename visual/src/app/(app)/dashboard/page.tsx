import { ArrowUpRight, Check, Plus } from "lucide-react";
import type { Metadata } from "next";
import Image from "next/image";
import Link from "next/link";

import { ActivityChart } from "@/components/dashboard/activity-chart";
import { LiveStrip } from "@/components/dashboard/live-strip";
import { PostCard } from "@/components/dashboard/post-card";
import { StatCard } from "@/components/dashboard/stat-card";
import { agentTone } from "@/lib/agent-tone";
import type { Task } from "@/lib/command";
import { listConnectors, type Connector } from "@/lib/connectors";
import {
  actionLabel,
  getMe,
  getSummary,
  listPendingApprovals,
  listTasks,
  statusInfo,
  timeAgo,
  type StatusTone,
} from "@/lib/dashboard";
import { dayTotal } from "@/lib/dashboard-types";
import { requireOnboarded } from "@/lib/onboarding";
import { cn } from "@/lib/utils";

export const metadata: Metadata = { title: "Home · Cognitive Mesh" };

const TONE: Record<StatusTone, string> = {
  warning: "bg-warning-wash text-warning-deep",
  success: "bg-success-wash text-success-deep",
  brand: "bg-brand-wash text-brand-deep",
  danger: "bg-danger-wash text-danger-deep",
  muted: "bg-muted text-muted-foreground",
};

const BROKEN = new Set(["EXPIRED", "FAILED", "INACTIVE"]);

const chatLink = (task: Task | undefined) => (task ? `/command?chat=${task.chat_id}` : "/command");
const sum = (xs: number[]) => xs.reduce((a, b) => a + b, 0);
const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

function RailSection({
  title,
  action,
  children,
}: {
  title: string;
  action?: React.ReactNode;
  children: React.ReactNode;
}) {
  return (
    <section className="flex flex-col gap-3 border-t px-5 py-5 first:border-t-0">
      <div className="flex items-baseline justify-between gap-3">
        <h2 className="text-sm font-semibold">{title}</h2>
        {action}
      </div>
      {children}
    </section>
  );
}

export default async function DashboardPage() {
  await requireOnboarded();

  const [me, tasks, approvals, connectors, summary] = await Promise.all([
    getMe().catch(() => null),
    listTasks().catch(() => null),
    listPendingApprovals().catch(() => null),
    listConnectors().catch(() => null),
    getSummary().catch(() => null),
  ]);

  const unreachable = tasks === null || approvals === null || summary === null;
  const byId = new Map((tasks ?? []).map((t) => [t.id, t]));
  const recent = [...(tasks ?? [])].sort((a, b) => b.updated_at.localeCompare(a.updated_at)).slice(0, 6);
  const all: Connector[] = connectors?.connectors ?? [];
  const connected = all.filter((c) => c.connected);
  const broken = all.filter((c) => !c.connected && c.status && BROKEN.has(c.status));
  const logos = new Map(all.map((c) => [c.slug, c.logo_url]));
  const waiting = approvals?.length ?? summary?.waiting ?? 0;

  const days = summary?.days ?? [];
  const social = days.map((d) => d.social);
  const daily = days.map(dayTotal);
  const postsThisWeek = sum(social.slice(-7));
  const actions14 = sum(daily);

  const rawName = me?.user.first_name?.trim();
  const firstName = rawName ? rawName[0].toUpperCase() + rawName.slice(1) : undefined;

  return (
    <main className="mx-auto flex w-full max-w-6xl flex-col gap-10 px-4 py-6 sm:px-8 lg:py-8">
      {/* The one bold element: the team's status, the numbers and the way to start work. */}
      <section
        aria-labelledby="home-title"
        className="relative overflow-hidden rounded-[28px] bg-brand-deep px-6 pt-7 text-white sm:px-9 sm:pt-9"
      >
        <svg
          aria-hidden
          viewBox="0 0 400 400"
          className="pointer-events-none absolute -top-24 -right-20 size-[26rem] text-white/[0.06]"
        >
          {[60, 100, 140, 180].map((r) => (
            <circle key={r} cx="200" cy="200" r={r} fill="none" stroke="currentColor" strokeWidth="1" />
          ))}
          <circle cx="340" cy="200" r="5" fill="#d9b98a" fillOpacity="0.8" />
          <circle cx="200" cy="60" r="4" fill="#8fb39b" />
          <circle cx="73" cy="263" r="3.5" fill="#b28b77" />
        </svg>

        <div className="relative flex flex-col gap-6 sm:flex-row sm:items-end sm:justify-between">
          <div className="flex min-w-0 flex-col gap-3">
            <h1 id="home-title" className="text-[clamp(1.9rem,3.6vw,2.6rem)] leading-[1.08] font-semibold tracking-[-0.025em]">
              {firstName ? `Welcome back, ${firstName}` : `Welcome to ${me?.workspace.name ?? "your workspace"}`}
            </h1>
            {unreachable ? (
              <p className="text-[15px] text-[#c9d6cd]">
                Can&apos;t reach the server, so some numbers are missing. Check that the backend is running.
              </p>
            ) : (
              <LiveStrip initial={summary?.working ?? []} />
            )}
          </div>
          <Link
            href="/command"
            className="inline-flex h-12 shrink-0 items-center justify-center gap-2 self-start rounded-2xl bg-white px-5 text-[15px] font-semibold text-brand-deep shadow-[0_10px_30px_-12px_rgba(0,0,0,0.5)] transition-colors hover:bg-[#f1e6d3] focus-visible:outline-[#d9b98a] sm:self-auto"
          >
            <Plus className="size-4.5" aria-hidden strokeWidth={2.5} />
            Start a command
          </Link>
        </div>

        <div className="relative mt-8 grid grid-cols-2 border-t border-white/12 lg:grid-cols-4 lg:divide-x lg:divide-white/12">
          <StatCard
            label="Posts published"
            value={summary?.posts_published ?? 0}
            trend={social}
            note={postsThisWeek > 0 ? `${postsThisWeek} this week` : "None this week"}
          />
          <StatCard
            label="Tasks done"
            value={summary?.tasks_done ?? 0}
            trend={daily}
            note={`${plural(actions14, "action", "actions")} in 14 days`}
          />
          <StatCard
            label="Waiting for you"
            value={waiting}
            highlight={waiting > 0}
            note={waiting > 0 ? "Review in Command Center" : "All caught up"}
            href={waiting > 0 ? "/command" : undefined}
          />
          <StatCard
            label="Apps connected"
            value={connected.length}
            highlight={broken.length > 0}
            note={
              broken.length > 0
                ? `${broken.length} ${broken.length === 1 ? "needs" : "need"} reconnecting`
                : connected.length > 0
                  ? "All working"
                  : "Connect your first app"
            }
            href="/connectors"
          />
        </div>
      </section>

      <div className="grid gap-10 lg:grid-cols-[minmax(0,1fr)_21rem]">
        <div className="flex min-w-0 flex-col gap-10">
          <section aria-labelledby="chart-title" className="flex flex-col gap-4">
            <div className="flex items-baseline justify-between gap-3">
              <h2 id="chart-title" className="text-lg font-semibold tracking-tight">
                What your team did
              </h2>
              <span className="text-sm text-muted-foreground">Last 14 days</span>
            </div>
            <div className="rounded-2xl border bg-card p-5">
              <ActivityChart days={days} />
            </div>
          </section>

          <section aria-labelledby="posts-title" className="flex flex-col gap-4">
            <h2 id="posts-title" className="text-lg font-semibold tracking-tight">
              Recently published
            </h2>
            {summary && summary.posts.length > 0 ? (
              <ul className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
                {summary.posts.map((p) => (
                  <li key={p.id} className="flex">
                    <PostCard post={p} logo={logos.get(p.platform) ?? null} />
                  </li>
                ))}
              </ul>
            ) : (
              <div className="flex flex-col items-start gap-3 rounded-2xl border border-dashed px-6 py-8">
                <p className="text-sm text-muted-foreground">
                  Nothing posted yet. Ask for a post and approve it, and it appears here with a link to the live post.
                </p>
                <Link href="/command" className="text-sm font-semibold text-brand hover:underline">
                  Write a post
                </Link>
              </div>
            )}
          </section>
        </div>

        <aside aria-label="Your workspace" className="h-fit overflow-hidden rounded-2xl border bg-card">
          <RailSection
            title="Needs your approval"
            action={
              waiting > 0 && <span className="rounded-full bg-attention-wash px-2 py-0.5 text-xs font-semibold text-attention-deep">{waiting}</span>
            }
          >
            {waiting === 0 ? (
              <p className="flex items-center gap-2 text-sm text-muted-foreground">
                <Check className="size-4 text-success" aria-hidden />
                You&apos;re all caught up.
              </p>
            ) : (
              <ul className="-mx-2 flex flex-col">
                {approvals!.slice(0, 5).map((a) => {
                  const task = byId.get(a.task_id);
                  return (
                    <li key={a.id}>
                      <Link
                        href={chatLink(task)}
                        className="flex items-start gap-3 rounded-xl px-2 py-2 transition-colors hover:bg-muted"
                      >
                        <span className="mt-1.5 size-2 shrink-0 rounded-full bg-attention" aria-hidden />
                        <span className="min-w-0 flex-1">
                          <span className="block truncate text-sm font-medium">{actionLabel(a.action_type)}</span>
                          <span className="block truncate text-xs text-muted-foreground">
                            {task?.request ?? timeAgo(a.created_at)}
                          </span>
                        </span>
                      </Link>
                    </li>
                  );
                })}
              </ul>
            )}
          </RailSection>

          <RailSection title="Your team">
            {summary && summary.team.length > 0 ? (
              <ul className="flex flex-col gap-2.5">
                {summary.team.map((s) => (
                  <li key={s.agent} className="flex items-center gap-3 text-sm">
                    <span className={cn("rounded-full px-2.5 py-0.5 text-xs font-medium", agentTone(s.agent))}>
                      {s.agent}
                    </span>
                    <span className="flex-1 text-muted-foreground">{plural(s.jobs, "job", "jobs")}</span>
                    <time dateTime={s.last_active} className="text-xs text-muted-foreground">
                      {timeAgo(s.last_active)}
                    </time>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-sm text-muted-foreground">Your agents appear here after their first job.</p>
            )}
          </RailSection>

          <RailSection
            title="Apps"
            action={
              <Link href="/connectors" className="text-xs font-medium text-brand hover:underline">
                Manage
              </Link>
            }
          >
            {connected.length === 0 && broken.length === 0 ? (
              <Link href="/connectors" className="text-sm font-medium text-brand hover:underline">
                Connect your first app
              </Link>
            ) : (
              <ul className="flex flex-col gap-2.5">
                {[...broken, ...connected].map((c) => (
                  <li key={c.slug} className="flex items-center gap-3">
                    {c.logo_url ? (
                      <Image src={c.logo_url} alt="" width={22} height={22} unoptimized className="size-[22px] rounded-md object-contain" />
                    ) : (
                      <span className="size-[22px] rounded-md bg-muted" />
                    )}
                    <span className="min-w-0 flex-1 truncate text-sm">{c.name}</span>
                    {c.connected ? (
                      <span className="size-2 rounded-full bg-success" aria-label="Connected" />
                    ) : (
                      <Link href="/connectors" className="text-xs font-semibold text-attention-deep hover:underline">
                        Reconnect
                      </Link>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </RailSection>
        </aside>
      </div>

      <section aria-labelledby="recent-title" className="flex flex-col gap-4">
        <div className="flex items-baseline justify-between gap-3">
          <h2 id="recent-title" className="text-lg font-semibold tracking-tight">
            Recent work
          </h2>
          {recent.length > 0 && (
            <Link href="/command" className="inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground">
              All chats <ArrowUpRight className="size-3.5" aria-hidden />
            </Link>
          )}
        </div>
        {recent.length === 0 ? (
          <p className="rounded-2xl border border-dashed px-6 py-6 text-sm text-muted-foreground">
            No work yet. Start a command and it shows up here.
          </p>
        ) : (
          <ul className="divide-y overflow-hidden rounded-2xl border bg-card">
            {recent.map((t) => {
              const s = statusInfo(t.status);
              return (
                <li key={t.id}>
                  <Link
                    href={chatLink(t)}
                    className="flex items-center gap-4 px-5 py-3.5 transition-colors hover:bg-muted/60"
                  >
                    <span className="min-w-0 flex-1">
                      <span className="block truncate text-[15px]">{t.request}</span>
                      <span className="mt-0.5 flex gap-3 text-xs text-muted-foreground">
                        {t.route_label && <span className="truncate">{t.route_label}</span>}
                        <span className="shrink-0">{timeAgo(t.updated_at)}</span>
                      </span>
                    </span>
                    <span className={cn("shrink-0 rounded-full px-2.5 py-0.5 text-xs font-medium", TONE[s.tone])}>
                      {s.label}
                    </span>
                  </Link>
                </li>
              );
            })}
          </ul>
        )}
      </section>
    </main>
  );
}
