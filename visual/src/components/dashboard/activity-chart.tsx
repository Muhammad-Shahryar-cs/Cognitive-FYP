"use client";

import { Bar, BarChart, CartesianGrid, XAxis, YAxis } from "recharts";

import {
  ChartContainer,
  ChartLegend,
  ChartLegendContent,
  ChartTooltip,
  ChartTooltipContent,
  type ChartConfig,
} from "@/components/ui/chart";
import { AREAS, AREA_LABEL, dayTotal, type DashboardDay } from "@/lib/dashboard-types";

const config = {
  social: { label: AREA_LABEL.social, color: "var(--chart-1)" },
  email: { label: AREA_LABEL.email, color: "var(--chart-2)" },
  crm: { label: AREA_LABEL.crm, color: "var(--chart-3)" },
  calendar: { label: AREA_LABEL.calendar, color: "var(--chart-4)" },
  sheets: { label: AREA_LABEL.sheets, color: "var(--chart-5)" },
  notion: { label: AREA_LABEL.notion, color: "var(--chart-6)" },
} satisfies ChartConfig;

const dayLabel = new Intl.DateTimeFormat("en", { month: "short", day: "numeric", timeZone: "UTC" });
const short = (iso: string) => dayLabel.format(new Date(`${iso}T00:00:00Z`));

/** Finished actions per day, stacked by app area. */
export function ActivityChart({ days }: { days: DashboardDay[] }) {
  const total = days.reduce((n, d) => n + dayTotal(d), 0);
  const used = AREAS.filter((a) => days.some((d) => d[a] > 0));

  if (total === 0) {
    return (
      <div className="grid h-56 place-items-center rounded-xl border border-dashed text-center text-sm text-muted-foreground">
        <p className="max-w-xs">
          Nothing finished in the last 14 days. When your team sends an email or publishes a post,
          it shows up here.
        </p>
      </div>
    );
  }

  return (
    <figure className="flex flex-col gap-2">
      <ChartContainer config={config} className="aspect-auto h-56 w-full">
        <BarChart data={days} margin={{ top: 8, right: 4, bottom: 0, left: -20 }} barCategoryGap="22%">
          <CartesianGrid vertical={false} strokeDasharray="3 3" />
          <XAxis
            dataKey="date"
            tickLine={false}
            axisLine={false}
            tickMargin={8}
            minTickGap={16}
            tickFormatter={short}
          />
          <YAxis allowDecimals={false} tickLine={false} axisLine={false} width={40} />
          <ChartTooltip
            cursor={{ fill: "var(--muted)" }}
            content={<ChartTooltipContent labelFormatter={(v) => short(String(v))} />}
          />
          <ChartLegend content={<ChartLegendContent />} />
          {used.map((area, i) => (
            <Bar
              key={area}
              dataKey={area}
              stackId="work"
              fill={`var(--color-${area})`}
              radius={i === used.length - 1 ? [4, 4, 0, 0] : 0}
            />
          ))}
        </BarChart>
      </ChartContainer>
      <figcaption className="sr-only">
        {total} actions finished in the last 14 days:{" "}
        {used.map((a) => `${AREA_LABEL[a]} ${days.reduce((n, d) => n + d[a], 0)}`).join(", ")}.
      </figcaption>
    </figure>
  );
}
