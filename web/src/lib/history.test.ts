import { beforeEach, describe, expect, it } from "vitest";
import { addToHistory, loadHistory, MAX_SAVED, searchAndSort, storeHistory } from "./history";
import type { SavedEstimate } from "./history";

function saved(id: string, overrides: Partial<SavedEstimate> = {}): SavedEstimate {
  return {
    id,
    savedAt: "2026-11-01T10:00:00.000Z",
    car: {
      make: "Toyota",
      model_name: "Corolla",
      model_year: 2019,
      mileage: 68_000,
      fuel_type: "Petrol",
      transmission: "Automatic",
      assembly: "Local",
      city: "Lahore",
    },
    price: 5_450_000,
    low: 5_120_000,
    high: 5_780_000,
    confidence: "high",
    modelVersion: "v2.1.0",
    ...overrides,
  };
}

describe("history storage", () => {
  beforeEach(() => window.localStorage.clear());

  it("keeps what was stored across a reload", () => {
    storeHistory([saved("a"), saved("b")]);
    expect(loadHistory().map((s) => s.id)).toEqual(["a", "b"]);
  });

  it("reads damaged or foreign data as an empty history", () => {
    window.localStorage.setItem("askwheels.history.v1", "{broken");
    expect(loadHistory()).toEqual([]);
    window.localStorage.setItem("askwheels.history.v1", JSON.stringify({ not: "a list" }));
    expect(loadHistory()).toEqual([]);
  });

  it("drops entries that are not estimates but keeps the good ones", () => {
    window.localStorage.setItem(
      "askwheels.history.v1",
      JSON.stringify([saved("ok"), { id: "bad" }, null, 7, { ...saved("odd"), confidence: "certain" }]),
    );
    expect(loadHistory().map((s) => s.id)).toEqual(["ok"]);
  });

  it("survives storage being blocked", () => {
    const original = Storage.prototype.getItem;
    Storage.prototype.getItem = () => {
      throw new Error("blocked");
    };
    try {
      expect(loadHistory()).toEqual([]);
    } finally {
      Storage.prototype.getItem = original;
    }
  });
});

describe("addToHistory", () => {
  it("puts the newest first and never keeps two copies of the same estimate", () => {
    const list = addToHistory(addToHistory([], saved("a")), saved("b"));
    expect(list.map((s) => s.id)).toEqual(["b", "a"]);
    expect(addToHistory(list, saved("a")).map((s) => s.id)).toEqual(["a", "b"]);
  });

  it("keeps at most MAX_SAVED, dropping the oldest", () => {
    let list: SavedEstimate[] = [];
    for (let i = 0; i < MAX_SAVED + 5; i++) list = addToHistory(list, saved(`id${i}`));
    expect(list).toHaveLength(MAX_SAVED);
    expect(list[0]?.id).toBe(`id${MAX_SAVED + 4}`);
  });
});

describe("searchAndSort", () => {
  const items = [
    saved("old", {
      savedAt: "2026-10-01T00:00:00Z",
      price: 3_000_000,
      car: { ...saved("x").car, make: "Suzuki", model_name: "Cultus", city: "Karachi", model_year: 2016 },
    }),
    saved("mid", { savedAt: "2026-10-15T00:00:00Z", price: 9_000_000 }),
    saved("new", { savedAt: "2026-11-01T00:00:00Z", price: 5_000_000 }),
  ];

  it("sorts newest first by default, and by price either way", () => {
    expect(searchAndSort(items, "", "newest").map((s) => s.id)).toEqual(["new", "mid", "old"]);
    expect(searchAndSort(items, "", "price-high").map((s) => s.id)).toEqual(["mid", "new", "old"]);
    expect(searchAndSort(items, "", "price-low").map((s) => s.id)).toEqual(["old", "new", "mid"]);
  });

  it("searches make, model, city and year, ignoring case", () => {
    expect(searchAndSort(items, "cultus", "newest").map((s) => s.id)).toEqual(["old"]);
    expect(searchAndSort(items, "KARACHI", "newest").map((s) => s.id)).toEqual(["old"]);
    expect(searchAndSort(items, "2016", "newest").map((s) => s.id)).toEqual(["old"]);
    expect(searchAndSort(items, "corolla", "newest")).toHaveLength(2);
    expect(searchAndSort(items, "nothing", "newest")).toEqual([]);
  });

  it("does not reorder the list it was given", () => {
    const before = items.map((s) => s.id);
    searchAndSort(items, "", "price-high");
    expect(items.map((s) => s.id)).toEqual(before);
  });
});
