import { forwardRef } from "react";
import { formatLakh, formatPkr } from "../lib/format";
import type { PredictResponse } from "../types";
import { RangeBar } from "./RangeBar";

// Must match the training data (docs/model_card.md). Shown to users because prices move.
export const DATA_PERIOD = "September–October 2026";

interface Props {
  result: PredictResponse;
  coverage: number;
}

export const ResultCard = forwardRef<HTMLElement, Props>(function ResultCard({ result, coverage }, ref) {
  const percent = Math.round(coverage * 100);
  return (
    <section ref={ref} tabIndex={-1} className="card result" aria-labelledby="result-heading">
      <h2 id="result-heading">Estimated asking price</h2>
      <p className="price" aria-live="polite">
        {formatPkr(result.predicted_price)}
      </p>
      <p className="price-lakh">about {formatLakh(result.predicted_price)}</p>

      <RangeBar low={result.price_low} mid={result.predicted_price} high={result.price_high} />
      <p className="range-note">
        Cars like this are usually listed between <strong>{formatLakh(result.price_low)}</strong> and{" "}
        <strong>{formatLakh(result.price_high)}</strong> ({percent}% of comparable listings).
      </p>

      {result.warnings.length > 0 && (
        <ul className="warnings" aria-label="Notes about this estimate">
          {result.warnings.map((warning) => (
            <li key={warning}>{warning}</li>
          ))}
        </ul>
      )}

      <p className="fine-print">
        This is what comparable cars were <em>listed</em> for on PakWheels ({DATA_PERIOD}), not what they
        sell for, and prices may have moved since. Condition, accident history and options are not taken
        into account. Model {result.model_version}.
      </p>
    </section>
  );
});
