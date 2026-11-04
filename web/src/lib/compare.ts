import { fuelLabel } from "./car";
import type { CarDetails } from "./car";
import { formatEffect } from "./factors";
import { formatLacs, formatPkr, groupDigits } from "./format";

export interface CompareRow {
  label: string;
  a: string;
  b: string;
  /** true when the two cars differ in this row */
  differs: boolean;
}

function row(label: string, a: string, b: string): CompareRow {
  return { label, a, b, differs: a !== b };
}

const NOT_GIVEN = "Not given";

/** The spec table: one row per detail, in the order the form asks for them. */
export function compareRows(a: CarDetails, b: CarDetails): CompareRow[] {
  const cc = (car: CarDetails) => (car.engine_capacity ? `${groupDigits(car.engine_capacity)} cc` : NOT_GIVEN);
  return [
    row("Model", [a.make, a.model_name].join(" "), [b.make, b.model_name].join(" ")),
    row("Variant", a.variant?.trim() || NOT_GIVEN, b.variant?.trim() || NOT_GIVEN),
    row("Model year", String(a.model_year), String(b.model_year)),
    row("Mileage", `${groupDigits(a.mileage)} km`, `${groupDigits(b.mileage)} km`),
    row("City", a.city, b.city),
    row("Registered in", a.registered_in ?? "Not registered", b.registered_in ?? "Not registered"),
    row("Engine type", fuelLabel(a.fuel_type), fuelLabel(b.fuel_type)),
    row("Engine capacity", cc(a), cc(b)),
    row("Transmission", a.transmission, b.transmission),
    row("Color", a.color ?? NOT_GIVEN, b.color ?? NOT_GIVEN),
    row("Assembly", a.assembly, b.assembly),
  ];
}

/**
 * "Car B is estimated PKR 6,70,000 (6.7 lacs) more than Car A", plus " — mostly model year (+2.1 lacs)" when the
 * effects of both cars are known and a detail or two explain most of the gap.
 */
export function differenceSentence(
  priceA: number,
  priceB: number,
  drivers: { name: string; delta: number }[] = [],
): string {
  const diff = priceB - priceA;
  if (diff === 0) return "Both cars have the same estimated price.";
  const more = diff > 0;
  const amount = Math.abs(diff);
  const [higher, lower] = more ? ["B", "A"] : ["A", "B"];
  const base = `Car ${higher} is estimated ${formatPkr(amount)} (${formatLacs(amount)}) more than Car ${lower}`;
  if (drivers.length === 0) return `${base}.`;
  const parts = drivers.map((d) => `${d.name} (${formatEffect(Math.abs(d.delta))})`);
  return `${base} — mostly ${parts.join(" and ")}.`;
}
