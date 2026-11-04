import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { BarList, barHeights, ColumnChart, StackedBar } from "./Charts";

describe("barHeights", () => {
  it("makes the tallest bar fill the chart and the others proportional", () => {
    expect(barHeights([50, 100, 25])).toEqual([50, 100, 25]);
    expect(barHeights([4_500_000, 9_000_000])).toEqual([50, 100]);
  });

  it("keeps a tiny value visible but gives zero no bar, and survives empty or all-zero data", () => {
    expect(barHeights([1, 1000])[0]).toBe(4);
    expect(barHeights([0, 10])).toEqual([0, 100]);
    expect(barHeights([])).toEqual([]);
    expect(barHeights([0, 0])).toEqual([0, 0]);
  });
});

describe("ColumnChart", () => {
  const columns = [
    { label: "’17", value: 4_300_000, description: "2017: median PKR 43,00,000" },
    { label: "’18", value: 4_500_000, description: "2018: median PKR 45,00,000", highlight: true },
    { label: "’19", value: 4_900_000, description: "2019: median PKR 49,00,000" },
  ];

  it("labels every bar and reads each value out", () => {
    render(<ColumnChart columns={columns} title="Median asking price by model year" />);
    expect(screen.getByRole("figure", { name: "Median asking price by model year" })).toBeInTheDocument();
    expect(screen.getByRole("img", { name: "2018: median PKR 45,00,000" })).toBeInTheDocument();
    expect(screen.getByText("’19")).toBeInTheDocument();
  });

  it("highlights only the chosen bar", () => {
    const { container } = render(<ColumnChart columns={columns} title="t" />);
    const bars = Array.from(container.querySelectorAll(".column-bar"));
    expect(bars.map((b) => b.classList.contains("teal"))).toEqual([false, true, false]);
  });

  it("can draw every bar in teal", () => {
    const { container } = render(<ColumnChart columns={columns} title="t" tone="teal" />);
    expect(container.querySelectorAll(".column-bar.teal")).toHaveLength(3);
  });
});

describe("BarList", () => {
  it("shows each value in lacs and scales the widest bar to full width", () => {
    const { container } = render(
      <BarList
        title="Median asking price by city"
        bars={[
          { label: "Islamabad", value: 4_180_000 },
          { label: "Lahore", value: 3_620_000 },
        ]}
      />,
    );
    const list = screen.getByRole("list", { name: "Median asking price by city" });
    expect(within(list).getByText("41.8 lacs")).toBeInTheDocument();
    expect(within(list).getByText("36.2 lacs")).toBeInTheDocument();
    const widths = Array.from(container.querySelectorAll<HTMLElement>(".bar-fill")).map((e) => e.style.width);
    expect(widths[0]).toBe("100%");
    expect(parseFloat(widths[1] ?? "0")).toBeCloseTo(86.6, 0);
  });
});

describe("StackedBar", () => {
  const parts = [
    { label: "Toyota", value: 34 },
    { label: "Suzuki", value: 27 },
    { label: "Honda", value: 21 },
    { label: "Daihatsu", value: 10 },
    { label: "KIA", value: 8 },
  ];

  it("shows the three biggest and groups the rest as Other, with percentages that add up", () => {
    render(<StackedBar parts={parts} title="Listings by make" />);
    expect(screen.getByRole("img")).toHaveAccessibleName("Toyota 34%, Suzuki 27%, Honda 21%, Other 18%");
    expect(screen.getByText(/Other 18% · 18/)).toBeInTheDocument();
    expect(screen.queryByText(/Daihatsu/)).not.toBeInTheDocument();
  });

  it("does not invent an 'Other' when there are three makes or fewer", () => {
    render(<StackedBar parts={parts.slice(0, 2)} title="t" />);
    expect(screen.queryByText(/Other/)).not.toBeInTheDocument();
  });

  it("draws nothing for no listings", () => {
    const { container } = render(<StackedBar parts={[]} title="t" />);
    expect(container).toBeEmptyDOMElement();
  });
});
