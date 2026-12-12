import { describe, expect, it } from 'vitest'
import { acceptFix, addMileage, distanceM, Outbox, QUEUE_MAX, shouldSend, type Fix } from './track'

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

  it('throttles sends by time or distance', () => {
    expect(shouldSend(null, A)).toBe(true)
    expect(shouldSend(A, fix(A.lat, A.lon, 2000))).toBe(false)
    expect(shouldSend(A, fix(A.lat, A.lon, 5000))).toBe(true)
    expect(shouldSend(A, fix(A.lat + NORTH_100M / 2, A.lon, 1000))).toBe(true) // 50 m
  })

  it('flushes oldest first and stops at the first failure', async () => {
    const box = new Outbox()
    ;[1, 2, 3].forEach((t) => box.push(fix(A.lat, A.lon, t)))
    const sent: number[] = []
    const ok = await box.flush(async (f) => {
      if (f.t === 2 && sent.length === 1) throw new Error('offline')
      sent.push(f.t)
    })
    expect(ok).toBe(false)
    expect(sent).toEqual([1])
    expect(box.items.map((f) => f.t)).toEqual([2, 3])
    expect(await box.flush(async (f) => void sent.push(f.t))).toBe(true)
    expect(sent).toEqual([1, 2, 3])
    for (let i = 0; i < QUEUE_MAX + 10; i++) box.push(fix(A.lat, A.lon, i))
    expect(box.items.length).toBe(QUEUE_MAX)
    expect(box.items[0].t).toBe(10) // oldest dropped
  })

  it('adds mileage, ignores jitter, resets each day', () => {
    let m = addMileage({ day: 'd1', m: 0 }, null, A, 'd1')
    m = addMileage(m, A, fix(A.lat + NORTH_100M, A.lon, 10_000), 'd1')
    expect(m.m).toBeCloseTo(100, 0)
    expect(addMileage(m, A, fix(A.lat + 0.00003, A.lon, 10_000), 'd1').m).toBe(m.m) // ~3 m jitter
    expect(addMileage(m, null, A, 'd2')).toEqual({ day: 'd2', m: 0 })
  })
})
