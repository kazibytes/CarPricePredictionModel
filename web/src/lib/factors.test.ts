import { describe, expect, it } from "vitest";
import type { CarDetails } from "./car";
import { barPercent, factorLabel, formatEffect, shownFactors, topDrivers } from "./factors";
import type { Factor } from "../types";

const CAR: CarDetails = {
  make: "Toyota",
  model_name: "Corolla",
  variant: "Altis 1.6",
  model_year: 2019,
  mileage: 68_000,
  fuel_type: "Petrol",
  engine_capacity: 1600,
  transmission: "Automatic",
  assembly: "Local",
  city: "Lahore",
  registered_in: "Lahore",
  color: "White",
};

describe("factorLabel", () => {
  it("names each detail with this car's own value", () => {
    expect(factorLabel("model", CAR)).toBe("Toyota Corolla Altis 1.6");
    expect(factorLabel("year", CAR)).toBe("Model year 2019");
    expect(factorLabel("mileage", CAR)).toBe("Mileage 68,000 km");
    expect(factorLabel("engine", CAR)).toBe("Engine 1,600 cc");
    expect(factorLabel("transmission", CAR)).toBe("Automatic transmission");
    expect(factorLabel("assembly", CAR)).toBe("Local assembly");
    expect(factorLabel("city", CAR)).toBe("Listed in Lahore");
    expect(factorLabel("registered", CAR)).toBe("Registered in Lahore");
    expect(factorLabel("color", CAR)).toBe("White color");
  });

  it("says so when a detail was not given, instead of printing 'undefined'", () => {
    const bare = { ...CAR, engine_capacity: undefined, registered_in: undefined, color: undefined };
    expect(factorLabel("engine", bare)).toBe("Engine size not given");
    expect(factorLabel("registered", bare)).toBe("Not registered");
    expect(factorLabel("color", bare)).toBe("Color not given");
  });

  it("names the fuel when it is not petrol", () => {
    expect(factorLabel("engine", { ...CAR, fuel_type: "Hybrid" })).toBe("Hybrid engine, 1,600 cc");
    expect(factorLabel("engine", { ...CAR, fuel_type: "Unknown", engine_capacity: undefined })).toBe(
      "Not sure engine, size not given",
    );
  });
});

describe("formatEffect", () => {
  it("signs the effect and writes it in lacs, with a real minus sign", () => {
    expect(formatEffect(420_000)).toBe("+4.2 lacs");
    expect(formatEffect(-110_000)).toBe("−1.1 lacs");
    expect(formatEffect(85_000)).toBe("+85 thousand");
    expect(formatEffect(-2_500_000)).toBe("−25 lacs");
  });
});

describe("shownFactors", () => {
  const factors: Factor[] = [
    { field: "city", effect_pkr: -30_000 },
    { field: "year", effect_pkr: 1_110_000 },
    { field: "color", effect_pkr: 500 },
    { field: "mileage", effect_pkr: -170_000 },
    { field: "model", effect_pkr: 950_000 },
  ];

  it("puts the biggest effect first, whichever way it points, and drops what rounds to nothing", () => {
    expect(shownFactors(factors).map((f) => f.field)).toEqual(["year", "model", "mileage", "city"]);
  });

  it("shows at most the limit and tolerates a server that sent nothing", () => {
    expect(shownFactors(factors, 2).map((f) => f.field)).toEqual(["year", "model"]);
    expect(shownFactors(undefined)).toEqual([]);
    expect(shownFactors([])).toEqual([]);
  });

  it("does not reorder the list it was given", () => {
    const before = factors.map((f) => f.field);
    shownFactors(factors);
    expect(factors.map((f) => f.field)).toEqual(before);
  });
});

describe("barPercent", () => {
  it("scales to the largest effect and survives an empty chart", () => {
    expect(barPercent(500_000, 1_000_000)).toBe(50);
    expect(barPercent(-1_000_000, 1_000_000)).toBe(100);
    expect(barPercent(5, 0)).toBe(0);
    expect(barPercent(2_000_000, 1_000_000)).toBe(100);
  });
});

describe("topDrivers", () => {
  const a: Factor[] = [
    { field: "year", effect_pkr: 400_000 },
    { field: "engine", effect_pkr: 100_000 },
    { field: "mileage", effect_pkr: -150_000 },
    { field: "city", effect_pkr: 20_000 },
  ];
  const b: Factor[] = [
    { field: "year", effect_pkr: 610_000 },
    { field: "engine", effect_pkr: 490_000 },
    { field: "mileage", effect_pkr: -140_000 },
    { field: "city", effect_pkr: 15_000 },
  ];

  it("names the details that explain most of the gap, in the direction of the gap", () => {
    const gap = 670_000;
    expect(topDrivers(a, b, gap)).toEqual([
      { name: "engine", delta: 390_000 },
      { name: "model year", delta: 210_000 },
    ]);
  });

  it("looks at the opposite details when the second car is the cheaper one", () => {
    expect(topDrivers(b, a, -670_000).map((d) => d.name)).toEqual(["engine", "model year"]);
  });

  it("says nothing when either car's effects are unknown or the prices are equal", () => {
    expect(topDrivers(undefined, b, 100)).toEqual([]);
    expect(topDrivers(a, [], 100)).toEqual([]);
    expect(topDrivers(a, b, 0)).toEqual([]);
  });

  it("ignores details that moved against the gap or hardly at all", () => {
    const names = topDrivers(a, b, 670_000, 9).map((d) => d.name);
    expect(names).not.toContain("city");
    expect(names).not.toContain("mileage");
  });
});
