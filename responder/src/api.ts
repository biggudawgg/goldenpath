// Typed client for the Person 1 backend (CONTRACTS §1, §5) and the prediction service (§2).
import type { Fix } from './track'

const BACKEND = (import.meta.env.VITE_BACKEND_URL ?? 'http://localhost:8000').replace(/\/$/, '')
const PREDICT = (import.meta.env.VITE_PREDICTION_URL ?? 'http://localhost:8001').replace(/\/$/, '')

export type VehicleStatus = 'available' | 'en_route' | 'busy'
export type Session = { token: string; role: string; vehicle_id: string | null; expires_at: string; username: string }
export type Assignment = { assignment_id: number; destination: [number, number]; label: string; note: string | null; created_at: string }
export type Message = { id: number; from: string; role: string; body: string; created_at: string }
export type Weather = { timestamp: string; rain_mm_h: number; temperature_c: number | null; source: string }
export type Forecast = { source: string; hours: { timestamp: string; rain_mm_h: number; precip_probability: number | null }[] }
export type Route = {
  route_id: string; eta_s: number; distance_m: number; extra_time_s: number
  segment_ids: string[]; coords: [number, number][]; reasons: string[]
}
export type RouteResponse = {
  route_request_id: string; generated_at: string; data_source: 'live' | 'historical' | 'simulated'; stale: boolean
  best: Route; alternatives: Route[]; time_saved_s: number; changed?: boolean
}
export type HeatSegment = { segment_id: string; coords: [number, number][]; level: string; speed_kph: number }

const SESSION_KEY = 'gp_session'

export class AuthError extends Error {}
export class HttpError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

export function loadSession(): Session | null {
  try {
    const s = JSON.parse(localStorage.getItem(SESSION_KEY) ?? 'null') as Session | null
    return s && new Date(s.expires_at) > new Date() ? s : null
  } catch {
    return null
  }
}

export function clearSession() {
  localStorage.removeItem(SESSION_KEY)
}

async function req<T>(url: string, init: RequestInit = {}, auth = true): Promise<T> {
  const s = loadSession()
  const headers: Record<string, string> = { 'Content-Type': 'application/json' }
  if (auth && s) headers.Authorization = `Bearer ${s.token}`
  const r = await fetch(url, { ...init, headers })
  if (r.status === 401 && auth) {
    clearSession()
    throw new AuthError('Session expired')
  }
  if (!r.ok) {
    const detail = await r.json().then((b) => b?.detail, () => null)
    throw new HttpError(r.status, typeof detail === 'string' ? detail : `HTTP ${r.status}`)
  }
  return r.json() as Promise<T>
}

const json = (body: unknown): RequestInit => ({ method: 'POST', body: JSON.stringify(body) })

export async function login(username: string, password: string): Promise<Session> {
  const r = await req<Omit<Session, 'username'>>(`${BACKEND}/api/auth/login`, json({ username, password }), false)
  const s = { ...r, username }
  localStorage.setItem(SESSION_KEY, JSON.stringify(s))
  return s
}

export async function logout() {
  await req(`${BACKEND}/api/auth/logout`, { method: 'POST' }).catch(() => {})
  clearSession()
}

const v = (vid: string) => `${BACKEND}/api/vehicles/${encodeURIComponent(vid)}`

export const postLocation = (vid: string, f: Fix, status?: VehicleStatus) =>
  req(`${v(vid)}/location`, json({
    lat: f.lat, lon: f.lon, accuracy_m: f.accuracy_m, heading: f.heading, speed_kph: f.speed_kph,
    timestamp: new Date(f.t).toISOString(), ...(status && { status }),
  }))

export const setSharing = (vid: string, sharing: boolean) => req(`${v(vid)}/sharing`, json({ sharing }))
export const getAssignment = (vid: string) => req<{ assignment: Assignment | null }>(`${v(vid)}/assignment`).then((r) => r.assignment)
export const clearAssignment = (vid: string) => req(`${v(vid)}/assignment/clear`, { method: 'POST' })
export const getMessages = (vid: string, sinceId: number) =>
  req<{ messages: Message[] }>(`${v(vid)}/messages?since_id=${sinceId}`).then((r) => r.messages)
export const sendMessage = (vid: string, body: string) => req(`${v(vid)}/messages`, json({ body }))

export const getWeather = () => req<Weather>(`${BACKEND}/api/weather/current`, {}, false)
export const getForecast = () => req<Forecast>(`${BACKEND}/api/weather/forecast?hours=6`, {}, false)

export const planRoute = (origin: [number, number], destination: [number, number], vehicle_type = 'ambulance') =>
  req<RouteResponse>(`${PREDICT}/v1/route`, json({ origin, destination, vehicle_type, alternatives: 2, avoid_flood: true }), false)

export const recheckRoute = (rid: string, from: [number, number]) =>
  req<RouteResponse>(`${PREDICT}/v1/route/${rid}?from_lat=${from[0]}&from_lon=${from[1]}`, {}, false)

/** bbox = [south, west, north, east] */
export const getHeatmap = (bbox: [number, number, number, number]) =>
  req<{ data_source: string; stale: boolean; segments: HeatSegment[] }>(`${PREDICT}/v1/heatmap?horizon_min=0&bbox=${bbox.join(',')}`, {}, false)
