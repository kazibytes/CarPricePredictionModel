import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import feedbackResponse from "../../contract/feedback_response.json";
import meta from "../../contract/meta.json";
import predictResponse from "../../contract/predict_response.json";
import validation422 from "../../contract/validation_error_422.json";
import App from "./App";
import { ApiError } from "./api";
import type { Api } from "./api";
import type { Meta, PredictResponse } from "./types";

function makeApi(overrides: Partial<Api> = {}): Api {
  return {
    getMeta: vi.fn(async () => meta as unknown as Meta),
    predict: vi.fn(async () => predictResponse as PredictResponse),
    sendFeedback: vi.fn(async () => feedbackResponse as { feedback_id: string; status: "pending" }),
    ...overrides,
  };
}

const user = userEvent.setup();

async function fillAndEstimate() {
  await screen.findByLabelText("Make");
  await user.type(screen.getByLabelText("Make"), "Toyota");
  await user.type(screen.getByLabelText("Model"), "Corolla");
  await user.type(screen.getByLabelText("Variant (optional)"), "Altis Grande 1.8");
  await user.type(screen.getByLabelText("Model year"), "2018");
  await user.type(screen.getByLabelText("Mileage (km)"), "65000");
  await user.type(screen.getByLabelText(/Engine size/), "1800");
  await user.click(screen.getByRole("radio", { name: "Automatic" }));
  await user.click(screen.getByRole("radio", { name: "Local" }));
  await user.type(screen.getByLabelText("City"), "Lahore");
  await user.type(screen.getByLabelText("Registered in"), "Lahore");
  await user.selectOptions(screen.getByLabelText(/Colour/), "White");
  await user.click(screen.getByRole("button", { name: "Estimate price" }));
}

describe("loading the form", () => {
  beforeEach(() => vi.useFakeTimers({ shouldAdvanceTime: true }));
  afterEach(() => vi.useRealTimers());

  it("tells the user when the server is waking up, then shows the form", async () => {
    let resolve!: (m: Meta) => void;
    const api = makeApi({ getMeta: vi.fn(() => new Promise<Meta>((r) => (resolve = r))) });
    render(<App api={api} />);
    expect(screen.getByRole("status")).toHaveTextContent("Loading the form");
    expect(screen.queryByText(/waking up/)).not.toBeInTheDocument();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(4_500);
    });
    expect(screen.getByText(/waking up/)).toBeInTheDocument();

    await act(async () => resolve(meta as unknown as Meta));
    expect(await screen.findByLabelText("Make")).toBeInTheDocument();
    expect(screen.queryByText(/waking up/)).not.toBeInTheDocument();
  });
});

describe("when the form cannot load", () => {
  it("shows the reason and retries on request", async () => {
    const getMeta = vi
      .fn()
      .mockRejectedValueOnce(new ApiError("unavailable", "The service is starting up.", 503))
      .mockResolvedValueOnce(meta);
    render(<App api={makeApi({ getMeta })} />);
    expect(await screen.findByRole("alert")).toHaveTextContent("The service is starting up.");
    await user.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByLabelText("Make")).toBeInTheDocument();
    expect(getMeta).toHaveBeenCalledTimes(2);
  });
});

describe("estimating", () => {
  it("sends the form as the API contract and shows the estimate, range and notes", async () => {
    const api = makeApi({
      predict: vi.fn(async () => ({ ...predictResponse, warnings: ["Engine size not given."] }) as PredictResponse),
    });
    render(<App api={api} />);
    await fillAndEstimate();

    expect(await screen.findByRole("heading", { name: "Estimated asking price" })).toBeInTheDocument();
    expect(screen.getByText("PKR 5,280,000")).toBeInTheDocument();
    expect(screen.getByText("about 52.8 lakh")).toBeInTheDocument();
    expect(screen.getByRole("img")).toHaveAccessibleName(/PKR 4,830,000 to PKR 5,710,000/);
    expect(screen.getByText(/80% of comparable listings/)).toBeInTheDocument();
    expect(screen.getByText("Engine size not given.")).toBeInTheDocument();
    expect(screen.getByText(/not what they\s+sell for/)).toBeInTheDocument();

    expect(api.predict).toHaveBeenCalledTimes(1);
    const sent = vi.mocked(api.predict).mock.calls[0]?.[0];
    expect(sent).toEqual({
      make: "Toyota",
      model_name: "Corolla",
      variant: "Altis Grande 1.8",
      model_year: 2018,
      mileage: 65_000,
      engine_capacity: 1800,
      fuel_type: "Petrol",
      transmission: "Automatic",
      assembly: "Local",
      city: "Lahore",
      registered_in: "Lahore",
      color: "White",
      client_id: expect.stringMatching(/^web-[0-9a-f]{16}$/),
    });
  });

  it("reuses the same random client id across estimates", async () => {
    const api = makeApi();
    render(<App api={api} />);
    await fillAndEstimate();
    await screen.findByText("PKR 5,280,000");
    await user.click(screen.getByRole("button", { name: "Estimate price" }));
    await waitFor(() => expect(api.predict).toHaveBeenCalledTimes(2));
    const ids = vi.mocked(api.predict).mock.calls.map(([body]) => body.client_id);
    expect(ids[0]).toBe(ids[1]);
  });

  it("shows server-side field errors next to the fields", async () => {
    const detail = validation422.body.detail;
    const fieldErrors = Object.fromEntries(detail.map((d) => [d.loc.at(-1) as string, d.msg]));
    const api = makeApi({
      predict: vi.fn(async () => {
        throw new ApiError("validation", "Please check the highlighted fields.", 422, fieldErrors);
      }),
    });
    render(<App api={api} />);
    await fillAndEstimate();
    expect(await screen.findByText("Input should be greater than or equal to 0")).toBeInTheDocument();
    expect(screen.getByText("Please check the highlighted fields.")).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Estimated asking price" })).not.toBeInTheDocument();
  });

  it.each([
    [new ApiError("network", "Could not reach the server. Check your connection and try again.")],
    [new ApiError("unavailable", "The service is starting up or temporarily unavailable.", 503)],
  ])("explains a failed request (%s) and keeps the form usable", async (error) => {
    const api = makeApi({ predict: vi.fn(async () => Promise.reject(error)) });
    render(<App api={api} />);
    await fillAndEstimate();
    expect(await screen.findByText(error.message)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Estimate price" })).toBeEnabled();
  });
});

describe("when the server asks us to slow down", () => {
  it("tells the user how long to wait and leaves the form usable", async () => {
    const limited = new ApiError(
      "rate_limited",
      "You are sending requests too quickly. Please wait 42 seconds and try again.",
      429,
      {},
      42,
    );
    const predict = vi.fn().mockRejectedValueOnce(limited).mockResolvedValueOnce(predictResponse);
    render(<App api={makeApi({ predict })} />);
    await fillAndEstimate();
    expect(await screen.findByText(/Please wait 42 seconds/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Estimate price" })).toBeEnabled();
    await user.click(screen.getByRole("button", { name: "Estimate price" }));
    expect(await screen.findByText("PKR 5,280,000")).toBeInTheDocument();
  });

  it("explains a refused feedback instead of failing silently", async () => {
    const sendFeedback = vi
      .fn()
      .mockRejectedValue(new ApiError("gone", "This estimate is too old to attach feedback to.", 410));
    render(<App api={makeApi({ sendFeedback })} />);
    await fillAndEstimate();
    await screen.findByRole("heading", { name: "Help improve this tool" });
    await user.type(screen.getByLabelText("Price (PKR)"), "50 lakh");
    await user.click(screen.getByRole("button", { name: "Send feedback" }));
    expect(await screen.findByText(/too old to attach feedback/)).toBeInTheDocument();
  });
});

describe("feedback", () => {
  async function estimated(api: Api) {
    render(<App api={api} />);
    await fillAndEstimate();
    await screen.findByRole("heading", { name: "Help improve this tool" });
  }

  it("sends what the user says the car is worth, understanding lakh", async () => {
    const api = makeApi();
    await estimated(api);
    await user.click(screen.getByRole("radio", { name: "It sold for" }));
    await user.type(screen.getByLabelText("Price (PKR)"), "52 lakh");
    expect(screen.getByText("= PKR 5,200,000")).toBeInTheDocument();
    await user.type(screen.getByLabelText(/Anything else/), "sold in two weeks");
    await user.click(screen.getByRole("button", { name: "Send feedback" }));

    expect(await screen.findByRole("heading", { name: "Thank you!" })).toBeInTheDocument();
    expect(api.sendFeedback).toHaveBeenCalledWith({
      request_id: "req_0bc87a6c2d1241af",
      label_type: "sale_confirmed",
      price_pkr: 5_200_000,
      notes: "sold in two weeks",
      client_id: expect.stringMatching(/^web-/),
    });
  });

  it("defaults to 'I think it is worth' and omits empty notes", async () => {
    const api = makeApi();
    await estimated(api);
    await user.type(screen.getByLabelText("Price (PKR)"), "4800000");
    await user.click(screen.getByRole("button", { name: "Send feedback" }));
    await screen.findByRole("heading", { name: "Thank you!" });
    const sent = vi.mocked(api.sendFeedback).mock.calls[0]?.[0];
    expect(sent).toMatchObject({ label_type: "user_estimate", price_pkr: 4_800_000 });
    expect(sent).not.toHaveProperty("notes");
  });

  it.each(["", "abc", "5000", "9 crore crore", "60 crore"])(
    "rejects an unusable price (%j) without calling the server",
    async (text) => {
      const api = makeApi();
      await estimated(api);
      if (text) await user.type(screen.getByLabelText("Price (PKR)"), text);
      await user.click(screen.getByRole("button", { name: "Send feedback" }));
      expect(await screen.findByText(/Enter a price between/)).toBeInTheDocument();
      expect(api.sendFeedback).not.toHaveBeenCalled();
    },
  );

  it("says so when feedback was already sent for this estimate", async () => {
    const api = makeApi({
      sendFeedback: vi.fn(async () => Promise.reject(new ApiError("conflict", "dup", 409))),
    });
    await estimated(api);
    await user.type(screen.getByLabelText("Price (PKR)"), "50 lakh");
    await user.click(screen.getByRole("button", { name: "Send feedback" }));
    expect(await screen.findByText(/already sent feedback/)).toBeInTheDocument();
  });

  it("lets the user retry when storage is unavailable", async () => {
    const sendFeedback = vi
      .fn()
      .mockRejectedValueOnce(new ApiError("unavailable", "Storage is temporarily unavailable.", 503))
      .mockResolvedValueOnce(feedbackResponse);
    await estimated(makeApi({ sendFeedback }));
    await user.type(screen.getByLabelText("Price (PKR)"), "50 lakh");
    await user.click(screen.getByRole("button", { name: "Send feedback" }));
    expect(await screen.findByText("Storage is temporarily unavailable.")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Send feedback" }));
    expect(await screen.findByRole("heading", { name: "Thank you!" })).toBeInTheDocument();
  });

  it("starts fresh for a new estimate", async () => {
    const second = { ...predictResponse, request_id: "req_1111111111111111", predicted_price: 3_000_000 };
    const predict = vi
      .fn()
      .mockResolvedValueOnce(predictResponse)
      .mockResolvedValueOnce(second);
    await estimated(makeApi({ predict }));
    await user.type(screen.getByLabelText("Price (PKR)"), "50 lakh");
    await user.click(screen.getByRole("button", { name: "Send feedback" }));
    await screen.findByRole("heading", { name: "Thank you!" });

    await user.click(screen.getByRole("button", { name: "Estimate price" }));
    expect(await screen.findByText("PKR 3,000,000")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Help improve this tool" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Thank you!" })).not.toBeInTheDocument();
  });
});
