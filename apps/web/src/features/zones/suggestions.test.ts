import { describe, expect, it } from 'vitest';
import { planningCount, suggestZones, validateZone } from './suggestions';

it('rounds area scenarios down without inventing a venue limit', () => {
  expect(planningCount('100', '0.29')).toBe(29);
  expect(planningCount('12.5', '1.5')).toBe(18);
  for (const bad of ['', '0', '-1', 'Infinity', '1e5', '1x']) {
    expect(planningCount(bad, '2')).toBeNull();
    expect(planningCount('2', bad)).toBeNull();
  }
  const zone = suggestZones(2)[0];
  expect(validateZone({...zone, capacity: 20})).toBeTruthy();
  expect(validateZone({...zone, capacity_source: 'Plan'})).toBeTruthy();
  expect(validateZone({...zone, capacity: 1.5, capacity_source: 'Plan'})).toBeTruthy();
  expect(validateZone({...zone, capacity: 20, capacity_source: 'Plan, venue manager, revision 2'})).toBeNull();
});

describe('zone drafts', () => {
  it('generates adjacent normalized regions with unique IDs avoiding existing names', () => {
    const zones = suggestZones(3, ['auto-1']);
    expect(zones).toHaveLength(3);
    expect(new Set(zones.map(z => z.zone_id)).size).toBe(3);
    expect(zones.some(z => z.zone_id === 'auto-1')).toBe(false);
    expect(zones.every(z => validateZone(z) === null)).toBe(true);
    expect(zones[0].points[1][0]).toBe(zones[1].points[0][0]);
    expect(zones[2].points[1][0]).toBe(1);
    expect(zones.every(z => z.capacity == null)).toBe(true);
  });
  it('rejects invalid counts and invalid or crossing polygons', () => {
    expect(() => suggestZones(0)).toThrow();
    expect(() => suggestZones(3.5)).toThrow();
    expect(validateZone({zone_id:'bad',points:[[0,0],[1,1],[0,1],[1,0]]})).toBeTruthy();
    expect(validateZone({zone_id:'bad',points:[[0,0],[.5,.5],[1,1]]})).toBeTruthy();
    expect(validateZone({zone_id:'bad',points:[[0,0],[2,0],[0,1]]})).toBeTruthy();
  });
});
