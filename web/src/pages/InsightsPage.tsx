import { useEffect, useState } from "react";
import { ApiError } from "../api";
import { BarList, ColumnChart, StackedBar } from "../components/Charts";
import { formatLacs, formatPercent, formatPkr, groupDigits } from "../lib/format";
import { useApp } from "../state";
import type { Insights } from "../types";

const ALL = "ALL";
const FEATURED_MAKES = 3;
const YEARS_SHOWN = 10;

type State =
  | { status: "loading" }
  | { status: "ready"; data: Insights }
  | { status: "unavailable"; message: string };

export function InsightsPage() {
  const { api } = useApp();
  const [make, setMake] = useState(ALL);
  const [city, setCity] = useState(ALL);
  const [state, setState] = useState<State>({ status: "loading" });
  const [options, setOptions] = useState<{ makes: string[]; cities: string[] }>();

  useEffect(() => {
    let cancelled = false;
    setState({ status: "loading" });
    api
      .getInsights({ make: make === ALL ? undefined : make, city: city === ALL ? undefined : city })
      .then((data) => {
        if (cancelled) return;
        setOptions((current) => current ?? { makes: data.makes, cities: data.cities });
        setState({ status: "ready", data });
      })
      .catch((error: unknown) => {
        if (cancelled) return;
        const message =
          error instanceof ApiError && error.kind === "not_found"
            ? "There are not enough listings for this combination to say anything reliable. Try a wider filter."
            : error instanceof ApiError
              ? error.message
              : "Could not load the market figures. Please try again.";
        setState({ status: "unavailable", message });
      });
    return () => {
      cancelled = true;
    };
  }, [api, make, city]);

  const featured = options?.makes.slice(0, FEATURED_MAKES) ?? [];
  const otherMakes = options?.makes.slice(FEATURED_MAKES) ?? [];
  const data = state.status === "ready" ? state.data : undefined;

  return (
    <div className="page page-insights">
      <div className="insights-head">
        <div>
          <h1 className="page-title">Market insights</h1>
          <p className="page-lead">
            {data
              ? `Asking prices across ${groupDigits(data.n)} listings ${make === ALL && city === ALL ? "nationwide" : "matching your filters"}.`
              : "Asking prices across the PakWheels listings the model learned from."}
          </p>
        </div>

        <div className="filters" role="group" aria-label="Filters">
          <button type="button" className="chip" aria-pressed={make === ALL} onClick={() => setMake(ALL)}>
            All makes
          </button>
          {featured.map((name) => (
            <button key={name} type="button" className="chip" aria-pressed={make === name} onClick={() => setMake(name)}>
              {name}
            </button>
          ))}
          {otherMakes.length > 0 && (
            <select
              className={`chip chip-select${otherMakes.includes(make) ? " selected" : ""}`}
              aria-label="Other make"
              value={otherMakes.includes(make) ? make : ""}
              onChange={(e) => e.target.value && setMake(e.target.value)}
            >
              <option value="" disabled>
                Other…
              </option>
              {otherMakes.map((name) => (
                <option key={name} value={name}>
                  {name}
                </option>
              ))}
            </select>
          )}
          <select
            className="chip chip-select"
            aria-label="City"
            value={city}
            onChange={(e) => setCity(e.target.value)}
            disabled={!options}
          >
            <option value={ALL}>All cities</option>
            {options?.cities.map((name) => (
              <option key={name} value={name}>
                {name}
              </option>
            ))}
          </select>
        </div>
      </div>

      {state.status === "loading" && (
        <p role="status" className="notice">
          Loading the market figures…
        </p>
      )}
      {state.status === "unavailable" && (
        <p role="alert" className="notice notice-error">
          {state.message}
        </p>
      )}

      {data && <InsightsBody data={data} />}
    </div>
  );
}

function InsightsBody({ data }: { data: Insights }) {
  const latest = Math.max(0, ...data.by_year.map(([year]) => year));
  const years = data.by_year.filter(([year]) => year > latest - YEARS_SHOWN);
  return (
    <>
      <dl className="kpis">
        <div>
          <dt>Median asking price</dt>
          <dd className="mono">{formatLacs(data.median_price)}</dd>
          <dd className="hint">{formatPkr(data.median_price)}</dd>
        </div>
        <div>
          <dt>Average mileage</dt>
          <dd className="mono">{groupDigits(data.avg_mileage)} km</dd>
        </div>
        <div>
          <dt>Automatic share</dt>
          <dd className="mono">{formatPercent(data.automatic_share, 0)}</dd>
        </div>
      </dl>

      <div className="details">
        {data.by_city && data.by_city.length > 0 && (
          <section aria-labelledby="city-title">
            <h2 className="section-title" id="city-title">
              Median price by city
            </h2>
            <BarList
              title="Median asking price by city"
              bars={data.by_city.map(([name, value, n]) => ({ label: name, value, note: `${groupDigits(n)} listings` }))}
            />
          </section>
        )}
        {years.length >= 2 && (
          <section aria-labelledby="year-title">
            <h2 className="section-title" id="year-title">
              Median price by model year
            </h2>
            <ColumnChart
              tone="teal"
              title="Median asking price by model year"
              columns={years.map(([year, value, n]) => ({
                label: `’${String(year).slice(-2)}`,
                value,
                description: `${year}: median ${formatPkr(value)} (${formatLacs(value)}), ${groupDigits(n)} listings`,
              }))}
            />
          </section>
        )}
      </div>

      {data.by_make && data.by_make.length > 0 && (
        <section className="make-shares" aria-labelledby="make-title">
          <h2 className="section-title" id="make-title">
            Listings by make
          </h2>
          <StackedBar title="Listings by make" parts={data.by_make.map(([label, value]) => ({ label, value }))} />
        </section>
      )}

      <p className="fine-print">
        Aggregates of PakWheels asking prices, {data.period}: {groupDigits(data.listings)} listings in all. Medians
        are shown only where there are enough listings to be meaningful.
      </p>
    </>
  );
}
