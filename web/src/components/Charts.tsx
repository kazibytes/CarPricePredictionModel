import { formatLacs } from "../lib/format";

/** Height of a bar as a percentage of the chart, so the tallest bar fills it. Never below a visible sliver. */
export function barHeights(values: number[]): number[] {
  const largest = Math.max(0, ...values);
  if (largest <= 0) return values.map(() => 0);
  return values.map((v) => (v <= 0 ? 0 : Math.max(4, (v / largest) * 100)));
}

export interface Column {
  label: string;
  value: number;
  /** drawn in teal instead of grey */
  highlight?: boolean;
  /** read out by screen readers and shown as a tooltip */
  description: string;
}

/** Vertical bars with a label under each: price by model year. */
export function ColumnChart({ columns, title, tone = "grey" }: { columns: Column[]; title: string; tone?: "grey" | "teal" }) {
  const heights = barHeights(columns.map((c) => c.value));
  return (
    <figure className="chart" aria-label={title}>
      <ul className="columns" role="list">
        {columns.map((column, i) => (
          <li key={column.label} title={column.description}>
            <div className="column-track">
              <div
                className={`column-bar${column.highlight || tone === "teal" ? " teal" : ""}`}
                style={{ height: `${heights[i]}%` }}
                role="img"
                aria-label={column.description}
              />
            </div>
            <span className="column-label">{column.label}</span>
          </li>
        ))}
      </ul>
    </figure>
  );
}

export interface Bar {
  label: string;
  value: number;
  note?: string;
}

/** Horizontal bars with the value (in lacs) at the end: median price by city. */
export function BarList({ bars, title }: { bars: Bar[]; title: string }) {
  const largest = Math.max(0, ...bars.map((b) => b.value));
  return (
    <ul className="bar-list" aria-label={title}>
      {bars.map((bar) => (
        <li key={bar.label} title={bar.note}>
          <span className="bar-label">{bar.label}</span>
          <span className="bar-track" aria-hidden="true">
            <span className="bar-fill" style={{ width: `${largest > 0 ? (bar.value / largest) * 100 : 0}%` }} />
          </span>
          <span className="bar-value mono">{formatLacs(bar.value)}</span>
        </li>
      ))}
    </ul>
  );
}

export interface Part {
  label: string;
  value: number;
}

const PART_COLORS = ["#121212", "#0f766e", "#8a8a88", "#d6d6d4"];

/** One bar split into shares, with a legend: listings by make. Parts beyond the first three become "Other". */
export function StackedBar({ parts, title }: { parts: Part[]; title: string }) {
  const total = parts.reduce((sum, p) => sum + p.value, 0);
  if (total <= 0) return null;
  const top = parts.slice(0, 3);
  const otherValue = parts.slice(3).reduce((sum, p) => sum + p.value, 0);
  const shown = otherValue > 0 ? [...top, { label: "Other", value: otherValue }] : top;
  return (
    <figure className="stacked" aria-label={title}>
      <div className="stack" role="img" aria-label={shown.map((p) => `${p.label} ${Math.round((p.value / total) * 100)}%`).join(", ")}>
        {shown.map((part, i) => (
          <span
            key={part.label}
            className="stack-part"
            style={{ flexGrow: part.value, background: PART_COLORS[i] ?? PART_COLORS[3] }}
          />
        ))}
      </div>
      <ul className="legend">
        {shown.map((part, i) => (
          <li key={part.label}>
            <span className="swatch" style={{ background: PART_COLORS[i] ?? PART_COLORS[3] }} aria-hidden="true" />
            {part.label} {Math.round((part.value / total) * 100)}% · {part.value.toLocaleString("en-US")}
          </li>
        ))}
      </ul>
    </figure>
  );
}
