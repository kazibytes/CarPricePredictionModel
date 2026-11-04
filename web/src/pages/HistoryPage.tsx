import { useState } from "react";
import { carTitle, fuelLabel } from "../lib/car";
import { formatLacs, formatPkr, groupDigits } from "../lib/format";
import { searchAndSort } from "../lib/history";
import type { SortOrder } from "../lib/history";
import { toCompareItem, useApp } from "../state";

function savedOn(iso: string): string {
  const date = new Date(iso);
  return Number.isNaN(date.getTime())
    ? ""
    : date.toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });
}

export function HistoryPage() {
  const { history, remove, clearHistory, startCompare } = useApp();
  const [query, setQuery] = useState("");
  const [order, setOrder] = useState<SortOrder>("newest");
  const shown = searchAndSort(history, query, order);

  return (
    <div className="page page-history">
      <h1 className="page-title">History</h1>
      <p className="page-lead">Estimates you saved. They are kept in this browser only: there are no accounts.</p>

      {history.length === 0 ? (
        <div className="empty">
          <p>Nothing saved yet. After an estimate, choose “Save to history”.</p>
          <a className="btn btn-primary" href="#/estimate">
            Estimate a price
          </a>
        </div>
      ) : (
        <>
          <div className="toolbar">
            <label className="visually-hidden" htmlFor="history-search">
              Search saved estimates
            </label>
            <input
              id="history-search"
              type="search"
              className="control"
              placeholder="Search by make, model, city or year"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              autoComplete="off"
            />
            <label className="visually-hidden" htmlFor="history-sort">
              Sort saved estimates
            </label>
            <select
              id="history-sort"
              className="control"
              value={order}
              onChange={(e) => setOrder(e.target.value as SortOrder)}
            >
              <option value="newest">Newest first</option>
              <option value="price-high">Price: high to low</option>
              <option value="price-low">Price: low to high</option>
            </select>
          </div>

          {shown.length === 0 ? (
            <p className="empty">No saved estimate matches “{query.trim()}”.</p>
          ) : (
            <ul className="list" aria-label="Saved estimates">
              {shown.map((item) => (
                <li key={item.id}>
                  <div>
                    <h2>{carTitle(item.car)}</h2>
                    <ul className="chips" aria-label="Details">
                      <li>{item.car.model_year}</li>
                      <li>{groupDigits(item.car.mileage)} km</li>
                      <li>{item.car.city}</li>
                      <li>{item.car.transmission}</li>
                      {item.car.fuel_type !== "Petrol" && <li>{fuelLabel(item.car.fuel_type)}</li>}
                    </ul>
                    <p className="when">Saved {savedOn(item.savedAt)}</p>
                  </div>
                  <div className="price-col">
                    <p className="mono">{formatPkr(item.price)}</p>
                    <p className="hint">{formatLacs(item.price)}</p>
                    <div className="actions">
                      <button type="button" className="btn btn-quiet" onClick={() => startCompare(toCompareItem(item))}>
                        Compare
                      </button>
                      <button
                        type="button"
                        className="btn btn-quiet"
                        onClick={() => remove(item.id)}
                        aria-label={`Remove ${carTitle(item.car)} ${item.car.model_year}`}
                      >
                        Remove
                      </button>
                    </div>
                  </div>
                </li>
              ))}
            </ul>
          )}

          <p className="hint clear-all">
            <button type="button" className="btn btn-quiet" onClick={clearHistory}>
              Clear all saved estimates
            </button>
          </p>
        </>
      )}
    </div>
  );
}
