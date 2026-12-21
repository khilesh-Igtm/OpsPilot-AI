import { headers } from "next/headers";

import { classifyResponse, readSessionResponse, type AuthPath, type SessionResult } from "./session";

export const authHeaders = {
  "Cache-Control": "private, no-store",
  "Referrer-Policy": "no-referrer",
};

export function fetchAuth(path: AuthPath, init: RequestInit, query?: URLSearchParams) {
  return fetchApi(`/api/auth/${path}`, init, query);
}

export function fetchApi(path: `/api/${string}`, init: RequestInit, query?: URLSearchParams) {
  const origin = new URL(process.env.OPSPILOT_API_URL ?? "http://127.0.0.1:8000");
  if (!["http:", "https:"].includes(origin.protocol)) throw new Error("Invalid API origin");
  const url = new URL(path, origin);
  if (query) url.search = query.toString();
  return fetch(url, {
    ...init,
    cache: "no-store",
    redirect: "manual",
    signal: init.signal
      ? AbortSignal.any([init.signal, AbortSignal.timeout(15_000)])
      : AbortSignal.timeout(15_000),
  });
}

export async function readServerSession(): Promise<SessionResult> {
  const cookie = (await headers()).get("cookie") ?? "";
  try {
    return await readSessionResponse(await classifyResponse(await fetchAuth("me", { headers: { cookie } })));
  } catch {
    return { kind: "network" };
  }
}
