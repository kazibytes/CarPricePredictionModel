import { describe, expect, it } from "vitest";
import { formatLacs, formatPercent, formatPkr, groupDigits, groupLakh, parsePrice } from "./format";

describe("formatting", () => {
  it("groups distances the usual way and prices the South Asian way", () => {
    expect(groupDigits(68_000)).toBe("68,000");
    expect(groupDigits(1_234_567)).toBe("1,234,567");
    expect(groupLakh(5_450_000)).toBe("54,50,000");
    expect(groupLakh(175_000_000)).toBe("17,50,00,000");
    expect(formatPkr(5_450_000.4)).toBe("PKR 54,50,000");
    expect(formatPkr(120_000)).toBe("PKR 1,20,000");
  });

  it.each([
    [5_280_000, "52.8 lacs"],
    [4_830_000, "48.3 lacs"],
    [450_000, "4.5 lacs"],
    [10_000_000, "1 crore"],
    [12_500_000, "1.25 crore"],
    [175_000_000, "17.5 crore"],
    [85_000, "85 thousand"],
  ])("formats %i as %s", (value, expected) => {
    expect(formatLacs(value)).toBe(expected);
  });

  it("formats a share as a percentage without trailing zeros", () => {
    expect(formatPercent(0.0563)).toBe("5.6%");
    expect(formatPercent(0.05)).toBe("5%");
    expect(formatPercent(0.7157, 0)).toBe("72%");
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

  it.each(["", "abc", "12 parsecs", "-5", "1.2.3 lakh", "lakh", "5 lakh crore"])("rejects %j", (text) => {
    expect(parsePrice(text)).toBeNull();
  });
});
