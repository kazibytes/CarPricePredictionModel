import type { CarDetails } from "./car";
import type { Confidence, Factor } from "../types";

/** One estimate the user chose to keep. Stored in this browser only: there are no accounts. */
export interface SavedEstimate {
  id: string;
  /** ISO time it was saved */
  savedAt: string;
  car: CarDetails;
  price: number;
  low: number;
  high: number;
  confidence?: Confidence;
  /** what moved the price, so a saved estimate can still be compared in words */
  factors?: Factor[];
  modelVersion: string;
}

const KEY = "askwheels.history.v1";
export const MAX_SAVED = 50;

function isSaved(value: unknown): value is SavedEstimate {
  if (typeof value !== "object" || value === null) return false;
  const v = value as Record<string, unknown>;
  const car = v.car as Record<string, unknown> | undefined;
  return (
    typeof v.id === "string" &&
    typeof v.savedAt === "string" &&
    typeof v.price === "number" &&
    typeof v.low === "number" &&
    typeof v.high === "number" &&
    typeof v.modelVersion === "string" &&
    (v.confidence === undefined || ["high", "medium", "low"].includes(v.confidence as string)) &&
    typeof car === "object" &&
    car !== null &&
    typeof car.make === "string" &&
    typeof car.model_name === "string" &&
    typeof car.model_year === "number" &&
    typeof car.mileage === "number" &&
    typeof car.city === "string"
  );
}

/** Damaged or foreign data reads as an empty history; storage can also be blocked (private mode). */
export function loadHistory(): SavedEstimate[] {
  try {
    const parsed: unknown = JSON.parse(window.localStorage.getItem(KEY) ?? "[]");
    return Array.isArray(parsed) ? parsed.filter(isSaved) : [];
  } catch {
    return [];
  }
}

export function storeHistory(items: SavedEstimate[]): void {
  try {
    window.localStorage.setItem(KEY, JSON.stringify(items.slice(0, MAX_SAVED)));
  } catch {
    // storage full or blocked: the list still works for this visit
  }
}

/** Newest first. Saving the same estimate twice keeps one copy. */
export function addToHistory(items: SavedEstimate[], item: SavedEstimate): SavedEstimate[] {
  return [item, ...items.filter((existing) => existing.id !== item.id)].slice(0, MAX_SAVED);
}

export type SortOrder = "newest" | "price-high" | "price-low";

export function searchAndSort(items: SavedEstimate[], query: string, order: SortOrder): SavedEstimate[] {
  const needle = query.trim().toLowerCase();
  const matches = needle
    ? items.filter((item) =>
        [item.car.make, item.car.model_name, item.car.variant, item.car.city, String(item.car.model_year)]
          .filter(Boolean)
          .join(" ")
          .toLowerCase()
          .includes(needle),
      )
    : items.slice();
  if (order === "price-high") return matches.sort((a, b) => b.price - a.price);
  if (order === "price-low") return matches.sort((a, b) => a.price - b.price);
  return matches.sort((a, b) => b.savedAt.localeCompare(a.savedAt));
}
