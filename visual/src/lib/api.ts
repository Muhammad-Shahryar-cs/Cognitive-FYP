import "server-only";

import { auth } from "@clerk/nextjs/server";

const BACKEND_URL = process.env.BACKEND_URL ?? "http://127.0.0.1:8000";

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

/**
 * Call the FastAPI backend from server code and return its response, for files.
 * Attaches the signed-in user's Clerk session token as a Bearer token.
 */
export async function backendRequest(path: string, init: RequestInit = {}): Promise<Response> {
  const { getToken } = await auth();
  const token = await getToken();

  const headers = new Headers(init.headers);
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (init.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }

  const res = await fetch(`${BACKEND_URL}/api${path}`, {
    ...init,
    headers,
    cache: "no-store",
  });

  if (!res.ok) {
    const body = await res.json().catch(() => null);
    // A value the backend refused before running comes as a list, not as a message.
    const detail = typeof body?.detail === "string" ? body.detail : res.statusText;
    throw new ApiError(res.status, detail);
  }
  return res;
}

/** Call the backend and read its JSON answer. */
export async function backendFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  const res = await backendRequest(path, init);
  if (res.status === 204) return undefined as T;
  return res.json() as Promise<T>;
}
