import type { ZoneWindowResult } from "../../api";

const measurements = [
  ["density_people_per_m2", "Floor density", "people/m²"],
  ["accumulation_people_per_s", "Net accumulation", "people/s"],
  ["mean_speed_px_per_s", "Mean speed", "px/s"],
  ["speed_change_px_per_s", "Change in mean speed", "px/s"],
  ["velocity_variance_px2_per_s2", "Velocity variance", "px²/s²"],
  ["counterflow_fraction", "Counterflow", "%"],
  ["crossflow_fraction", "Crossflow", "%"],
  ["static_duration_s", "Stationary duration", "s"],
] as const;

export function WindowMeasurements({ row }: { row: ZoneWindowResult }) {
  return (
    <details className="window-measurements">
      <summary>Measurements</summary>
      <dl>{measurements.map(([key, label, unit]) => {
        const value = row.features.values[key];
        const numeric = typeof value === "number" && Number.isFinite(value);
        const missingArea = key === "density_people_per_m2" && row.assessment.reason_codes?.includes("PHYSICAL_DENSITY_UNAVAILABLE");
        const display = numeric
          ? unit === "%" ? value.toLocaleString(undefined, { style: "percent", maximumFractionDigits: 1 })
            : `${value.toLocaleString(undefined, { maximumFractionDigits: 2 })} ${unit}`
          : missingArea ? "Area unavailable" : "Unavailable";
        return <div key={key}><dt>{label}</dt><dd>{display}</dd></div>;
      })}</dl>
    </details>
  );
}
