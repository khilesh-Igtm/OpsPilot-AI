"use client";

import { classifyResponse, readSessionResponse, type AuthPath, type AuthResponse } from "./session";

type AuthRequest =
  | { method?: "GET"; signal?: AbortSignal }
  | { method: "POST" | "DELETE"; csrfToken: string; signal?: AbortSignal };

export async function requestAuth(path: AuthPath, init: AuthRequest = {}): Promise<AuthResponse> {
  const timeout = AbortSignal.timeout(16_000);
  try {
    const response = await fetch(`/api/auth/${path}`, {
      method: init.method,
      headers: "csrfToken" in init ? { "X-CSRF-Token": init.csrfToken } : {},
      credentials: "same-origin",
      cache: "no-store",
      redirect: "error",
      signal: init.signal ? AbortSignal.any([init.signal, timeout]) : timeout,
    });
    return await classifyResponse(response);
  } catch {
    return { kind: "network" };
  }
}

export async function readBrowserSession(signal: AbortSignal) {
  return readSessionResponse(await requestAuth("me", { signal }));
}

const CHANNEL = "opspilot-auth";
const SESSION_CHANGED = "session-changed";
let channel: BroadcastChannel | undefined;

function authChannel() {
  if (typeof BroadcastChannel === "undefined") return undefined;
  // A channel does not receive messages posted by the same channel object.
  return channel ??= new BroadcastChannel(CHANNEL);
}

export function onSessionChange(listener: () => void) {
  const source = authChannel();
  function receive(event: MessageEvent<unknown>) {
    if (event.data === SESSION_CHANGED) listener();
  }
  source?.addEventListener("message", receive);
  return () => source?.removeEventListener("message", receive);
}

export function announceSessionChange() {
  authChannel()?.postMessage(SESSION_CHANGED);
}
