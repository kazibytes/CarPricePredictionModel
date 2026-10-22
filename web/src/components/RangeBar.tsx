import { formatLakh, formatPkr } from "../lib/format";

interface Props {
  low: number;
  mid: number;
  high: number;
}

/** Position of `mid` inside [low, high] as a percentage, kept away from the very edges. */
export function markerPosition(low: number, mid: number, high: number): number {
  if (high <= low) return 50;
  const raw = ((mid - low) / (high - low)) * 100;
  return Math.min(95, Math.max(5, raw));
}

export function RangeBar({ low, mid, high }: Props) {
  const label = `Typical range ${formatPkr(low)} to ${formatPkr(high)}, best estimate ${formatPkr(mid)}`;
  return (
    <figure className="range" aria-label={label}>
      <div className="range-track" role="img" aria-label={label}>
        <div className="range-fill" />
        <div className="range-marker" style={{ left: `${markerPosition(low, mid, high)}%` }} />
      </div>
      <div className="range-ends">
        <span>
          <strong>{formatLakh(low)}</strong>
          <small>{formatPkr(low)}</small>
        </span>
        <span>
          <strong>{formatLakh(high)}</strong>
          <small>{formatPkr(high)}</small>
        </span>
      </div>
    </figure>
  );
}
