import { describe, expect, it } from 'vitest';
import { planningCount, suggestZones, validateZone, zoneReadiness } from './suggestions';

const scene = [
  { zone_id:'auto-1', points:[[.1,.2],[.3,.1],[.4,.4],[.25,.5],[.1,.4]] },
  { zone_id:'auto-2', points:[[.6,.5],[.8,.3],[.9,.7],[.8,.8]] },
];

describe("zone readiness", () => {
  const zone = suggestZones(scene, [])[0];
  it("keeps counts available for an unmeasured layout", () => {
    expect(validateZone(zone)).toBeNull();
    expect(zoneReadiness(zone)).toEqual({ area: false, capacity: false, direction: false });
  });
  it("checks area, capacity and direction independently", () => {
    const measured = { ...zone, floor_area_m2: 24, area_source: "Plan A3", expected_direction: "E" as const };
    expect(zoneReadiness(measured)).toEqual({ area: true, capacity: false, direction: true });
    const full = { ...measured, capacity: 40, capacity_source: "Manager, level 1, rev 2" };
    expect(zoneReadiness(full)).toEqual({ area: true, capacity: true, direction: true });
    expect(zoneReadiness({ ...full, area_source: "  a ", capacity: 1.5 })).toEqual({
      area: false, capacity: false, direction: true,
    });
    expect(zoneReadiness({ ...full, floor_area_m2: Infinity, capacity_source: "x".repeat(501) })).toEqual({
      area: false, capacity: false, direction: true,
    });
  });
});

it('rounds area scenarios down without inventing a venue limit', () => {
  expect(planningCount('100', '0.29')).toBe(29);
  expect(planningCount('12.5', '1.5')).toBe(18);
  for (const bad of ['', '0', '-1', 'Infinity', '1e5', '1x']) {
    expect(planningCount(bad, '2')).toBeNull();
    expect(planningCount('2', bad)).toBeNull();
  }
  const zone = suggestZones(scene, [])[0];
  expect(validateZone({...zone, capacity: 20})).toBeTruthy();
  expect(validateZone({...zone, capacity_source: 'Plan'})).toBeTruthy();
  expect(validateZone({...zone, capacity: 1.5, capacity_source: 'Plan'})).toBeTruthy();
  expect(validateZone({...zone, capacity: 20, capacity_source: 'Plan, venue manager, revision 2'})).toBeNull();
});

describe('zone drafts', () => {
  it('keeps the detected geometry and skips duplicates and existing regions', () => {
    expect(suggestZones([], [])).toEqual([]);
    expect(suggestZones([...scene, ...scene], [])).toEqual(scene);
    expect(suggestZones(scene, [scene[0]])).toEqual([scene[1]]);
    expect(suggestZones(scene, [{zone_id:'auto-1',points:[[.15,.3],[.21,.3],[.2,.35]]}])).toEqual([scene[1]]);
    expect(suggestZones([{...scene[0],capacity:300}], [])).toEqual([scene[0]]);
  });
  it('rejects invalid or crossing polygons', () => {
    expect(validateZone({zone_id:'bad',points:[[0,0],[1,1],[0,1],[1,0]]})).toBeTruthy();
    expect(validateZone({zone_id:'bad',points:[[0,0],[.5,.5],[1,1]]})).toBeTruthy();
    expect(validateZone({zone_id:'bad',points:[[0,0],[2,0],[0,1]]})).toBeTruthy();
  });
});
