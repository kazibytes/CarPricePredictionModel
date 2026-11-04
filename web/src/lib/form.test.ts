import { describe, expect, it } from "vitest";
import meta from "../../../contract/meta.json";
import type { Meta } from "../types";
import { buildRequest, EMPTY_FORM, validate } from "./form";
import type { FormState } from "./form";

const META = meta as unknown as Meta;

const VALID: FormState = {
  ...EMPTY_FORM,
  make: " Toyota ",
  model_name: "Corolla",
  model_year: "2018",
  mileage: "65,000",
  transmission: "Automatic",
  assembly: "Local",
  city: "Lahore",
  registered_in: "Lahore",
};

describe("validate", () => {
  it("accepts a complete form", () => {
    expect(validate(VALID, META)).toEqual({});
  });

  it("flags every missing required field", () => {
    expect(Object.keys(validate(EMPTY_FORM, META)).sort()).toEqual(
      ["assembly", "city", "make", "mileage", "model_name", "model_year", "registered_in", "transmission"].sort(),
    );
  });

  it.each([
    [{ model_year: "1949" }, "model_year"],
    [{ model_year: "2027" }, "model_year"],
    [{ model_year: "20x8" }, "model_year"],
    [{ mileage: "-1" }, "mileage"],
    [{ mileage: "1000000" }, "mileage"],
    [{ engine_capacity: "100" }, "engine_capacity"],
    [{ engine_capacity: "9000" }, "engine_capacity"],
  ])("rejects %j", (patch, field) => {
    expect(validate({ ...VALID, ...patch }, META)).toHaveProperty(field);
  });

  it("does not require a registration city for unregistered cars", () => {
    expect(validate({ ...VALID, registered_in: "", unregistered: true }, META)).toEqual({});
  });

  it("states the mileage limit with thousands separators", () => {
    expect(validate({ ...VALID, mileage: "x" }, META).mileage).toContain("999,998");
  });
});

describe("buildRequest", () => {
  it("trims, parses numbers and sends only what was filled in", () => {
    expect(buildRequest(VALID, "web-abc")).toEqual({
      make: "Toyota",
      model_name: "Corolla",
      model_year: 2018,
      mileage: 65_000,
      fuel_type: "Petrol",
      transmission: "Automatic",
      assembly: "Local",
      city: "Lahore",
      registered_in: "Lahore",
      client_id: "web-abc",
    });
  });

  it("adds optional fields when present and omits registration for unregistered cars", () => {
    const request = buildRequest(
      { ...VALID, variant: " Altis ", engine_capacity: "1,800", color: "White", unregistered: true },
      "web-abc",
    );
    expect(request).toMatchObject({ variant: "Altis", engine_capacity: 1800, color: "White" });
    expect(request).not.toHaveProperty("registered_in");
  });
});
