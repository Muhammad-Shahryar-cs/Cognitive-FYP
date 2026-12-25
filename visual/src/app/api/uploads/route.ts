import { NextResponse, type NextRequest } from "next/server";

import { ApiError, backendFetch } from "@/lib/api";
import type { Attachment } from "@/lib/media";

/** Adds one picture or video. The body is the file itself, passed on as it arrives. */
export async function POST(req: NextRequest) {
  const filename = req.nextUrl.searchParams.get("filename") ?? "file";
  try {
    const added = await backendFetch<Attachment>(
      `/uploads?filename=${encodeURIComponent(filename.slice(-200))}`,
      {
        method: "POST",
        body: req.body,
        headers: { "Content-Type": "application/octet-stream" },
        // Node needs this to send a stream; the DOM types don't list it.
        duplex: "half",
      } as RequestInit,
    );
    return NextResponse.json(added, { status: 201 });
  } catch (e) {
    const known = e instanceof ApiError;
    return NextResponse.json(
      { error: known ? e.message : "The upload didn't finish. Try again." },
      { status: known ? e.status : 502 },
    );
  }
}
