import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { BAND_START, BAND_WIDTH, dotPosition, RangeBar } from "./RangeBar";

describe("dotPosition", () => {
  it("places the estimate proportionally inside the teal band", () => {
    expect(dotPosition(4_000_000, 5_000_000, 6_000_000)).toBe(BAND_START + BAND_WIDTH / 2);
    expect(dotPosition(4_830_000, 5_280_000, 5_710_000)).toBeCloseTo(51.1 / 2 + BAND_START, 0);
  });

  it("never leaves the band, even for an estimate at or beyond an end", () => {
    expect(dotPosition(100, 100, 200)).toBe(BAND_START);
    expect(dotPosition(100, 200, 200)).toBe(BAND_START + BAND_WIDTH);
    expect(dotPosition(100, 50, 200)).toBe(BAND_START);
    expect(dotPosition(100, 900, 200)).toBe(BAND_START + BAND_WIDTH);
  });

  it("survives a range with no width", () => {
    expect(dotPosition(5, 5, 5)).toBe(BAND_START + BAND_WIDTH / 2);
  });
});

describe("RangeBar", () => {
  it("describes the range for screen readers and labels both ends in rupees and lacs", () => {
    render(<RangeBar low={5_120_000} mid={5_450_000} high={5_780_000} />);
    expect(screen.getByRole("img")).toHaveAccessibleName(
      "Typical range PKR 51,20,000 to PKR 57,80,000, best estimate PKR 54,50,000",
    );
    expect(screen.getByText("Low · PKR 51,20,000 (51.2 lacs)")).toBeInTheDocument();
    expect(screen.getByText("High · PKR 57,80,000 (57.8 lacs)")).toBeInTheDocument();
  });
});
