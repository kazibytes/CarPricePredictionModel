import { describe, expect, it, vi } from "vitest";
import feedbackRequest from "../../contract/feedback_request.json";
import feedbackResponse from "../../contract/feedback_response.json";
import meta from "../../contract/meta.json";
import predictRequest from "../../contract/predict_request.json";
import predictResponse from "../../contract/predict_response.json";
import validation422 from "../../contract/validation_error_422.json";
import { ApiError, createApi } from "./api";
import type { FeedbackRequest, PredictRequest } from "./types";

function respond(status: number, body: unknown): typeof fetch {
  return vi.fn(async () => new Response(JSON.stringify(body), { status })) as unknown as typeof fetch;
}

describe("api client", () => {
  it("GETs /meta from the configured base URL (trailing slash tolerated)", async () => {
    const fetchMock = respond(200, meta);
    const api = createApi("https://api.example.com/", fetchMock);
    await expect(api.getMeta()).resolves.toEqual(meta);
    expect(fetchMock).toHaveBeenCalledWith(
      "https://api.example.com/meta",
      expect.objectContaining({ method: "GET" }),
    );
  });

  it("uses same-origin paths when no base URL is set", async () => {
    const fetchMock = respond(200, meta);
    await createApi("", fetchMock).getMeta();
    expect(vi.mocked(fetchMock).mock.calls[0]?.[0]).toBe("/meta");
  });

  it("POSTs predict as JSON and returns the typed response", async () => {
    const fetchMock = respond(200, predictResponse);
    const result = await createApi("", fetchMock).predict(predictRequest as PredictRequest);
    expect(result.predicted_price).toBe(5_280_000);
    const [, init] = vi.mocked(fetchMock).mock.calls[0] as [string, RequestInit];
    expect(init.method).toBe("POST");
    expect(new Headers(init.headers).get("Content-Type")).toBe("application/json");
    expect(JSON.parse(init.body as string)).toEqual(predictRequest);
  });

  it("POSTs feedback", async () => {
    const result = await createApi("", respond(201, feedbackResponse)).sendFeedback(
      feedbackRequest as FeedbackRequest,
    );
    expect(result.feedback_id).toMatch(/^fb_/);
  });

  it("maps a real 422 body to per-field errors", async () => {
    const error = await createApi("", respond(422, validation422.body))
      .predict(predictRequest as PredictRequest)
      .catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    const apiError = error as ApiError;
    expect(apiError.kind).toBe("validation");
    expect(Object.keys(apiError.fieldErrors).sort()).toEqual(["mileage", "model_year"]);
  });

  it.each([
    [404, "not_found"],
    [409, "conflict"],
    [503, "unavailable"],
    [500, "server"],
  ])("maps HTTP %i to kind %s", async (status, kind) => {
    const error = await createApi("", respond(status, { detail: "x" }))
      .sendFeedback(feedbackRequest as FeedbackRequest)
      .catch((e: unknown) => e);
    expect((error as ApiError).kind).toBe(kind);
    expect((error as ApiError).status).toBe(status);
  });

  it("does not leak a server's non-JSON error page", async () => {
    const fetchMock = vi.fn(async () => new Response("<html>boom</html>", { status: 502 }));
    const error = await createApi("", fetchMock as unknown as typeof fetch)
      .getMeta()
      .catch((e: unknown) => e);
    expect((error as ApiError).kind).toBe("server");
    expect((error as ApiError).message).not.toContain("boom");
  });

  it("reports network failures", async () => {
    const fetchMock = vi.fn(async () => {
      throw new TypeError("Failed to fetch");
    });
    const error = await createApi("", fetchMock as unknown as typeof fetch)
      .getMeta()
      .catch((e: unknown) => e);
    expect((error as ApiError).kind).toBe("network");
  });
});
