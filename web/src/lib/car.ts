import { groupDigits } from "./format";
import type { Confidence, PredictRequest } from "../types";

/** The car an estimate is for, as it was sent (no client id). Kept with the estimate and in saved history. */
export interface CarDetails {
  make: string;
  model_name: string;
  variant?: string;
  model_year: number;
  mileage: number;
  engine_capacity?: number;
  fuel_type: string;
  transmission: string;
  assembly: string;
  city: string;
  /** undefined means the car is not registered */
  registered_in?: string;
  color?: string;
}

export function toCarDetails(request: PredictRequest): CarDetails {
  const { client_id: _clientId, ...car } = request;
  return car;
}

/** "Toyota Corolla Altis Grande 1.8" */
export function carTitle(car: CarDetails): string {
  return [car.make, car.model_name, car.variant?.trim()].filter(Boolean).join(" ");
}

const SHORT_TRANSMISSION: Record<string, string> = { Automatic: "Automatic", Manual: "Manual" };

/** "2019 · 68,000 km · Lahore · Automatic · White · Local" */
export function summaryLine(car: CarDetails): string {
  return [
    car.model_year,
    `${groupDigits(car.mileage)} km`,
    car.city,
    SHORT_TRANSMISSION[car.transmission] ?? car.transmission,
    car.color,
    car.assembly,
  ]
    .filter(Boolean)
    .join(" · ");
}

export function fuelLabel(fuel: string): string {
  return fuel === "Unknown" ? "Not sure" : fuel;
}

export const CONFIDENCE_TEXT: Record<Confidence, { label: string; detail: string }> = {
  high: { label: "High confidence", detail: "a narrow range: the model has seen many cars like this" },
  medium: { label: "Medium confidence", detail: "a typical range" },
  low: { label: "Low confidence", detail: "a wide range: an unusual car or a thin part of the market" },
};
