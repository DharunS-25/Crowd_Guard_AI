import type { ZonePolygon } from './ZoneEditor';

export const imageDirections = {
  N: 'Up', NE: 'Up right', E: 'Right', SE: 'Down right',
  S: 'Down', SW: 'Down left', W: 'Left', NW: 'Up left',
} as const;

type Point = [number, number];
const cross = (a: Point, b: Point, c: Point) => (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0]);
function intersects(a: Point, b: Point, c: Point, d: Point) {
  const boundsMeet = [0, 1].every(i => Math.max(Math.min(a[i], b[i]), Math.min(c[i], d[i]))
    <= Math.min(Math.max(a[i], b[i]), Math.max(c[i], d[i])));
  return boundsMeet && cross(a,b,c)*cross(a,b,d) <= 0 && cross(c,d,a)*cross(c,d,b) <= 0;
}

function contains(points: Point[], [x, y]: Point) {
  let inside = false;
  points.forEach(([ax, ay], i) => {
    const [bx, by] = points[(i + 1) % points.length];
    if ((ay > y) !== (by > y) && x < ax + (bx-ax)*(y-ay)/(by-ay)) inside = !inside;
  });
  return inside;
}

function overlaps(first: ZonePolygon, second: ZonePolygon) {
  const a = first.points as Point[], b = second.points as Point[];
  return contains(a,b[0]) || contains(b,a[0]) || a.some((p,i) =>
    b.some((q,j) => intersects(p,a[(i+1)%a.length],q,b[(j+1)%b.length])));
}

/** Keep manual boundaries and measurements authoritative, even after a rename. */
export function suggestZones(candidates: ZonePolygon[], saved: ZonePolygon[]): ZonePolygon[] {
  const result: ZonePolygon[] = [];
  const used = new Set(saved.map(z => z.zone_id));
  let next = 1;
  for (const { points } of candidates) {
    if (saved.length + result.length >= 32) break;
    while (used.has(`auto-${next}`)) next++;
    const draft = {zone_id: `auto-${next}`, points};
    if (validateZone(draft) || [...saved, ...result].some(z => overlaps(z, draft))) continue;
    result.push(draft);
    used.add(draft.zone_id);
  }
  return result;
}

// Exact decimal multiplication avoids flooring 100 × 0.29 to 28.
export function planningCount(area: string, density: string): number | null {
  const factors = [area.trim(), density.trim()];
  if (factors.some(v => v.length > 32 || !/^(?:\d+\.?\d*|\.\d+)$/.test(v) || Number(v) <= 0)) return null;
  const places = factors.reduce((n, v) => n + (v.split('.')[1]?.length ?? 0), 0);
  const product = factors.reduce((n, v) => n * BigInt(v.replace('.', '')), 1n);
  const count = Number(product / (10n ** BigInt(places)));
  return Number.isSafeInteger(count) ? count : null;
}

function capacityProblem(zone: ZonePolygon): string | null {
  if (zone.capacity != null) {
    if (!Number.isSafeInteger(zone.capacity) || zone.capacity <= 0) return 'Enter a positive whole number for the venue limit.';
    if ((zone.capacity_source?.trim().length ?? 0) < 3 || (zone.capacity_source?.length ?? 0) > 500)
      return 'Identify the venue limit source, owner and revision in 3–500 characters.';
  } else if (zone.capacity_source != null) return 'Enter the venue limit or clear its source.';
  return null;
}

function areaProblem(zone: ZonePolygon): string | null {
  const area = zone.floor_area_m2;
  const source = zone.area_source?.trim();
  if (area != null && (!Number.isFinite(area) || area <= 0)) return 'Enter a floor area greater than zero in square metres.';
  if (area != null && (!source || source.length < 3 || source.length > 500)) return 'Identify the floor area source in 3–500 characters.';
  if (area == null && zone.area_source != null) return 'Enter the floor area for this source, or clear both fields.';
  return null;
}

export function zoneReadiness(zone: ZonePolygon) {
  return {
    area: zone.floor_area_m2 != null && !areaProblem(zone),
    capacity: zone.capacity != null && !capacityProblem(zone),
    direction: zone.expected_direction != null && Object.hasOwn(imageDirections, zone.expected_direction),
  };
}

export function validateZone(zone: ZonePolygon): string | null {
  const problem = capacityProblem(zone) ?? areaProblem(zone);
  if (problem) return problem;
  if (zone.expected_direction != null && !zoneReadiness(zone).direction) return 'Choose an expected direction from the list.';
  const p = zone.points as [number,number][];
  if (!/^[A-Za-z0-9_-]{1,64}$/.test(zone.zone_id)) return 'Use letters, numbers, dashes or underscores for a zone ID.';
  if (p.length < 3 || p.length > 64) return 'Add 3–64 corners.';
  if (p.some(([x,y]) => !Number.isFinite(x) || !Number.isFinite(y) || x<0 || x>1 || y<0 || y>1)) return 'Corners must be inside the preview.';
  let twicePolygonArea = 0;
  for (let i=0;i<p.length;i++) {
    const a=p[i],b=p[(i+1)%p.length]; twicePolygonArea+=a[0]*b[1]-b[0]*a[1];
    if (a[0] === b[0] && a[1] === b[1]) return 'Move duplicate corners apart.';
    for (let j=i+2;j<p.length;j++) {
      if (i===0 && j===p.length-1) continue;
      const c=p[j],d=p[(j+1)%p.length];
      if (intersects(a,b,c,d)) return 'The polygon crosses itself. Redraw corners in order.';
    }
  }
  return Math.abs(twicePolygonArea)/2 <= 1e-6 ? 'Draw a polygon with a visible area.' : null;
}
