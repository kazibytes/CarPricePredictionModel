/** "68,000": plain thousands grouping, for distances and counts. */
export function groupDigits(n: number): string {
  return Math.round(n).toLocaleString("en-US");
}

/** "54,50,000": South Asian grouping (last three digits, then pairs), as prices are written in Pakistan. */
export function groupLakh(n: number): string {
  return Math.round(n).toLocaleString("en-IN");
}

/** "PKR 54,50,000" */
export function formatPkr(n: number): string {
  return `PKR ${groupLakh(n)}`;
}

function trim(value: number): string {
  return value.toFixed(2).replace(/\.?0+$/, "");
}

/** The short form people say aloud: 5,450,000 -> "54.5 lacs", 12,500,000 -> "1.25 crore". */
export function formatLacs(n: number): string {
  const abs = Math.abs(n);
  if (abs >= 1e7) return `${trim(n / 1e7)} crore`;
  if (abs >= 1e5) return `${trim(n / 1e5)} lacs`;
  return `${trim(n / 1e3)} thousand`;
}

/** "5.6%" from 0.056 */
export function formatPercent(fraction: number, digits = 1): string {
  return `${(fraction * 100).toFixed(digits).replace(/\.0+$/, "")}%`;
}

const MULTIPLIERS: Record<string, number> = {
  lakh: 1e5,
  lakhs: 1e5,
  lac: 1e5,
  lacs: 1e5,
  crore: 1e7,
  crores: 1e7,
  cr: 1e7,
  million: 1e6,
  m: 1e6,
  k: 1e3,
  thousand: 1e3,
};

/**
 * Parse what people actually type: "2800000", "28,00,000", "28 lakh", "2.8m", "PKR 3.5 crore".
 * Returns whole rupees, or null when it is not a number we can trust.
 */
export function parsePrice(input: string): number | null {
  const text = input.toLowerCase().replace(/pkr|rs\.?|₨/g, "").replace(/,/g, "").replace(/\s+/g, " ").trim();
  const match = /^(\d+(?:\.\d+)?)\s*([a-z]*)$/.exec(text);
  if (!match) return null;
  const [, digits = "", unit = ""] = match;
  const multiplier = unit === "" ? 1 : MULTIPLIERS[unit];
  if (multiplier === undefined) return null;
  const value = Math.round(Number(digits) * multiplier);
  return Number.isFinite(value) ? value : null;
}
