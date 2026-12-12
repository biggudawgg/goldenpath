// GPS fix handling for the responder phone: filtering, send throttle, offline queue, daily mileage. No DOM, unit-tested.

export type Fix = {
  lat: number
  lon: number
  accuracy_m: number | null
  heading: number | null
  speed_kph: number | null
  t: number // ms since epoch, device time
}

const MAX_ACCURACY_M = 100
const MAX_KPH = 200
export const SEND_EVERY_MS = 5000
export const SEND_EVERY_M = 25
export const QUEUE_MAX = 500

export function distanceM(a: { lat: number; lon: number }, b: { lat: number; lon: number }): number {
  const r = Math.PI / 180
  const dLat = (b.lat - a.lat) * r
  const dLon = (b.lon - a.lon) * r
  const h = Math.sin(dLat / 2) ** 2 + Math.cos(a.lat * r) * Math.cos(b.lat * r) * Math.sin(dLon / 2) ** 2
  return 2 * 6371008.8 * Math.asin(Math.sqrt(h))
}

/** Drop fixes that are too vague, or imply an impossible jump from the last good one. */
export function acceptFix(prev: Fix | null, next: Fix): boolean {
  if (next.accuracy_m != null && next.accuracy_m > MAX_ACCURACY_M) return false
  if (!prev) return true
  if (next.t <= prev.t) return false // stale or duplicate
  return (distanceM(prev, next) / ((next.t - prev.t) / 1000)) * 3.6 <= MAX_KPH
}

/** Send a fix every SEND_EVERY_MS, or sooner once the vehicle has moved SEND_EVERY_M. */
export function shouldSend(lastSent: Fix | null, next: Fix): boolean {
  return !lastSent || next.t - lastSent.t >= SEND_EVERY_MS || distanceM(lastSent, next) >= SEND_EVERY_M
}

/** Fixes waiting to be uploaded, oldest first. Keeps the newest QUEUE_MAX when offline for long. */
export class Outbox {
  items: Fix[] = []
  private busy = false

  push(f: Fix) {
    this.items.push(f)
    if (this.items.length > QUEUE_MAX) this.items.splice(0, this.items.length - QUEUE_MAX)
  }

  /** Upload in order; stop at the first failure so nothing is skipped. True if the queue emptied, null if a flush is already running. */
  async flush(send: (f: Fix) => Promise<void>): Promise<boolean | null> {
    if (this.busy) return null
    this.busy = true
    try {
      while (this.items.length) {
        await send(this.items[0])
        this.items.shift()
      }
      return true
    } catch {
      return false
    } finally {
      this.busy = false
    }
  }
}

export type Mileage = { day: string; m: number }

/** Add the step between two accepted fixes to today's total; GPS jitter smaller than the fix's own error is ignored. */
export function addMileage(total: Mileage, prev: Fix | null, next: Fix, day: string): Mileage {
  const base = total.day === day ? total : { day, m: 0 }
  if (!prev) return base
  const d = distanceM(prev, next)
  return d > Math.max(10, next.accuracy_m ?? 0) ? { day, m: base.m + d } : base
}
