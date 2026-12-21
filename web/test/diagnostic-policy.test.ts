import { describe, expect, it } from "vitest";
import { diagnosticScore, type DiagnosticPolicy } from "../src/engine/diagnostic-policy.ts";
import contract from "./diagnostic-policy.json";

const model = contract.model as DiagnosticPolicy;

describe("experimental diagnostic policy export", () => {
  it("matches the same numerical contract used by Python", () => {
    for (const row of contract.cases) {
      expect(diagnosticScore(model, row.features)).toBeCloseTo(row.expected, 12);
    }
  });

  it("rejects corrupt weights, nonfinite features and reordered feature schemas", () => {
    const values = contract.cases[0].features;
    expect(() => diagnosticScore({ ...model, weights: [0] }, values)).toThrow();
    expect(() => diagnosticScore({ ...model, weights: [NaN, 0, 0, 0, 0] }, values)).toThrow();
    expect(() => diagnosticScore(model, [1, Infinity, 0, 0, 0])).toThrow();
    expect(() => diagnosticScore({ ...model, features: [...model.features].reverse() }, values)).toThrow();
  });
});
