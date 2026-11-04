import { groupDigits } from "./format";
import type { Assembly, FuelType, Meta, PredictRequest, Transmission } from "../types";

export interface FormState {
  make: string;
  model_name: string;
  variant: string;
  model_year: string;
  mileage: string;
  engine_capacity: string;
  fuel_type: FuelType;
  transmission: Transmission | "";
  assembly: Assembly | "";
  city: string;
  unregistered: boolean;
  registered_in: string;
  color: string;
}

export const EMPTY_FORM: FormState = {
  make: "",
  model_name: "",
  variant: "",
  model_year: "",
  mileage: "",
  engine_capacity: "",
  fuel_type: "Petrol",
  transmission: "",
  assembly: "",
  city: "",
  unregistered: false,
  registered_in: "",
  color: "",
};

/** Values the server understands (it groups free-text colours); empty means "not given". */
export const COLORS = ["White", "Silver", "Black", "Grey", "Blue", "Red", "Green", "Beige", "Other"];

/** The order fields appear in, for moving focus to the first one with a problem. */
export const FIELD_ORDER = [
  "make",
  "model_name",
  "variant",
  "model_year",
  "mileage",
  "engine_capacity",
  "fuel_type",
  "transmission",
  "assembly",
  "city",
  "registered_in",
  "color",
];

export function toInt(text: string): number | null {
  const cleaned = text.replace(/[,\s]/g, "");
  return /^\d+$/.test(cleaned) ? Number(cleaned) : null;
}

export function validate(form: FormState, meta: Meta): Record<string, string> {
  const errors: Record<string, string> = {};
  if (!form.make.trim()) errors.make = "Enter the make, e.g. Toyota.";
  if (!form.model_name.trim()) errors.model_name = "Enter the model, e.g. Corolla.";

  const [minYear, maxYear] = meta.model_year_range;
  const year = toInt(form.model_year);
  if (year === null || year < minYear || year > maxYear) {
    errors.model_year = `Enter a model year between ${minYear} and ${maxYear}.`;
  }

  const mileage = toInt(form.mileage);
  if (mileage === null || mileage > meta.mileage_max_km) {
    errors.mileage = `Enter the mileage in km (0 to ${groupDigits(meta.mileage_max_km)}).`;
  }

  if (form.engine_capacity.trim()) {
    const [minCc, maxCc] = meta.engine_capacity_range_cc;
    const cc = toInt(form.engine_capacity);
    if (cc === null || cc < minCc || cc > maxCc) {
      errors.engine_capacity = `Engine size in cc must be ${minCc} to ${maxCc}, or leave it empty.`;
    }
  }

  if (!form.transmission) errors.transmission = "Choose the transmission.";
  if (!form.assembly) errors.assembly = "Choose local or imported.";
  if (!form.city.trim()) errors.city = "Enter the city the car is in.";
  if (!form.unregistered && !form.registered_in.trim()) {
    errors.registered_in = "Enter where it is registered, or choose “Not registered”.";
  }
  return errors;
}

/** Only fields the user actually filled in are sent. Call after validate() passed. */
export function buildRequest(form: FormState, clientId: string): PredictRequest {
  const request: PredictRequest = {
    make: form.make.trim(),
    model_name: form.model_name.trim(),
    model_year: toInt(form.model_year) as number,
    mileage: toInt(form.mileage) as number,
    fuel_type: form.fuel_type,
    transmission: form.transmission as Transmission,
    assembly: form.assembly as Assembly,
    city: form.city.trim(),
    client_id: clientId,
  };
  if (form.variant.trim()) request.variant = form.variant.trim();
  if (form.engine_capacity.trim()) request.engine_capacity = toInt(form.engine_capacity) as number;
  if (!form.unregistered && form.registered_in.trim()) request.registered_in = form.registered_in.trim();
  if (form.color) request.color = form.color;
  return request;
}
