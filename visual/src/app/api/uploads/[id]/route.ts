import { NextResponse, type NextRequest } from "next/server";

import { ApiError, backendFetch, backendRequest } from "@/lib/api";

const PASS_ON = [
  "accept-ranges",
  "cache-control",
  "content-length",
  "content-range",
  "content-type",
  "etag",
  "last-modified",
  "x-content-type-options",
];

/** The signed-in user's own file. Videos are read in parts, so the Range header is passed on. */
export async function GET(req: NextRequest, ctx: RouteContext<"/api/uploads/[id]">) {
  const { id } = await ctx.params;
  const range = req.headers.get("range");
  try {
    const file = await backendRequest(`/uploads/${encodeURIComponent(id)}/file`, {
      headers: range ? { Range: range } : {},
    });
    const headers = new Headers();
    for (const name of PASS_ON) {
      const value = file.headers.get(name);
      if (value) headers.set(name, value);
    }
    return new NextResponse(file.body, { status: file.status, headers });
  } catch (e) {
    return new NextResponse(null, { status: e instanceof ApiError ? e.status : 502 });
  }
}

/** Takes back a file that wasn't sent yet. */
export async function DELETE(_req: NextRequest, ctx: RouteContext<"/api/uploads/[id]">) {
  const { id } = await ctx.params;
  try {
    await backendFetch(`/uploads/${encodeURIComponent(id)}`, { method: "DELETE" });
    return new NextResponse(null, { status: 204 });
  } catch (e) {
    return new NextResponse(null, { status: e instanceof ApiError ? e.status : 502 });
  }
}
