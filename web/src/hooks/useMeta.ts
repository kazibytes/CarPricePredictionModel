import { useCallback, useEffect, useState } from "react";
import { ApiError } from "../api";
import type { Api } from "../api";
import type { Meta } from "../types";

export type MetaState =
  | { status: "loading"; slow: boolean }
  | { status: "ready"; meta: Meta }
  | { status: "error"; message: string };

const SLOW_AFTER_MS = 4_000;

/** Loads the dropdown values. The free server may be asleep, so say so when it takes a while. */
export function useMeta(api: Api): { state: MetaState; retry: () => void } {
  const [state, setState] = useState<MetaState>({ status: "loading", slow: false });
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let cancelled = false;
    setState({ status: "loading", slow: false });
    const timer = setTimeout(() => {
      if (!cancelled) setState((s) => (s.status === "loading" ? { status: "loading", slow: true } : s));
    }, SLOW_AFTER_MS);

    api
      .getMeta()
      .then((meta) => !cancelled && setState({ status: "ready", meta }))
      .catch((error: unknown) => {
        if (cancelled) return;
        const message =
          error instanceof ApiError ? error.message : "Could not load the form. Please try again.";
        setState({ status: "error", message });
      })
      .finally(() => clearTimeout(timer));

    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [api, attempt]);

  const retry = useCallback(() => setAttempt((n) => n + 1), []);
  return { state, retry };
}
