import { ColumnChart } from "./Charts";
import { barPercent, factorLabel, formatEffect, shownFactors } from "../lib/factors";
import type { CarDetails } from "../lib/car";
import { DATA_PERIOD } from "../lib/data";
import { formatLacs, formatPkr, formatPercent, groupDigits } from "../lib/format";
import type { PredictResponse } from "../types";

const CHART_YEARS = 10;

/** What moved the price, the price by model year, and similar listings. Each part appears only when the server sent it. */
export function ResultDetails({ result, car }: { result: PredictResponse; car: CarDetails }) {
  const factors = shownFactors(result.factors);
  const trend = (result.year_trend ?? []).slice(-CHART_YEARS);
  const similar = result.similar;
  if (factors.length === 0 && trend.length < 2 && !similar) return null;

  const largest = Math.max(0, ...factors.map((f) => Math.abs(f.effect_pkr)));
  const model = `${car.make} ${car.model_name}`;

  return (
    <>
      {(factors.length > 0 || trend.length >= 2) && (
        <div className="details">
          {factors.length > 0 && (
            <section aria-labelledby="moved-title">
              <h2 className="section-title" id="moved-title">
                What moved the price
              </h2>
              <ul className="factors">
                {factors.map((factor) => (
                  <li key={factor.field}>
                    <span className="factor-label">{factorLabel(factor.field, car)}</span>
                    <span className="factor-track" aria-hidden="true">
                      <span
                        className={`factor-fill ${factor.effect_pkr >= 0 ? "up" : "down"}`}
                        style={{ width: `${barPercent(factor.effect_pkr, largest)}%` }}
                      />
                    </span>
                    <span className={`factor-effect mono ${factor.effect_pkr >= 0 ? "up" : "down"}`}>
                      {formatEffect(factor.effect_pkr)}
                    </span>
                  </li>
                ))}
              </ul>
              <p className="hint">
                Each line is the estimate with that detail minus the estimate without it, so they do not add up:
                the model multiplies them.
                {result.typical_price ? ` A typical listing in the data is ${formatPkr(result.typical_price)}.` : ""}
              </p>
            </section>
          )}

          {trend.length >= 2 && (
            <section aria-labelledby="trend-title">
              <h2 className="section-title" id="trend-title">
                Price by model year · {model}
              </h2>
              <ColumnChart
                title={`Median asking price by model year for the ${model}`}
                columns={trend.map((point) => ({
                  label: `’${String(point.year).slice(-2)}`,
                  value: point.median,
                  highlight: point.year === car.model_year,
                  description: `${point.year}: median ${formatPkr(point.median)} (${formatLacs(point.median)}), ${groupDigits(point.n)} listings`,
                }))}
              />
              <p className="hint">
                Median asking price of listings, {DATA_PERIOD}. Your car's year is highlighted.
              </p>
            </section>
          )}
        </div>
      )}

      {similar && (
        <section className="similar" aria-labelledby="similar-title">
          <h2 className="section-title" id="similar-title">
            Similar listings in the data
          </h2>
          <p className="hint">
            {groupDigits(similar.n)} listings of the {model} with a model year from {similar.year_from} to{" "}
            {similar.year_to}.
          </p>
          <table className="facts">
            <tbody>
              <tr>
                <th scope="row">Middle half asked</th>
                <td>
                  {formatLacs(similar.p25)} to {formatLacs(similar.p75)}
                </td>
              </tr>
              <tr>
                <th scope="row">Median asking price</th>
                <td>{formatLacs(similar.p50)}</td>
              </tr>
              <tr>
                <th scope="row">Your estimate</th>
                <td>{comparedWithMedian(result.predicted_price, similar.p50)}</td>
              </tr>
            </tbody>
          </table>
        </section>
      )}
    </>
  );
}

/** "2% above the median" for the estimate against the similar listings' median. */
export function comparedWithMedian(estimate: number, median: number): string {
  if (median <= 0) return "";
  const share = (estimate - median) / median;
  if (Math.abs(share) < 0.005) return "about the median";
  return `${formatPercent(Math.abs(share), 0)} ${share > 0 ? "above" : "below"} the median`;
}

