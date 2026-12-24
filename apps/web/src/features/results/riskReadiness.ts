/** Explain unknown risk using stored evidence, never detector confidence. */
export function explainRiskReadiness(reasons: readonly string[]) {
  const codes = new Set(reasons);
  if (codes.has("NO_DETECTIONS")) {
    return { title: "No tracked people in some zone windows", message: "The detector may have missed people in dark, distant or obstructed views. Check the overlay and polygon placement. A missing track does not establish an empty zone." };
  }
  if (codes.has('FEATURE_INVALID') || codes.has('FEATURE_STALE') || codes.has('SCHEMA_MISMATCH')) {
    return { title: 'Risk inputs need review', message: 'Some feature windows are invalid, stale or incompatible with the model. Review the quality and evidence details below.' };
  }
  if (codes.has('PHYSICAL_DENSITY_UNAVAILABLE')) {
    return { title: 'Floor density unavailable', message: 'The density tier needs a measured floor area and a usable people count. Check the zone measurements and tracking quality for these windows.' };
  }
  if (codes.has('NO_ELIGIBLE_SEVERITY_EVIDENCE') || codes.has('POLICY_THRESHOLDS_UNCONFIGURED')) {
    return { title: 'Risk assessment is not configured', message: 'Crowd observations are available, but this run has no usable severity evidence or configured decision rules. Provide an eligible severity model or venue-approved thresholds with their source and units, then run a new assessment. This is a configuration gap, not proof that the crowd is safe.' };
  }
  if (codes.has('WARMUP_INCOMPLETE') || codes.has('SEQUENCE_GAP')) {
    return { title: 'More temporal evidence is needed', message: 'The temporal model does not have enough consecutive valid windows. Review the sequence requirements and video length.' };
  }
  return { title: 'Risk assessment unavailable', message: 'The stored evidence cannot support a risk level. Review the reason codes and model evidence below.' };
}
