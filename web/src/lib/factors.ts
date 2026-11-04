import { carTitle, fuelLabel } from "./car";
import type { CarDetails } from "./car";
import { formatLacs, groupDigits } from "./format";
import type { Factor, FactorField } from "../types";

/** The sentence-case name of a detail, filled in with this car's value: "Model year 2019". */
export function factorLabel(field: FactorField, car: CarDetails): string {
  switch (field) {
    case "model":
      return carTitle(car);
    case "year":
      return `Model year ${car.model_year}`;
    case "mileage":
      return `Mileage ${groupDigits(car.mileage)} km`;
    case "engine": {
      const size = car.engine_capacity ? `${groupDigits(car.engine_capacity)} cc` : "size not given";
      return car.fuel_type === "Petrol" ? `Engine ${size}` : `${fuelLabel(car.fuel_type)} engine, ${size}`;
    }
    case "transmission":
      return `${car.transmission} transmission`;
    case "assembly":
      return `${car.assembly} assembly`;
    case "city":
      return `Listed in ${car.city}`;
    case "registered":
      return car.registered_in ? `Registered in ${car.registered_in}` : "Not registered";
    case "color":
      return car.color ? `${car.color} color` : "Color not given";
  }
}

/** "+4.2 lacs" or "−1.1 lacs" (a real minus sign, so it is not read as a hyphen). */
export function formatEffect(pkr: number): string {
  const sign = pkr < 0 ? "−" : "+";
  return `${sign}${formatLacs(Math.abs(pkr))}`;
}

/** The effects worth showing: the largest first, at most `limit`, and none that round to nothing. */
export function shownFactors(factors: Factor[] | undefined, limit = 6): Factor[] {
  return (factors ?? [])
    .filter((f) => Math.abs(f.effect_pkr) >= 1_000)
    .sort((a, b) => Math.abs(b.effect_pkr) - Math.abs(a.effect_pkr))
    .slice(0, limit);
}

/** Bar length as a share of the largest effect, 0 to 100. */
export function barPercent(effect: number, largest: number): number {
  if (largest <= 0) return 0;
  return Math.min(100, Math.max(0, (Math.abs(effect) / largest) * 100));
}

const FIELD_NAME: Record<FactorField, string> = {
  model: "model",
  year: "model year",
  mileage: "mileage",
  engine: "engine",
  transmission: "transmission",
  assembly: "assembly",
  city: "city",
  registered: "registration",
  color: "color",
};

/**
 * The details that explain most of the price gap between two cars, in the direction of the gap:
 * the difference of their effects, biggest first. Needs the effects of both; returns [] otherwise.
 */
export function topDrivers(
  a: Factor[] | undefined,
  b: Factor[] | undefined,
  gap: number,
  limit = 2,
): { name: string; delta: number }[] {
  if (!a?.length || !b?.length || gap === 0) return [];
  const effectOf = (list: Factor[], field: FactorField) => list.find((f) => f.field === field)?.effect_pkr ?? 0;
  const fields = Object.keys(FIELD_NAME) as FactorField[];
  return fields
    .map((field) => ({ name: FIELD_NAME[field], delta: effectOf(b, field) - effectOf(a, field) }))
    .filter((d) => Math.sign(d.delta) === Math.sign(gap) && Math.abs(d.delta) >= Math.abs(gap) * 0.1)
    .sort((x, y) => Math.abs(y.delta) - Math.abs(x.delta))
    .slice(0, limit);
}
