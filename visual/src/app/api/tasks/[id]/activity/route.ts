import { NextResponse, type NextRequest } from "next/server";

import { ApiError } from "@/lib/api";
import { getActivity } from "@/lib/activity";

/** Live steps for one task, polled by the command center while the AI team works. */
export async function GET(_req: NextRequest, ctx: RouteContext<"/api/tasks/[id]/activity">) {
  const { id } = await ctx.params;
  try {
    return NextResponse.json(await getActivity(id), { headers: { "Cache-Control": "no-store" } });
  } catch (e) {
    const status = e instanceof ApiError ? e.status : 502;
    return NextResponse.json({ error: "unavailable" }, { status });
  }
}
