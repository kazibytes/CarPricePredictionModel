import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { markerPosition, RangeBar } from "./RangeBar";

describe("markerPosition", () => {
  it("places the estimate proportionally inside the range", () => {
    expect(markerPosition(4_000_000, 5_000_000, 6_000_000)).toBe(50);
    expect(markerPosition(4_830_000, 5_280_000, 5_710_000)).toBeCloseTo(51.1, 0);
  });

  it("keeps the marker visible near the edges and survives degenerate ranges", () => {
    expect(markerPosition(1, 1, 100)).toBe(5);
    expect(markerPosition(1, 100, 100)).toBe(95);
    expect(markerPosition(5, 5, 5)).toBe(50);
  });
});

describe("RangeBar", () => {
  it("describes the range for screen readers and shows both ends in lakh", () => {
    render(<RangeBar low={4_830_000} mid={5_280_000} high={5_710_000} />);
    const image = screen.getByRole("img");
    expect(image).toHaveAccessibleName(
      "Typical range PKR 4,830,000 to PKR 5,710,000, best estimate PKR 5,280,000",
    );
    expect(screen.getByText("48.3 lakh")).toBeInTheDocument();
    expect(screen.getByText("57.1 lakh")).toBeInTheDocument();
  });
});
