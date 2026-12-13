import { describe, expect, it } from 'vitest'
import { acceptFix, addMileage, bearingDeg, compass, distanceM, type Fix } from './track'

const fix = (lat: number, lon: number, t: number, accuracy_m: number | null = 5): Fix =>
  ({ lat, lon, t, accuracy_m, heading: null, speed_kph: null })

const A = fix(12.9756, 77.605, 0)
const NORTH_100M = 100 / 111195 // degrees of latitude in ~100 m

describe('track', () => {
  it('measures distance', () => {
    expect(distanceM(A, fix(A.lat + NORTH_100M, A.lon, 0))).toBeCloseTo(100, 0)
  })

  it('rejects vague, stale and impossible fixes', () => {
    expect(acceptFix(null, A)).toBe(true)
    expect(acceptFix(null, fix(A.lat, A.lon, 0, 150))).toBe(false)
    expect(acceptFix(A, fix(A.lat, A.lon, 0))).toBe(false) // same time
    expect(acceptFix(A, fix(A.lat + NORTH_100M, A.lon, 10_000))).toBe(true) // 36 km/h
    expect(acceptFix(A, fix(A.lat + 10 * NORTH_100M, A.lon, 10_000))).toBe(false) // 360 km/h
  })

  it('gives a compass direction', () => {
    expect(compass(bearingDeg(A, fix(A.lat + 0.01, A.lon, 0)))).toBe('N')
    expect(compass(bearingDeg(A, fix(A.lat, A.lon + 0.01, 0)))).toBe('E')
    expect(compass(bearingDeg(A, fix(A.lat - 0.01, A.lon - 0.01, 0)))).toBe('SW')
    expect(compass(359)).toBe('N')
  })

  it('adds mileage, ignores jitter, resets each day', () => {
    let m = addMileage({ day: 'd1', m: 0 }, null, A, 'd1')
    m = addMileage(m, A, fix(A.lat + NORTH_100M, A.lon, 10_000), 'd1')
    expect(m.m).toBeCloseTo(100, 0)
    expect(addMileage(m, A, fix(A.lat + 0.00003, A.lon, 10_000), 'd1').m).toBe(m.m) // ~3 m jitter
    expect(addMileage(m, null, A, 'd2')).toEqual({ day: 'd2', m: 0 })
  })
})
