import { act, renderHook, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { navigate, parseHash, ROUTES, TITLES, useRoute } from "./router";

describe("parseHash", () => {
  it("reads known routes with or without the leading #", () => {
    expect(parseHash("#/estimate")).toBe("/estimate");
    expect(parseHash("/compare")).toBe("/compare");
    expect(parseHash("#/history?x=1")).toBe("/history");
  });

  it("sends an empty or unknown hash home", () => {
    expect(parseHash("")).toBe("/");
    expect(parseHash("#")).toBe("/");
    expect(parseHash("#/nonsense")).toBe("/");
    expect(parseHash("#main")).toBe("/");
  });

  it("has a title for every route", () => {
    for (const route of ROUTES) expect(TITLES[route]).toMatch(/AskWheels/);
  });
});

describe("useRoute", () => {
  it("follows the hash of the address bar, including the back button", async () => {
    const { result } = renderHook(() => useRoute());
    expect(result.current).toBe("/");

    act(() => navigate("/about"));
    await waitFor(() => expect(result.current).toBe("/about"));

    act(() => {
      window.location.hash = "#/history";
    });
    await waitFor(() => expect(result.current).toBe("/history"));
  });
});
