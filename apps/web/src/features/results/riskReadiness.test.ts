import { describe, expect, it } from 'vitest';
import { explainRiskReadiness } from './riskReadiness';

describe('risk availability explanation', () => {
  it("explains empty tracking windows even when the policy reports invalid features", () => {
    expect(explainRiskReadiness(["FEATURE_INVALID", "NO_DETECTIONS"]).title).toContain("No tracked people");
  });
  it('identifies missing configuration without claiming video failure', () => {
    const text = explainRiskReadiness(['NO_ELIGIBLE_SEVERITY_EVIDENCE', 'POLICY_THRESHOLDS_UNCONFIGURED']);
    expect(text.title).toBe('Risk assessment is not configured');
    expect(text.message).toContain('severity model');
    expect(text.message).toContain('thresholds');
  });
  it('keeps invalid features and temporal warmup distinct from configuration', () => {
    expect(explainRiskReadiness(['FEATURE_INVALID']).title).toBe('Risk inputs need review');
    expect(explainRiskReadiness(['WARMUP_INCOMPLETE']).message).toContain('temporal');
  });
});
