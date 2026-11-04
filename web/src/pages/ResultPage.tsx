import { useEffect, useRef } from "react";
import { FeedbackForm } from "../components/FeedbackForm";
import { RangeBar } from "../components/RangeBar";
import { ResultDetails } from "../components/ResultDetails";
import { CONFIDENCE_TEXT, carTitle, summaryLine } from "../lib/car";
import { getClientId } from "../lib/clientId";
import { DATA_PERIOD } from "../lib/data";
import { formatLacs, formatPkr, groupDigits } from "../lib/format";
import { toCompareItem, useApp } from "../state";

export function ResultPage() {
  const { current, meta, save, isSaved, startCompare, api } = useApp();
  const heading = useRef<HTMLHeadingElement>(null);
  const id = current?.id;

  // move focus to the result when it appears, so a screen reader announces it
  useEffect(() => {
    heading.current?.focus({ preventScroll: true });
  }, [id]);

  if (!current) {
    return (
      <div className="page page-result">
        <h1 className="page-title">No estimate yet</h1>
        <p className="page-lead">Tell us about a car and the estimate appears here.</p>
        <div className="empty">
          <a className="btn btn-primary" href="#/estimate">
            Estimate a price
          </a>
        </div>
      </div>
    );
  }

  const { result, car, ms } = current;
  const confidence = result.confidence ? CONFIDENCE_TEXT[result.confidence] : undefined;
  const saved = isSaved(current.id);
  const info = meta.status === "ready" ? meta.meta.model_info : undefined;

  return (
    <div className="page page-result">
      <p className="car-line">
        {carTitle(car)}
        <span className="visually-hidden">. </span> · {summaryLine(car)}
      </p>

      <div className="result-head">
        <div>
          <h1 className="price" ref={heading} tabIndex={-1}>
            <span className="visually-hidden">Estimated asking price: </span>
            {formatPkr(result.predicted_price)}
          </h1>
          <p className="price-sub">
            {formatLacs(result.predicted_price)} estimated asking price
            {confidence && (
              <>
                {" · "}
                <span className={`confidence-${result.confidence}`}>{confidence.label}</span>
              </>
            )}
          </p>
        </div>
        <div className="actions">
          <a className="btn" href="#/estimate">
            Edit inputs
          </a>
          <button type="button" className="btn" onClick={() => startCompare(toCompareItem(current))}>
            Compare
          </button>
          {saved ? (
            <a className="btn" href="#/history">
              Saved · view history
            </a>
          ) : (
            <button type="button" className="btn btn-primary" onClick={() => save(current)}>
              Save to history
            </button>
          )}
        </div>
      </div>

      <RangeBar low={result.price_low} mid={result.predicted_price} high={result.price_high} />
      <p className="hint range-note">
        The range covers {Math.round((meta.status === "ready" ? meta.meta.nominal_range_coverage : 0.8) * 100)}% of
        comparable listings.{confidence && ` ${confidence.label} means ${confidence.detail}.`}
      </p>

      {result.warnings.length > 0 && (
        <ul className="notes" aria-label="Notes about this estimate">
          {result.warnings.map((warning) => (
            <li key={warning}>{warning}</li>
          ))}
        </ul>
      )}

      <ResultDetails result={result} car={car} />

      <p className="fine-print">
        This is what comparable cars were <em>listed</em> for on PakWheels ({DATA_PERIOD}), not what they sell
        for, and prices may have moved since. Condition, accident history and options are not taken into
        account.
      </p>

      <div className="result-foot" aria-label="About this estimate">
        <span>Answered in {(ms / 1000).toFixed(2)}s</span>
        <span>Model {result.model_version}</span>
        {info?.trained_on_listings != null && <span>Learned from {groupDigits(info.trained_on_listings)} listings</span>}
      </div>

      <FeedbackForm key={result.request_id} api={api} requestId={result.request_id} clientId={getClientId()} />
    </div>
  );
}
