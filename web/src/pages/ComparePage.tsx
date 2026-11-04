import { useState } from "react";
import { CONFIDENCE_TEXT, carTitle } from "../lib/car";
import { compareRows, differenceSentence } from "../lib/compare";
import { topDrivers } from "../lib/factors";
import { formatLacs, formatPkr } from "../lib/format";
import { toCompareItem, useApp } from "../state";
import type { CompareItem, Slot } from "../state";

function SlotCard({ slot }: { slot: Slot }) {
  const { compare, setCompareSlot, history, current, chooseSlotFromEstimate } = useApp();
  const [picking, setPicking] = useState(false);
  const item = compare[slot];
  const other = compare[slot === "a" ? "b" : "a"];
  const letter = slot.toUpperCase();

  if (item) {
    return (
      <section className={`car-card ${slot}`} aria-label={`Car ${letter}`}>
        <p className="eyebrow">Car {letter}</p>
        <h2>{carTitle(item.car)}</h2>
        <p className="price">{formatPkr(item.price)}</p>
        <p className="price-sub">
          {formatLacs(item.price)}
          {item.confidence && ` · ${CONFIDENCE_TEXT[item.confidence].label}`}
        </p>
        <div className="actions">
          <button type="button" className="btn btn-quiet" onClick={() => setCompareSlot(slot, undefined)}>
            Change car {letter}
          </button>
        </div>
      </section>
    );
  }

  const choices: CompareItem[] = [
    ...(current && current.id !== other?.id ? [toCompareItem(current)] : []),
    ...history.filter((h) => h.id !== other?.id && h.id !== current?.id).map(toCompareItem),
  ];

  return (
    <section className={`car-card ${slot}`} aria-label={`Car ${letter}`}>
      <p className="eyebrow">Car {letter}</p>
      <h2>Choose a car</h2>
      <div className="actions">
        <button type="button" className="btn btn-primary" onClick={() => chooseSlotFromEstimate(slot)}>
          Estimate a car
        </button>
        {choices.length > 0 && (
          <button type="button" className="btn" aria-expanded={picking} onClick={() => setPicking((v) => !v)}>
            Pick an estimate you made
          </button>
        )}
      </div>
      {picking && (
        <ul className="pick-list" aria-label={`Estimates for car ${letter}`}>
          {choices.map((choice) => (
            <li key={choice.id}>
              <button
                type="button"
                onClick={() => {
                  setCompareSlot(slot, choice);
                  setPicking(false);
                }}
              >
                <strong>{carTitle(choice.car)}</strong> · {choice.car.model_year} ·{" "}
                <span className="mono">{formatLacs(choice.price)}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

export function ComparePage() {
  const { compare } = useApp();
  const { a, b } = compare;
  return (
    <div className="page page-compare">
      <h1 className="page-title">Compare</h1>
      <p className="page-lead">Put two cars side by side and see what the difference is worth.</p>

      <div className="cars">
        <SlotCard slot="a" />
        <SlotCard slot="b" />
      </div>

      {a && b && (
        <>
          <p className="summary" role="status">
            {differenceSentence(a.price, b.price, topDrivers(a.factors, b.factors, b.price - a.price))}
          </p>
          <table className="spec">
            <thead className="visually-hidden">
              <tr>
                <th scope="col">Detail</th>
                <th scope="col">Car A</th>
                <th scope="col">Car B</th>
              </tr>
            </thead>
            <tbody>
              {compareRows(a.car, b.car).map((row) => (
                <tr key={row.label}>
                  <th scope="row">{row.label}</th>
                  <td>{row.a}</td>
                  <td className={row.differs ? "differs" : undefined}>{row.b}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
    </div>
  );
}
