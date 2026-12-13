import { NextResponse } from "next/server";

import { ApiError } from "@/lib/api";
import { getSummary } from "@/lib/dashboard";

/** The Home summary, polled by the live strip while the AI team works. */
export async function GET() {
  try {
    return NextResponse.json(await getSummary(), { headers: { "Cache-Control": "no-store" } });
  } catch (e) {
    const status = e instanceof ApiError ? e.status : 502;
    return NextResponse.json({ error: "unavailable" }, { status });
  }
}
