"use client";

import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";

import { onSessionChange, readBrowserSession } from "./client";
import type { SessionResult } from "./session";

type State =
  | { kind: "checking" }
  | (Extract<SessionResult, { kind: "authenticated" }> & { signal: AbortSignal })
  | Exclude<SessionResult, { kind: "authenticated" }>;

export function useAuthSession() {
  const [state, setState] = useState<State>({ kind: "checking" });
  const active = useRef<AbortController | null>(null);
  const verified = useRef<AbortController | null>(null);
  const privateContent = useRef<HTMLDivElement>(null);

  useLayoutEffect(() => {
    if (state.kind === "authenticated" && privateContent.current && !document.hidden) {
      privateContent.current.hidden = false;
    }
  }, [state]);

  const pause = useCallback(() => {
    // Hide before a page can be frozen in the browser's back/forward cache.
    if (privateContent.current) privateContent.current.hidden = true;
    active.current?.abort();
    active.current = null;
    verified.current?.abort();
    verified.current = null;
    setState({ kind: "checking" });
  }, []);

  const refresh = useCallback(() => {
    if (document.hidden || active.current) return;
    pause();
    const request = new AbortController();
    active.current = request;
    void readBrowserSession(request.signal).then((result) => {
      if (active.current !== request) return;
      active.current = null;
      if (result.kind === "authenticated") {
        verified.current = request;
        setState({ ...result, signal: request.signal });
      } else {
        setState(result);
      }
    });
  }, [pause]);

  useEffect(() => {
    function visibilityChanged() {
      if (document.hidden) pause();
      else refresh();
    }
    function pageShown(event: PageTransitionEvent) {
      if (event.persisted) refresh();
    }
    const unsubscribe = onSessionChange(() => { pause(); refresh(); });
    refresh();
    document.addEventListener("visibilitychange", visibilityChanged);
    window.addEventListener("focus", refresh);
    window.addEventListener("pagehide", pause);
    window.addEventListener("pageshow", pageShown);
    return () => {
      active.current?.abort();
      active.current = null;
      verified.current?.abort();
      verified.current = null;
      unsubscribe();
      document.removeEventListener("visibilitychange", visibilityChanged);
      window.removeEventListener("focus", refresh);
      window.removeEventListener("pagehide", pause);
      window.removeEventListener("pageshow", pageShown);
    };
  }, [pause, refresh]);

  return { state, refresh, pause, privateContent };
}
