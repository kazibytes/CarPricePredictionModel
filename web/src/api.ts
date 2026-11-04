import type {
  FeedbackRequest,
  FeedbackResponse,
  Insights,
  Meta,
  PredictRequest,
  PredictResponse,
} from "./types";

export type ErrorKind =
  | "network" // could not reach the server (offline, sleeping server timed out, blocked by CORS)
  | "validation" // 422: the server rejected a field
  | "not_found" // 404
  | "conflict" // 409
  | "unavailable" // 503: model or storage not ready
  | "rate_limited" // 429: too many requests; retryAfter says how long to wait
  | "forbidden" // 403: e.g. feedback for an estimate another client made
  | "gone" // 410: the estimate is too old for feedback
  | "server"; // anything else

export class ApiError extends Error {
  constructor(
    readonly kind: ErrorKind,
    message: string,
    readonly status = 0,
    /** field name -> message, for 422 responses */
    readonly fieldErrors: Record<string, string> = {},
    /** seconds to wait before retrying, for 429 responses */
    readonly retryAfter?: number,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

// The free server sleeps when idle and takes about a minute to wake up.
const TIMEOUT_MS = 90_000;

interface FastApiIssue {
  loc?: (string | number)[];
  msg?: string;
}

function fieldErrorsFrom(detail: unknown): Record<string, string> {
  const errors: Record<string, string> = {};
  if (Array.isArray(detail)) {
    for (const issue of detail as FastApiIssue[]) {
      const field = issue.loc?.at(-1);
      if (typeof field === "string" && !(field in errors)) errors[field] = issue.msg ?? "Invalid value";
    }
  }
  return errors;
}

export function createApi(baseUrl: string = import.meta.env.VITE_API_URL ?? "", fetchImpl = fetch) {
  async function request<T>(method: "GET" | "POST", path: string, body?: unknown): Promise<T> {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), TIMEOUT_MS);
    let response: Response;
    try {
      response = await fetchImpl(baseUrl.replace(/\/$/, "") + path, {
        method,
        headers: body === undefined ? undefined : { "Content-Type": "application/json" },
        body: body === undefined ? undefined : JSON.stringify(body),
        signal: controller.signal,
      });
    } catch {
      throw new ApiError("network", "Could not reach the server. Check your connection and try again.");
    } finally {
      clearTimeout(timer);
    }

    const payload: unknown = await response.json().catch(() => null);
    if (response.ok) return payload as T;

    const detail = (payload as { detail?: unknown } | null)?.detail;
    const text = typeof detail === "string" ? detail : undefined;
    switch (response.status) {
      case 422:
        throw new ApiError("validation", "Please check the highlighted fields.", 422, fieldErrorsFrom(detail));
      case 429: {
        const header = Number(response.headers.get("Retry-After"));
        const wait = Number.isFinite(header) && header > 0 ? Math.ceil(header) : 30;
        throw new ApiError(
          "rate_limited",
          `You are sending requests too quickly. Please wait ${wait} seconds and try again.`,
          429,
          {},
          wait,
        );
      }
      case 403:
        throw new ApiError(
          "forbidden",
          "This estimate was made in a different browser session. Please get a new estimate.",
          403,
        );
      case 410:
        throw new ApiError("gone", text ?? "This estimate is too old to attach feedback to.", 410);
      case 404:
        throw new ApiError("not_found", text ?? "Not found.", 404);
      case 409:
        throw new ApiError("conflict", text ?? "Already submitted.", 409);
      case 503:
        throw new ApiError(
          "unavailable",
          text ?? "The service is starting up or temporarily unavailable. Try again in a moment.",
          503,
        );
      default:
        throw new ApiError("server", "Something went wrong on our side. Please try again.", response.status);
    }
  }

  return {
    getMeta: () => request<Meta>("GET", "/meta"),
    getInsights: (filters: { make?: string; city?: string } = {}) => {
      const query = new URLSearchParams();
      if (filters.make) query.set("make", filters.make);
      if (filters.city) query.set("city", filters.city);
      const text = query.toString();
      return request<Insights>("GET", `/insights${text ? `?${text}` : ""}`);
    },
    predict: (body: PredictRequest) => request<PredictResponse>("POST", "/predict", body),
    sendFeedback: (body: FeedbackRequest) => request<FeedbackResponse>("POST", "/feedback", body),
  };
}

export type Api = ReturnType<typeof createApi>;
