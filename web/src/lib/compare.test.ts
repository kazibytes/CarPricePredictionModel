import { describe, expect, it } from "vitest";
import type { CarDetails } from "./car";
import { compareRows, differenceSentence } from "./compare";

const A: CarDetails = {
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

const B: CarDetails = {
  ...A,
  make: "Honda",
  model_name: "Civic",
  variant: "Oriel 1.8",
  model_year: 2020,
  mileage: 54_000,
  engine_capacity: 1800,
  registered_in: "Islamabad",
  color: "Grey",
};

describe("compareRows", () => {
  it("lists every detail and marks the ones that differ", () => {
    const rows = compareRows(A, B);
    expect(rows.filter((r) => r.differs).map((r) => r.label)).toEqual([
      "Model",
      "Variant",
      "Model year",
      "Mileage",
      "Registered in",
      "Engine capacity",
      "Color",
    ]);
    expect(rows.filter((r) => !r.differs).map((r) => r.label)).toEqual([
      "City",
      "Engine type",
      "Transmission",
      "Assembly",
    ]);
  });

  it("formats values for reading", () => {
    const byLabel = Object.fromEntries(compareRows(A, B).map((r) => [r.label, r]));
    expect(byLabel["Mileage"]).toMatchObject({ a: "68,000 km", b: "54,000 km" });
    expect(byLabel["Engine capacity"]).toMatchObject({ a: "1,600 cc", b: "1,800 cc" });
  });

  it("says what is missing instead of leaving a blank", () => {
    const bare = { ...A, variant: undefined, engine_capacity: undefined, color: undefined, registered_in: undefined };
    const byLabel = Object.fromEntries(compareRows(bare, A).map((r) => [r.label, r.a]));
    expect(byLabel["Variant"]).toBe("Not given");
    expect(byLabel["Engine capacity"]).toBe("Not given");
    expect(byLabel["Color"]).toBe("Not given");
    expect(byLabel["Registered in"]).toBe("Not registered");
  });

  it("treats identical cars as having no differences", () => {
    expect(compareRows(A, { ...A }).some((r) => r.differs)).toBe(false);
  });
});

describe("differenceSentence", () => {
  it("says which car is estimated higher and by how much", () => {
    expect(differenceSentence(5_450_000, 6_120_000)).toBe(
      "Car B is estimated PKR 6,70,000 (6.7 lacs) more than Car A.",
    );
    expect(differenceSentence(6_120_000, 5_450_000)).toBe(
      "Car A is estimated PKR 6,70,000 (6.7 lacs) more than Car B.",
    );
  });

  it("handles equal prices", () => {
    expect(differenceSentence(3_000_000, 3_000_000)).toBe("Both cars have the same estimated price.");
  });
});
