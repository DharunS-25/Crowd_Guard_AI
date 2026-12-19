import type { ZonePolygon } from './ZoneEditor';

export const imageDirections = {
  N: 'Up', NE: 'Up right', E: 'Right', SE: 'Down right',
  S: 'Down', SW: 'Down left', W: 'Left', NW: 'Up left',
} as const;

/** Geometric drafts; these do not identify operational venue areas. */
export function suggestZones(count: number, existingIds: string[] = []): ZonePolygon[] {
  if (!Number.isInteger(count) || count < 2 || count > 6) throw new Error('Choose 2–6 regions.');
  const used = new Set(existingIds);
  let next = 1;
  return Array.from({length: count}, (_, i) => {
    while (used.has(`auto-${next}`)) next++;
    const zone_id = `auto-${next++}`; used.add(zone_id);
    return {zone_id, points:[[i/count,0],[(i+1)/count,0],[(i+1)/count,1],[i/count,1]]};
  });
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

export function validateZone(zone: ZonePolygon): string | null {
  if (zone.capacity != null) {
    if (!Number.isSafeInteger(zone.capacity) || zone.capacity <= 0) return 'Enter a positive whole number for the venue limit.';
    if ((zone.capacity_source?.trim().length ?? 0) < 3 || (zone.capacity_source?.length ?? 0) > 500)
      return 'Identify the venue limit source, owner and revision in 3–500 characters.';
  } else if (zone.capacity_source != null) return 'Enter the venue limit or clear its source.';
  const area = zone.floor_area_m2;
  const source = zone.area_source?.trim();
  if (area != null && (!Number.isFinite(area) || area <= 0)) return 'Enter a floor area greater than zero in square metres.';
  if (area != null && (!source || source.length < 3 || source.length > 500)) return 'Identify the floor area source in 3–500 characters.';
  if (area == null && zone.area_source != null) return 'Enter the floor area for this source, or clear both fields.';
  if (zone.expected_direction != null && !Object.hasOwn(imageDirections, zone.expected_direction)) return 'Choose an expected direction from the list.';
  const p = zone.points as [number,number][];
  if (!/^[A-Za-z0-9_-]{1,64}$/.test(zone.zone_id)) return 'Use letters, numbers, dashes or underscores for a zone ID.';
  if (p.length < 3 || p.length > 64) return 'Add 3–64 corners.';
  if (p.some(([x,y]) => !Number.isFinite(x) || !Number.isFinite(y) || x<0 || x>1 || y<0 || y>1)) return 'Corners must be inside the preview.';
  let twicePolygonArea = 0;
  const cross = (a:number[],b:number[],c:number[]) => (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0]);
  for (let i=0;i<p.length;i++) {
    const a=p[i],b=p[(i+1)%p.length]; twicePolygonArea+=a[0]*b[1]-b[0]*a[1];
    for (let j=i+2;j<p.length;j++) {
      if (i===0 && j===p.length-1) continue;
      const c=p[j],d=p[(j+1)%p.length];
      if (cross(a,b,c)*cross(a,b,d)<0 && cross(c,d,a)*cross(c,d,b)<0) return 'The polygon crosses itself. Redraw corners in order.';
    }
  }
  return Math.abs(twicePolygonArea)/2 <= 1e-6 ? 'Draw a polygon with a visible area.' : null;
}
