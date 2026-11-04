// Mirrors service/schemas.py. The shared fixtures in /contract are validated against the Python
// models in tests/test_contract.py and used as mock responses by the tests here.

export type FuelType =
  | "Petrol"
  | "Diesel"
  | "Hybrid"
  | "CNG"
  | "LPG"
  | "PHEV"
  | "REEV"
  | "Electric"
  | "Unknown";
export type Transmission = "Automatic" | "Manual";
export type Assembly = "Local" | "Imported";
export type LabelType = "sale_confirmed" | "user_estimate" | "listing_ask";
export type Confidence = "high" | "medium" | "low";

/** Facts about the serving model; a field is null when the model file does not record it. */
export interface ModelInfo {
  trained_on_listings: number | null;
  /** median absolute percentage error on unseen listings, e.g. 0.056 */
  typical_error: number | null;
  within_10pct: number | null;
  trained_at: string | null;
}

export interface Meta {
  model_version: string;
  currency: "PKR";
  price_basis: "asking_price";
  nominal_range_coverage: number;
  makes: string[];
  models_by_make: Record<string, string[]>;
  fuel_types: FuelType[];
  transmissions: Transmission[];
  assemblies: Assembly[];
  cities: string[];
  registered_in: string[];
  model_year_range: [number, number];
  mileage_max_km: number;
  engine_capacity_range_cc: [number, number];
  /** absent when the server is older than the redesign */
  model_info?: ModelInfo;
}

export interface PredictRequest {
  make: string;
  model_name: string;
  variant?: string;
  model_year: number;
  mileage: number;
  engine_capacity?: number;
  fuel_type: FuelType;
  transmission: Transmission;
  assembly: Assembly;
  city: string;
  registered_in?: string;
  color?: string;
  client_id?: string;
}

export type FactorField =
  | "model"
  | "year"
  | "mileage"
  | "engine"
  | "transmission"
  | "assembly"
  | "city"
  | "registered"
  | "color";

/** What one detail did to the estimate, in rupees: the estimate with it minus the estimate without it. */
export interface Factor {
  field: FactorField;
  effect_pkr: number;
}

export interface YearPoint {
  year: number;
  median: number;
  n: number;
}

export interface SimilarStats {
  n: number;
  p25: number;
  p50: number;
  p75: number;
  year_from: number;
  year_to: number;
}

export interface PredictResponse {
  request_id: string;
  predicted_price: number;
  price_low: number;
  price_high: number;
  currency: "PKR";
  price_basis: "asking_price";
  model_version: string;
  warnings: string[];
  /** absent when the server is older than the redesign: the page then shows no label */
  confidence?: Confidence;
  /** What moved the price, largest effect first. Absent or empty when the server could not say. */
  factors?: Factor[];
  /** the model's starting point: a typical listing */
  typical_price?: number | null;
  /** median asking price by model year for this model; absent or empty when the data is thin */
  year_trend?: YearPoint[];
  /** statistics of similar listings; null when there are too few */
  similar?: SimilarStats | null;
}

/** Market facts for the Insights page. Prices are medians in PKR. */
export interface Insights {
  make: string;
  city: string;
  makes: string[];
  cities: string[];
  n: number;
  median_price: number;
  avg_mileage: number;
  automatic_share: number;
  /** [model year, median price, listings] */
  by_year: [number, number, number][];
  /** [city, median price, listings]; null when filtered to one city */
  by_city: [string, number, number][] | null;
  /** [make, listings]; null when filtered to one make */
  by_make: [string, number][] | null;
  period: string;
  listings: number;
}

export interface FeedbackRequest {
  request_id: string;
  label_type: LabelType;
  price_pkr: number;
  notes?: string;
  client_id?: string;
}

export interface FeedbackResponse {
  feedback_id: string;
  status: "pending";
}
