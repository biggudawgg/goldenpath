// Typed client for the backend's public weather API (CONTRACTS §1) and the prediction service (§2). No sign-in.

const BACKEND = (import.meta.env.VITE_BACKEND_URL ?? 'http://localhost:8000').replace(/\/$/, '')
const PREDICT = (import.meta.env.VITE_PREDICTION_URL ?? 'http://localhost:8001').replace(/\/$/, '')

/** Where this vehicle is going. Chosen by the crew on the map, kept in localStorage. */
export type Trip = { destination: [number, number]; label: string; started: boolean; created_at: string }
export type Weather = { timestamp: string; rain_mm_h: number; temperature_c: number | null; source: string }
export type Forecast = { source: string; hours: { timestamp: string; rain_mm_h: number; precip_probability: number | null }[] }
export type Route = {
  route_id: string; eta_s: number; distance_m: number; extra_time_s: number
  segment_ids: string[]; coords: [number, number][]; reasons: string[]
  signals: number; level_crossings: number
}
export type RouteResponse = {
  route_request_id: string; generated_at: string; data_source: 'live' | 'historical' | 'simulated'; stale: boolean
  best: Route; alternatives: Route[]; time_saved_s: number; changed?: boolean
  destination_road: string | null
}
export type HeatSegment = { segment_id: string; coords: [number, number][]; level: string; speed_kph: number }

export class HttpError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

async function req<T>(url: string, init: RequestInit = {}): Promise<T> {
  const r = await fetch(url, { ...init, headers: { 'Content-Type': 'application/json' } })
  if (!r.ok) {
    const detail = await r.json().then((b) => b?.detail, () => null)
    throw new HttpError(r.status, typeof detail === 'string' ? detail : `HTTP ${r.status}`)
  }
  return r.json() as Promise<T>
}

export const getWeather = () => req<Weather>(`${BACKEND}/api/weather/current`)
export const getForecast = () => req<Forecast>(`${BACKEND}/api/weather/forecast?hours=6`)

export const planRoute = (origin: [number, number], destination: [number, number]) =>
  req<RouteResponse>(`${PREDICT}/v1/route`, {
    method: 'POST',
    body: JSON.stringify({ origin, destination, alternatives: 2, avoid_flood: true }),
  })

export const recheckRoute = (rid: string, from: [number, number]) =>
  req<RouteResponse>(`${PREDICT}/v1/route/${rid}?from_lat=${from[0]}&from_lon=${from[1]}`)

/** bbox = [south, west, north, east]. Grey (not enough data) roads are left out: drawn, they cover every road and hide real congestion. */
export const getHeatmap = (bbox: [number, number, number, number]) =>
  req<{ data_source: string; stale: boolean; segments: HeatSegment[] }>(`${PREDICT}/v1/heatmap?horizon_min=0&hide_grey=true&bbox=${bbox.join(',')}`)
