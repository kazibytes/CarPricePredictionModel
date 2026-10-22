import { describe, expect, it } from "vitest";
import { formatLakh, formatPkr, groupDigits, parsePrice } from "./format";

describe("formatting", () => {
  it("groups digits and prefixes PKR", () => {
    expect(groupDigits(5_280_000)).toBe("5,280,000");
    expect(formatPkr(5_280_000.4)).toBe("PKR 5,280,000");
  });

  it.each([
    [5_280_000, "52.8 lakh"],
    [4_830_000, "48.3 lakh"],
    [450_000, "4.5 lakh"],
    [10_000_000, "1 crore"],
    [12_500_000, "1.25 crore"],
    [175_000_000, "17.5 crore"],
    [85_000, "85 thousand"],
  ])("formats %i as %s", (value, expected) => {
    expect(formatLakh(value)).toBe(expected);
  });
});

describe("parsePrice", () => {
  it.each([
    ["2800000", 2_800_000],
    ["2,800,000", 2_800_000],
    ["28,00,000", 2_800_000],
    ["28 lakh", 2_800_000],
    ["28 Lacs", 2_800_000],
    ["2.5 lakh", 250_000],
    ["2.8m", 2_800_000],
    ["PKR 3.5 crore", 35_000_000],
    ["Rs. 450k", 450_000],
    ["  1.25   crore ", 12_500_000],
  ])("reads %j as %i", (text, expected) => {
    expect(parsePrice(text)).toBe(expected);
  });

  it.each(["", "abc", "12 parsecs", "-5", "1.2.3 lakh", "lakh", "5 lakh crore"])(
    "rejects %j",
    (text) => {
      expect(parsePrice(text)).toBeNull();
    },
  );
});
