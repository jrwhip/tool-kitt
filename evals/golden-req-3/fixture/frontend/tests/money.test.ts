import { describe, expect, it } from "vitest";

import { formatCents } from "../src/money";

describe("formatCents", () => {
  it("formats whole dollars with two decimals", () => {
    expect(formatCents(500)).toBe("$5.00");
  });

  it("groups thousands", () => {
    expect(formatCents(123456)).toBe("$1,234.56");
  });

  it("formats zero", () => {
    expect(formatCents(0)).toBe("$0.00");
  });
});
