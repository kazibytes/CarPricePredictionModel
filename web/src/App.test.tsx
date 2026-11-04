import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import feedbackResponse from "../../contract/feedback_response.json";
import insights from "../../contract/insights.json";
import meta from "../../contract/meta.json";
import predictResponse from "../../contract/predict_response.json";
import validation422 from "../../contract/validation_error_422.json";
import App from "./App";
import { ApiError } from "./api";
import type { Api } from "./api";
import type { Insights, Meta, PredictResponse } from "./types";

function makeApi(overrides: Partial<Api> = {}): Api {
  return {
    getMeta: vi.fn(async () => meta as unknown as Meta),
    getInsights: vi.fn(async () => insights as unknown as Insights),
    predict: vi.fn(async () => predictResponse as PredictResponse),
    sendFeedback: vi.fn(async () => feedbackResponse as { feedback_id: string; status: "pending" }),
    ...overrides,
  };
}

const user = userEvent.setup();

function renderApp(api: Api, route = "#/estimate") {
  window.location.hash = route;
  return render(<App api={api} />);
}

async function fillCar() {
  await screen.findByLabelText("Make");
  await user.type(screen.getByLabelText("Make"), "Toyota");
  await user.type(screen.getByLabelText("Model"), "Corolla");
  await user.type(screen.getByLabelText("Variant (optional)"), "Altis Grande 1.8");
  await user.type(screen.getByLabelText("Model year"), "2018");
  await user.type(screen.getByLabelText("Mileage (km)"), "65000");
  await user.type(screen.getByLabelText(/Engine capacity/), "1800");
  await user.click(screen.getByRole("button", { name: "Auto" }));
  await user.click(screen.getByRole("button", { name: "Local" }));
  await user.type(screen.getByLabelText("City"), "Lahore");
  await user.type(screen.getByLabelText("Registered in"), "Lahore");
  await user.selectOptions(screen.getByLabelText(/Color/), "White");
}

async function fillAndEstimate() {
  await fillCar();
  await user.click(screen.getByRole("button", { name: "Estimate price" }));
}

/** The estimate is on screen: the result page. */
async function onResult() {
  return screen.findByRole("heading", { name: /PKR 52,80,000/ });
}

describe("the home page", () => {
  it("states what the model really is, from the server, and offers one clear next step", async () => {
    renderApp(makeApi(), "#/");
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(
      "The fair asking price for any used car in Pakistan.",
    );
    expect(await screen.findByText("62,151")).toBeInTheDocument();
    expect(screen.getByText("5.6%")).toBeInTheDocument();
    expect(screen.getByText("72%")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Estimate a price" })).toHaveAttribute("href", "#/estimate");
  });

  it("does not invent numbers while the server has not answered", () => {
    renderApp(makeApi({ getMeta: vi.fn(() => new Promise<Meta>(() => {})) }), "#/");
    expect(screen.queryByText("62,151")).not.toBeInTheDocument();
    expect(screen.getAllByText("–")).toHaveLength(3);
  });

  it("lists only the pages that exist: no sign-in", () => {
    renderApp(makeApi(), "#/");
    const nav = screen.getByRole("navigation", { name: "Main" });
    expect(within(nav).getAllByRole("link").map((a) => a.textContent)).toEqual([
      "Estimate",
      "Insights",
      "Compare",
      "History",
      "About",
    ]);
    expect(screen.queryByText(/sign in/i)).not.toBeInTheDocument();
  });

  it("moves between pages with the links and marks the current one", async () => {
    renderApp(makeApi(), "#/");
    const nav = screen.getByRole("navigation", { name: "Main" });
    await user.click(within(nav).getByRole("link", { name: "About" }));
    expect(await screen.findByRole("heading", { name: "How the estimate works" })).toBeInTheDocument();
    expect(within(nav).getByRole("link", { name: "About" })).toHaveAttribute("aria-current", "page");
    expect(document.title).toMatch(/How the estimate works/);
  });

  it("sends an unknown address home", () => {
    renderApp(makeApi(), "#/does-not-exist");
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("The fair asking price");
  });
});

describe("loading the form", () => {
  beforeEach(() => vi.useFakeTimers({ shouldAdvanceTime: true }));
  afterEach(() => vi.useRealTimers());

  it("tells the user when the server is waking up, then shows the form", async () => {
    let resolve!: (m: Meta) => void;
    const api = makeApi({ getMeta: vi.fn(() => new Promise<Meta>((r) => (resolve = r))) });
    renderApp(api);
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
    renderApp(makeApi({ getMeta }));
    expect(await screen.findByRole("alert")).toHaveTextContent("The service is starting up.");
    await user.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByLabelText("Make")).toBeInTheDocument();
    expect(getMeta).toHaveBeenCalledTimes(2);
  });
});

describe("estimating", () => {
  it("sends the form as the API contract and shows the result page", async () => {
    const api = makeApi({
      predict: vi.fn(async () => ({ ...predictResponse, warnings: ["Engine size not given."] }) as PredictResponse),
    });
    renderApp(api);
    await fillAndEstimate();

    expect(await onResult()).toBeInTheDocument();
    expect(window.location.hash).toBe("#/result");
    expect(screen.getByText(/52\.8 lacs estimated asking price/)).toBeInTheDocument();
    expect(screen.getByText("High confidence")).toHaveClass("confidence-high");
    expect(screen.getByRole("img", { name: /Typical range PKR 48,30,000 to PKR 57,10,000/ })).toBeInTheDocument();
    expect(screen.getByText(/80% of\s+comparable listings/)).toBeInTheDocument();
    expect(screen.getByText("Engine size not given.")).toBeInTheDocument();
    expect(screen.getByText(/not what they sell\s+for/)).toBeInTheDocument();

    expect(api.predict).toHaveBeenCalledTimes(1);
    expect(vi.mocked(api.predict).mock.calls[0]?.[0]).toEqual({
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

  it("names the car the price is for", async () => {
    renderApp(makeApi());
    await fillAndEstimate();
    await onResult();
    const line = document.querySelector(".car-line") as HTMLElement;
    expect(line).toHaveTextContent("Toyota Corolla Altis Grande 1.8");
    expect(line).toHaveTextContent("2018 · 65,000 km · Lahore · Automatic · White · Local");
  });

  it("shows how long the answer took, the model and what it learned from", async () => {
    renderApp(makeApi());
    await fillAndEstimate();
    await onResult();
    const foot = screen.getByLabelText("About this estimate");
    expect(foot).toHaveTextContent(/Answered in \d+\.\d\ds/);
    expect(foot).toHaveTextContent("Model v1.0.0");
    expect(foot).toHaveTextContent("Learned from 62,151 listings");
  });

  it("shows a medium or low label in plain words, in a different colour", async () => {
    const api = makeApi({ predict: vi.fn(async () => ({ ...predictResponse, confidence: "low" }) as PredictResponse) });
    renderApp(api);
    await fillAndEstimate();
    await onResult();
    expect(screen.getByText("Low confidence")).toHaveClass("confidence-low");
    expect(screen.getByText(/an unusual car or a thin part of the market/)).toBeInTheDocument();
  });

  it("keeps what was typed when the user chooses Edit inputs, and reuses the same client id", async () => {
    const api = makeApi();
    renderApp(api);
    await fillAndEstimate();
    await onResult();
    await user.click(screen.getByRole("link", { name: "Edit inputs" }));
    expect(await screen.findByLabelText("Make")).toHaveValue("Toyota");
    expect(screen.getByLabelText("Mileage (km)")).toHaveValue("65000");
    await user.click(screen.getByRole("button", { name: "Estimate price" }));
    await waitFor(() => expect(api.predict).toHaveBeenCalledTimes(2));
    const ids = vi.mocked(api.predict).mock.calls.map(([body]) => body.client_id);
    expect(ids[0]).toBe(ids[1]);
  });

  it("shows server-side field errors next to the fields and stays on the form", async () => {
    const detail = validation422.body.detail;
    const fieldErrors = Object.fromEntries(detail.map((d) => [d.loc.at(-1) as string, d.msg]));
    const api = makeApi({
      predict: vi.fn(async () => {
        throw new ApiError("validation", "Please check the highlighted fields.", 422, fieldErrors);
      }),
    });
    renderApp(api);
    await fillAndEstimate();
    expect(await screen.findByText("Input should be greater than or equal to 0")).toBeInTheDocument();
    expect(screen.getByText("Please check the highlighted fields.")).toBeInTheDocument();
    expect(window.location.hash).toBe("#/estimate");
  });

  it.each([
    [new ApiError("network", "Could not reach the server. Check your connection and try again.")],
    [new ApiError("unavailable", "The service is starting up or temporarily unavailable.", 503)],
  ])("explains a failed request (%s) and keeps the form usable", async (error) => {
    renderApp(makeApi({ predict: vi.fn(async () => Promise.reject(error)) }));
    await fillAndEstimate();
    expect(await screen.findByText(error.message)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Estimate price" })).toBeEnabled();
  });

  it("tells the user how long to wait when the server asks us to slow down, then lets them retry", async () => {
    const limited = new ApiError(
      "rate_limited",
      "You are sending requests too quickly. Please wait 42 seconds and try again.",
      429,
      {},
      42,
    );
    const predict = vi.fn().mockRejectedValueOnce(limited).mockResolvedValueOnce(predictResponse);
    renderApp(makeApi({ predict }));
    await fillAndEstimate();
    expect(await screen.findByText(/Please wait 42 seconds/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Estimate price" }));
    expect(await onResult()).toBeInTheDocument();
  });

  it("explains that there is nothing to show when the result page is opened without an estimate", () => {
    renderApp(makeApi(), "#/result");
    expect(screen.getByRole("heading", { name: "No estimate yet" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Estimate a price" })).toHaveAttribute("href", "#/estimate");
  });
});

describe("feedback", () => {
  async function estimated(api: Api) {
    renderApp(api);
    await fillAndEstimate();
    await screen.findByRole("heading", { name: "Help improve this tool" });
  }

  it("sends what the user says the car is worth, understanding lakh", async () => {
    const api = makeApi();
    await estimated(api);
    await user.click(screen.getByRole("radio", { name: "It sold for" }));
    await user.type(screen.getByLabelText("Price (PKR)"), "52 lakh");
    expect(screen.getByText("= PKR 52,00,000")).toBeInTheDocument();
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
    const api = makeApi({ sendFeedback: vi.fn(async () => Promise.reject(new ApiError("conflict", "dup", 409))) });
    await estimated(api);
    await user.type(screen.getByLabelText("Price (PKR)"), "50 lakh");
    await user.click(screen.getByRole("button", { name: "Send feedback" }));
    expect(await screen.findByText(/already sent feedback/)).toBeInTheDocument();
  });

  it("explains a refused feedback instead of failing silently", async () => {
    const sendFeedback = vi
      .fn()
      .mockRejectedValue(new ApiError("gone", "This estimate is too old to attach feedback to.", 410));
    await estimated(makeApi({ sendFeedback }));
    await user.type(screen.getByLabelText("Price (PKR)"), "50 lakh");
    await user.click(screen.getByRole("button", { name: "Send feedback" }));
    expect(await screen.findByText(/too old to attach feedback/)).toBeInTheDocument();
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
    const predict = vi.fn().mockResolvedValueOnce(predictResponse).mockResolvedValueOnce(second);
    await estimated(makeApi({ predict }));
    await user.type(screen.getByLabelText("Price (PKR)"), "50 lakh");
    await user.click(screen.getByRole("button", { name: "Send feedback" }));
    await screen.findByRole("heading", { name: "Thank you!" });

    await user.click(screen.getByRole("link", { name: "Edit inputs" }));
    await user.click(await screen.findByRole("button", { name: "Estimate price" }));
    expect(await screen.findByRole("heading", { name: /PKR 30,00,000/ })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Help improve this tool" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Thank you!" })).not.toBeInTheDocument();
  });
});

describe("history, kept in this browser", () => {
  it("saves an estimate, lists it, and keeps it across a reload", async () => {
    renderApp(makeApi());
    await fillAndEstimate();
    await onResult();
    await user.click(screen.getByRole("button", { name: "Save to history" }));
    expect(screen.getByRole("link", { name: "Saved · view history" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Save to history" })).not.toBeInTheDocument();

    await user.click(screen.getByRole("link", { name: "Saved · view history" }));
    const list = await screen.findByRole("list", { name: "Saved estimates" });
    expect(within(list).getByRole("heading", { name: "Toyota Corolla Altis Grande 1.8" })).toBeInTheDocument();
    expect(within(list).getByText("PKR 52,80,000")).toBeInTheDocument();
    expect(within(list).getByText("52.8 lacs")).toBeInTheDocument();
    expect(within(list).getByText("65,000 km")).toBeInTheDocument();

    // a fresh visit reads it from the browser
    document.body.innerHTML = "";
    renderApp(makeApi(), "#/history");
    expect(await screen.findByRole("heading", { name: "Toyota Corolla Altis Grande 1.8" })).toBeInTheDocument();
  });

  it("saving twice keeps one copy", async () => {
    renderApp(makeApi());
    await fillAndEstimate();
    await onResult();
    await user.click(screen.getByRole("button", { name: "Save to history" }));
    expect(JSON.parse(window.localStorage.getItem("askwheels.history.v1") ?? "[]")).toHaveLength(1);
    expect(screen.queryByRole("button", { name: "Save to history" })).not.toBeInTheDocument();
  });

  it("starts empty with a way forward, and searches, removes and clears", async () => {
    const empty = renderApp(makeApi(), "#/history");
    expect(screen.getByText(/Nothing saved yet/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Estimate a price" })).toBeInTheDocument();
    empty.unmount();

    renderApp(makeApi());
    await fillAndEstimate();
    await onResult();
    await user.click(screen.getByRole("button", { name: "Save to history" }));
    await user.click(screen.getByRole("link", { name: "Saved · view history" }));

    await user.type(await screen.findByLabelText("Search saved estimates"), "civic");
    expect(screen.getByText(/No saved estimate matches “civic”/)).toBeInTheDocument();
    await user.clear(screen.getByLabelText("Search saved estimates"));
    await user.type(screen.getByLabelText("Search saved estimates"), "lahore");
    expect(screen.getByRole("heading", { name: "Toyota Corolla Altis Grande 1.8" })).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /Remove Toyota Corolla/ }));
    expect(screen.getByText(/Nothing saved yet/)).toBeInTheDocument();
    expect(JSON.parse(window.localStorage.getItem("askwheels.history.v1") ?? "[]")).toEqual([]);
  });

  it("says plainly that there are no accounts", () => {
    renderApp(makeApi(), "#/history");
    expect(screen.getByText(/kept in this browser only: there are no accounts/)).toBeInTheDocument();
  });
});

describe("compare", () => {
  const second = {
    ...predictResponse,
    request_id: "req_2222222222222222",
    predicted_price: 6_120_000,
    price_low: 5_700_000,
    price_high: 6_500_000,
    confidence: "medium",
  } as PredictResponse;

  it("starts from the estimate on screen and asks for a second car", async () => {
    renderApp(makeApi());
    await fillAndEstimate();
    await onResult();
    await user.click(screen.getByRole("button", { name: "Compare" }));

    expect(window.location.hash).toBe("#/compare");
    const a = screen.getByRole("region", { name: "Car A" });
    expect(within(a).getByText("PKR 52,80,000")).toBeInTheDocument();
    expect(within(a).getByText(/52\.8 lacs · High confidence/)).toBeInTheDocument();
    const b = screen.getByRole("region", { name: "Car B" });
    expect(within(b).getByRole("heading", { name: "Choose a car" })).toBeInTheDocument();
  });

  it("estimates the second car, then shows the difference and the spec table", async () => {
    const predict = vi.fn().mockResolvedValueOnce(predictResponse).mockResolvedValueOnce(second);
    renderApp(makeApi({ predict }));
    await fillAndEstimate();
    await onResult();
    await user.click(screen.getByRole("button", { name: "Compare" }));
    await user.click(within(screen.getByRole("region", { name: "Car B" })).getByRole("button", { name: "Estimate a car" }));

    expect(await screen.findByRole("heading", { name: "Estimate car B" })).toBeInTheDocument();
    await user.clear(screen.getByLabelText("Mileage (km)"));
    await user.type(screen.getByLabelText("Mileage (km)"), "40000");
    await user.click(screen.getByRole("button", { name: "Estimate price" }));

    expect(await screen.findByText("Car B is estimated PKR 8,40,000 (8.4 lacs) more than Car A.")).toBeInTheDocument();
    expect(window.location.hash).toBe("#/compare");
    const table = screen.getByRole("table");
    const mileage = within(table).getByRole("row", { name: /Mileage/ });
    expect(within(mileage).getAllByRole("cell").map((c) => c.textContent)).toEqual(["65,000 km", "40,000 km"]);
    expect(within(mileage).getAllByRole("cell")[1]).toHaveClass("differs");
    expect(within(within(table).getByRole("row", { name: /City/ })).getAllByRole("cell")[1]).not.toHaveClass("differs");
  });

  it("can take the second car from saved estimates, and lets the user change a car", async () => {
    window.localStorage.setItem(
      "askwheels.history.v1",
      JSON.stringify([
        {
          id: "req_saved",
          savedAt: "2026-10-30T10:00:00.000Z",
          car: {
            make: "Honda",
            model_name: "Civic",
            model_year: 2020,
            mileage: 54_000,
            fuel_type: "Petrol",
            transmission: "Automatic",
            assembly: "Local",
            city: "Lahore",
          },
          price: 6_120_000,
          low: 5_700_000,
          high: 6_500_000,
          confidence: "medium",
          modelVersion: "v1.0.0",
        },
      ]),
    );
    renderApp(makeApi());
    await fillAndEstimate();
    await onResult();
    await user.click(screen.getByRole("button", { name: "Compare" }));
    const b = screen.getByRole("region", { name: "Car B" });
    await user.click(within(b).getByRole("button", { name: "Pick an estimate you made" }));
    await user.click(within(b).getByRole("button", { name: /Honda Civic/ }));

    expect(screen.getByText("Car B is estimated PKR 8,40,000 (8.4 lacs) more than Car A.")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Change car B" }));
    expect(within(screen.getByRole("region", { name: "Car B" })).getByRole("heading", { name: "Choose a car" })).toBeInTheDocument();
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
  });

  it("starts a comparison from a saved estimate", async () => {
    window.localStorage.setItem(
      "askwheels.history.v1",
      JSON.stringify([
        {
          id: "req_saved",
          savedAt: "2026-10-30T10:00:00.000Z",
          car: {
            make: "Suzuki",
            model_name: "Cultus",
            model_year: 2016,
            mileage: 70_000,
            fuel_type: "Petrol",
            transmission: "Manual",
            assembly: "Local",
            city: "Lahore",
          },
          price: 1_750_000,
          low: 1_600_000,
          high: 1_900_000,
          confidence: "high",
          modelVersion: "v1.0.0",
        },
      ]),
    );
    renderApp(makeApi(), "#/history");
    await user.click(await screen.findByRole("button", { name: "Compare" }));
    expect(window.location.hash).toBe("#/compare");
    expect(within(screen.getByRole("region", { name: "Car A" })).getByText("PKR 17,50,000")).toBeInTheDocument();
  });
});

describe("about", () => {
  it("fills the facts from the server and explains the confidence label", async () => {
    renderApp(makeApi(), "#/about");
    const facts = await screen.findByRole("table");
    await waitFor(() => expect(within(facts).getByText("62,151")).toBeInTheDocument());
    expect(within(facts).getByText("5.6%")).toBeInTheDocument();
    expect(within(facts).getByText("72%")).toBeInTheDocument();
    expect(within(facts).getByText("v1.0.0")).toBeInTheDocument();
    expect(within(facts).getByText(/PakWheels listings, September–October 2026/)).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Reading the confidence label" })).toBeInTheDocument();
    expect(screen.getByText("It is a label, not a probability.")).toBeInTheDocument();
  });

  it("carries the privacy statement and says that nothing is shared with third parties", () => {
    renderApp(makeApi(), "#/about");
    const privacy = screen.getByRole("heading", { name: "Privacy" }).closest("section") as HTMLElement;
    expect(privacy).toHaveTextContent(/There are no accounts/);
    expect(privacy).toHaveTextContent(/no requests to third parties/);
    expect(privacy).toHaveTextContent(/stay in this browser only/);
  });

  it("shows dashes rather than made-up numbers before the server has answered", () => {
    renderApp(makeApi({ getMeta: vi.fn(() => new Promise<Meta>(() => {})) }), "#/about");
    const row = screen.getByRole("row", { name: /Listings in training data/ });
    expect(within(row).getByText("–")).toBeInTheDocument();
  });
});

describe("against a server that predates the redesign", () => {
  const { confidence: _confidence, ...oldPrediction } = predictResponse;
  const { model_info: _info, ...oldMeta } = meta;
  const oldApi = () =>
    makeApi({
      getMeta: vi.fn(async () => oldMeta as unknown as Meta),
      predict: vi.fn(async () => oldPrediction as unknown as PredictResponse),
    });

  it("still estimates, and simply shows no confidence label", async () => {
    renderApp(oldApi());
    await fillAndEstimate();
    expect(await onResult()).toBeInTheDocument();
    expect(screen.queryByText(/confidence/)).not.toBeInTheDocument();
    expect(screen.getByText(/52\.8 lacs estimated asking price/)).toBeInTheDocument();
    expect(screen.getByText(/The range covers 80% of\s+comparable listings\./)).toBeInTheDocument();
  });

  it("shows dashes for the model facts instead of failing", async () => {
    renderApp(oldApi(), "#/");
    await waitFor(() => expect(screen.getAllByText("–")).toHaveLength(3));
    expect(screen.getByRole("heading", { level: 1 })).toBeInTheDocument();
  });

  it("can still save and compare an estimate without a label", async () => {
    renderApp(oldApi());
    await fillAndEstimate();
    await onResult();
    await user.click(screen.getByRole("button", { name: "Save to history" }));
    await user.click(screen.getByRole("link", { name: "Saved · view history" }));
    expect(await screen.findByRole("heading", { name: "Toyota Corolla Altis Grande 1.8" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Compare" }));
    expect(within(screen.getByRole("region", { name: "Car A" })).getByText(/52\.8 lacs$/)).toBeInTheDocument();
  });
});

describe("what moved the price, the year trend and similar listings", () => {
  async function estimatedPage(api: Api = makeApi()) {
    renderApp(api);
    await fillAndEstimate();
    await onResult();
  }

  it("lists the details that moved the price, biggest first, with signed effects in lacs", async () => {
    await estimatedPage();
    const section = screen.getByRole("heading", { name: "What moved the price" }).closest("section") as HTMLElement;
    const rows = within(section).getAllByRole("listitem");
    expect(rows.map((r) => r.querySelector(".factor-label")?.textContent)).toEqual([
      "Model year 2018",
      "Toyota Corolla Altis Grande 1.8",
      "Automatic transmission",
      "Engine 1,800 cc",
      "Mileage 65,000 km",
      "Local assembly",
    ]);
    expect(within(rows[0] as HTMLElement).getByText("+11.1 lacs")).toHaveClass("up");
    expect(within(rows[4] as HTMLElement).getByText("−1.1 lacs")).toHaveClass("down");
    expect(section).toHaveTextContent("do not add up");
    expect(section).toHaveTextContent("A typical listing in the data is PKR 30,14,000.");
  });

  it("shows the median price by model year for this model, with the car's own year highlighted", async () => {
    await estimatedPage();
    const heading = screen.getByRole("heading", { name: "Price by model year · Toyota Corolla" });
    const section = heading.closest("section") as HTMLElement;
    expect(within(section).getAllByRole("img")).toHaveLength(4);
    expect(within(section).getByRole("img", { name: /2018: median PKR 45,00,000 \(45 lacs\), 564 listings/ })).toHaveClass(
      "teal",
    );
    expect(within(section).getByRole("img", { name: /2017/ })).not.toHaveClass("teal");
    expect(section).toHaveTextContent("September–October 2026");
  });

  it("gives statistics of similar listings and places the estimate against them", async () => {
    await estimatedPage();
    const section = screen.getByRole("heading", { name: "Similar listings in the data" }).closest("section") as HTMLElement;
    expect(section).toHaveTextContent("1,720 listings of the Toyota Corolla with a model year from 2017 to 2019");
    expect(within(section).getByText("41 lacs to 49.5 lacs")).toBeInTheDocument();
    expect(within(section).getByText("45 lacs")).toBeInTheDocument();
    expect(within(section).getByText("17% above the median")).toBeInTheDocument();
  });

  it("leaves out whatever the server did not send, rather than showing empty boxes", async () => {
    const thin = { ...predictResponse, factors: [], year_trend: [], similar: null, typical_price: null };
    await estimatedPage(makeApi({ predict: vi.fn(async () => thin as unknown as PredictResponse) }));
    expect(screen.queryByRole("heading", { name: "What moved the price" })).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: /Price by model year/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Similar listings in the data" })).not.toBeInTheDocument();
  });

  it("needs at least two years before it draws a trend", async () => {
    const one = { ...predictResponse, year_trend: [{ year: 2018, median: 4_500_000, n: 564 }] };
    await estimatedPage(makeApi({ predict: vi.fn(async () => one as unknown as PredictResponse) }));
    expect(screen.queryByRole("heading", { name: /Price by model year/ })).not.toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "What moved the price" })).toBeInTheDocument();
  });
});

describe("comparing with the reasons", () => {
  it("explains most of the gap in words when both estimates carry their effects", async () => {
    const cheaper = { ...predictResponse, request_id: "req_aaaaaaaaaaaaaaaa", predicted_price: 4_000_000 };
    const dearer = {
      ...predictResponse,
      request_id: "req_bbbbbbbbbbbbbbbb",
      predicted_price: 6_000_000,
      factors: [
        { field: "year", effect_pkr: 1_310_000 },
        { field: "model", effect_pkr: 1_350_000 },
        { field: "engine", effect_pkr: 700_000 },
        { field: "transmission", effect_pkr: 680_000 },
        { field: "mileage", effect_pkr: -110_000 },
        { field: "assembly", effect_pkr: -90_000 },
      ],
    };
    const predict = vi.fn().mockResolvedValueOnce(cheaper).mockResolvedValueOnce(dearer);
    renderApp(makeApi({ predict }));
    await fillAndEstimate();
    await screen.findByRole("heading", { name: /PKR 40,00,000/ });
    await user.click(screen.getByRole("button", { name: "Compare" }));
    await user.click(within(screen.getByRole("region", { name: "Car B" })).getByRole("button", { name: "Estimate a car" }));
    await user.click(await screen.findByRole("button", { name: "Estimate price" }));

    const summary = await screen.findByRole("status");
    expect(summary).toHaveTextContent(
      "Car B is estimated PKR 20,00,000 (20 lacs) more than Car A — mostly model (+4 lacs) and model year (+2 lacs).",
    );
  });
});

describe("market insights", () => {
  it("shows the market at a glance with real numbers from the server", async () => {
    renderApp(makeApi(), "#/insights");
    expect(await screen.findByRole("heading", { name: "Market insights" })).toBeInTheDocument();
    expect(await screen.findByText("48.5 lacs")).toBeInTheDocument();
    expect(screen.getByText("98,700 km")).toBeInTheDocument();
    expect(screen.getByText("62%")).toBeInTheDocument();
    expect(screen.getByText(/Asking prices across 19,389 listings/)).toBeInTheDocument();
    const cities = screen.getByRole("list", { name: "Median asking price by city" });
    expect(within(cities).getAllByRole("listitem").map((li) => li.querySelector(".bar-label")?.textContent)).toEqual([
      "Islamabad",
      "Lahore",
      "Karachi",
    ]);
    expect(screen.getByText(/September–October 2026: 68,900 listings in all/)).toBeInTheDocument();
  });

  it("refetches with the filter the user picks", async () => {
    const api = makeApi();
    renderApp(api, "#/insights");
    await screen.findByText("48.5 lacs");
    expect(api.getInsights).toHaveBeenLastCalledWith({ make: undefined, city: undefined });

    await user.click(screen.getByRole("button", { name: "Suzuki" }));
    await waitFor(() => expect(api.getInsights).toHaveBeenLastCalledWith({ make: "Suzuki", city: undefined }));
    expect(screen.getByRole("button", { name: "Suzuki" })).toHaveAttribute("aria-pressed", "true");

    await user.selectOptions(screen.getByLabelText("City"), "Karachi");
    await waitFor(() => expect(api.getInsights).toHaveBeenLastCalledWith({ make: "Suzuki", city: "Karachi" }));

    await user.click(screen.getByRole("button", { name: "All makes" }));
    await waitFor(() => expect(api.getInsights).toHaveBeenLastCalledWith({ make: undefined, city: "Karachi" }));
  });

  it("says plainly when a combination has too few listings, and recovers", async () => {
    const getInsights = vi
      .fn()
      .mockResolvedValueOnce(insights)
      .mockRejectedValueOnce(new ApiError("not_found", "Not enough listings for this combination.", 404))
      .mockResolvedValue(insights);
    renderApp(makeApi({ getInsights }), "#/insights");
    await screen.findByText("48.5 lacs");
    await user.click(screen.getByRole("button", { name: "Honda" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/not enough listings for this combination/);
    await user.click(screen.getByRole("button", { name: "All makes" }));
    expect(await screen.findByText("48.5 lacs")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("shows a failure to load and keeps the filters usable", async () => {
    const getInsights = vi.fn().mockRejectedValue(new ApiError("network", "Could not reach the server."));
    renderApp(makeApi({ getInsights }), "#/insights");
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not reach the server.");
    expect(screen.getByRole("button", { name: "All makes" })).toBeEnabled();
  });

  it("leaves out the make shares when the view is already one make", async () => {
    renderApp(makeApi(), "#/insights");
    await screen.findByText("48.5 lacs");
    expect(screen.queryByRole("heading", { name: "Listings by make" })).not.toBeInTheDocument(); // the fixture is a Toyota view
  });

  it("is reachable from the navigation", async () => {
    renderApp(makeApi(), "#/");
    await user.click(within(screen.getByRole("navigation", { name: "Main" })).getByRole("link", { name: "Insights" }));
    expect(await screen.findByRole("heading", { name: "Market insights" })).toBeInTheDocument();
  });
});
