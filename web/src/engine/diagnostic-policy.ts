/** Experimental JSON policy inference only; not connected to production search.
 * Features are public-state inputs in the exact order exported by Python.
 * Candidate generation and feature extraction are not yet ported to the browser.
 */
export const DIAGNOSTIC_FEATURES = [
  "bias", "expected_gini_reduction", "outcome_fraction", "query_overlap", "estimated_seconds",
] as const;

export interface DiagnosticPolicy {
  schema: "diagnostic-linear-policy-v1";
  features: string[];
  weights: number[];
}

export function diagnosticScore(model: DiagnosticPolicy, values: readonly number[]): number {
  if (model.schema !== "diagnostic-linear-policy-v1"
    || JSON.stringify(model.features) !== JSON.stringify(DIAGNOSTIC_FEATURES)
    || model.weights.length !== DIAGNOSTIC_FEATURES.length
    || values.length !== DIAGNOSTIC_FEATURES.length
    || !model.weights.every(Number.isFinite) || !values.every(Number.isFinite)) {
    throw new Error("Invalid diagnostic policy or features");
  }
  return model.weights.reduce((sum, weight, i) => sum + weight * values[i], 0);
}
