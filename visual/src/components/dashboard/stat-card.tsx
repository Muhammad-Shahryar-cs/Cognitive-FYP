"use client";

import NumberFlow from "@number-flow/react";
import Link from "next/link";
import { Area, AreaChart } from "recharts";

import { ChartContainer, type ChartConfig } from "@/components/ui/chart";
import { cn } from "@/lib/utils";

/** One number in the hero band: the value, what it counts, a short note and a 14-day trend. */
export function StatCard({
  label,
  value,
  note,
  highlight = false,
  trend,
  href,
}: {
  label: string;
  value: number;
  note: string;
  highlight?: boolean; // bronze: something needs the user
  trend?: number[];
  href?: string;
}) {
  const id = label.replace(/\W/g, "");
  const config = { v: { label, color: highlight ? "#d9b98a" : "#8fb39b" } } satisfies ChartConfig;
  const points = trend?.map((v, i) => ({ i, v }));
  const showTrend = points?.some((p) => p.v > 0);

  const body = (
    <>
      <span className="text-sm text-[#c9d6cd]">{label}</span>
      <div className="flex items-end justify-between gap-3">
        <NumberFlow
          value={value}
          className={cn(
            "text-[2.5rem] leading-none font-semibold tracking-tight tabular-nums",
            highlight ? "text-[#d9b98a]" : "text-white",
          )}
        />
        {showTrend && (
          <ChartContainer config={config} className="aspect-auto h-9 w-20 shrink-0" aria-hidden>
            <AreaChart data={points} margin={{ top: 2, right: 0, bottom: 2, left: 0 }}>
              <defs>
                <linearGradient id={`fill-${id}`} x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0%" stopColor="var(--color-v)" stopOpacity={0.35} />
                  <stop offset="100%" stopColor="var(--color-v)" stopOpacity={0} />
                </linearGradient>
              </defs>
              <Area
                dataKey="v"
                type="monotone"
                stroke="var(--color-v)"
                strokeWidth={1.75}
                fill={`url(#fill-${id})`}
                isAnimationActive={false}
              />
            </AreaChart>
          </ChartContainer>
        )}
      </div>
      <span className={cn("text-xs", highlight ? "font-medium text-[#d9b98a]" : "text-[#c9d6cd]")}>{note}</span>
    </>
  );

  const box = "flex flex-col gap-2 py-5 lg:px-6 lg:first:pl-0";
  return href ? (
    <Link
      href={href}
      className={cn(box, "rounded-xl outline-offset-4 transition-opacity hover:opacity-90 focus-visible:outline-[#d9b98a]")}
    >
      {body}
    </Link>
  ) : (
    <div className={box}>{body}</div>
  );
}
