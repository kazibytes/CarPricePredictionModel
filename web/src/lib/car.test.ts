import { describe, expect, it } from "vitest";
import { carTitle, fuelLabel, summaryLine, toCarDetails } from "./car";
import type { CarDetails } from "./car";

const CAR: CarDetails = {
  make: "Toyota",
  model_name: "Corolla",
  variant: "Altis 1.6",
  model_year: 2019,
  mileage: 68_000,
  fuel_type: "Petrol",
  transmission: "Automatic",
  assembly: "Local",
  city: "Lahore",
  color: "White",
};

describe("car descriptions", () => {
  it("builds the title from make, model and variant", () => {
    expect(carTitle(CAR)).toBe("Toyota Corolla Altis 1.6");
    expect(carTitle({ ...CAR, variant: undefined })).toBe("Toyota Corolla");
    expect(carTitle({ ...CAR, variant: "  " })).toBe("Toyota Corolla");
  });

  it("builds the summary line and leaves out what was not given", () => {
    expect(summaryLine(CAR)).toBe("2019 · 68,000 km · Lahore · Automatic · White · Local");
    expect(summaryLine({ ...CAR, color: undefined })).toBe("2019 · 68,000 km · Lahore · Automatic · Local");
  });

  it("keeps the client id out of what is remembered about a car", () => {
    const details = toCarDetails({
      make: "Honda",
      model_name: "Civic",
      model_year: 2020,
      mileage: 1,
      fuel_type: "Petrol",
      transmission: "Manual",
      assembly: "Local",
      city: "Karachi",
      client_id: "web-0123456789abcdef",
    });
    expect(details).not.toHaveProperty("client_id");
    expect(details.make).toBe("Honda");
  });

  it("calls the unknown fuel 'Not sure'", () => {
    expect(fuelLabel("Unknown")).toBe("Not sure");
    expect(fuelLabel("CNG")).toBe("CNG");
  });
});
