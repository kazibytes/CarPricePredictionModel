import { formatLacs, formatPkr } from "../lib/format";

interface Props {
  low: number;
  mid: number;
  high: number;
}

/** The teal band covers the middle half of the track, so the ends read as "the range" and the rest as "beyond it". */
export const BAND_START = 25;
export const BAND_WIDTH = 50;

/** Where the estimate's dot sits on the track, in percent. Always inside the band. */
export function dotPosition(low: number, mid: number, high: number): number {
  if (high <= low) return BAND_START + BAND_WIDTH / 2;
  const inside = Math.min(1, Math.max(0, (mid - low) / (high - low)));
  return BAND_START + BAND_WIDTH * inside;
}

export function RangeBar({ low, mid, high }: Props) {
  const label = `Typical range ${formatPkr(low)} to ${formatPkr(high)}, best estimate ${formatPkr(mid)}`;
  return (
    <figure className="range" aria-label={label}>
      <div className="range-track" role="img" aria-label={label}>
        <div className="range-band" style={{ left: `${BAND_START}%`, width: `${BAND_WIDTH}%` }} />
        <div className="range-dot" style={{ left: `${dotPosition(low, mid, high)}%` }} />
      </div>
      <div className="range-labels">
        <span>
          Low · {formatPkr(low)} ({formatLacs(low)})
        </span>
        <span>
          High · {formatPkr(high)} ({formatLacs(high)})
        </span>
      </div>
    </figure>
  );
}
