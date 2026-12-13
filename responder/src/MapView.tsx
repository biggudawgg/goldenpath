import { useEffect, useRef, useState, type CSSProperties } from 'react'
import { createPortal } from 'react-dom'
import * as maplibregl from 'maplibre-gl'
import type { GeoJSONSource } from 'maplibre-gl'
import 'maplibre-gl/dist/maplibre-gl.css'
import workerUrl from 'maplibre-gl/dist/maplibre-gl-worker.mjs?url'
import type { FeatureCollection } from 'geojson'
import { MapPin, Navigation } from 'lucide-react'
import { Ripple } from '@/components/ui/ripple'
import { getHeatmap, type RouteResponse } from './api'
import type { Fix } from './track'

// maplibre looks for its worker next to its own module file, which bundling moves: point it at the emitted asset
maplibregl.setWorkerUrl(workerUrl)

const STYLE = 'https://tiles.openfreemap.org/styles/liberty' // free OSM vector tiles, no key
const BENGALURU: [number, number] = [77.5946, 12.9716]
const TRAFFIC_MIN_ZOOM = 12 // below this a viewport holds most of the city's 15k segments
const LEVEL_COLOR = ['match', ['get', 'level'], 'green', '#22c55e', 'yellow', '#eab308', 'orange', '#f97316', 'red', '#ef4444', '#a1a1aa']

type FC = FeatureCollection
const EMPTY: FC = { type: 'FeatureCollection', features: [] }
const lonLat = (c: [number, number][]) => c.map(([lat, lon]) => [lon, lat])
const lines = (routes: { coords: [number, number][] }[]): FC => ({
  type: 'FeatureCollection',
  features: routes.filter((r) => r.coords.length > 1).map((r) => ({
    type: 'Feature', properties: {}, geometry: { type: 'LineString', coordinates: lonLat(r.coords) },
  })),
})

/** Accuracy circle as a polygon, so its radius is true metres at every zoom. */
function circle(lat: number, lon: number, r: number): FC {
  const pts = Array.from({ length: 49 }, (_, i) => {
    const a = (i / 48) * 2 * Math.PI
    return [lon + (r * Math.sin(a)) / (111320 * Math.cos((lat * Math.PI) / 180)), lat + (r * Math.cos(a)) / 110540]
  })
  return { type: 'FeatureCollection', features: [{ type: 'Feature', properties: {}, geometry: { type: 'Polygon', coordinates: [pts] } }] }
}

type Props = {
  fix: Fix | null
  follow: boolean
  onUserMove: () => void
  route: RouteResponse | null
  destination: [number, number] | null
  showTraffic: boolean
  showAlternatives: boolean
  /** Map tapped (not dragged) at [lat, lon]. */
  onPick: (at: [number, number]) => void
}

export function MapView({ fix, follow, onUserMove, route, destination, showTraffic, showAlternatives, onPick }: Props) {
  const box = useRef<HTMLDivElement>(null)
  const map = useRef<maplibregl.Map | null>(null)
  const [ready, setReady] = useState(false)
  const [zoomedOut, setZoomedOut] = useState(false)
  const [meEl] = useState(() => document.createElement('div'))
  const [destEl] = useState(() => document.createElement('div'))
  const me = useRef<maplibregl.Marker | null>(null)
  const dest = useRef<maplibregl.Marker | null>(null)
  const userMove = useRef(onUserMove)
  const pick = useRef(onPick)
  useEffect(() => {
    userMove.current = onUserMove
    pick.current = onPick
  })

  useEffect(() => {
    const m = new maplibregl.Map({ container: box.current!, style: STYLE, center: BENGALURU, zoom: 13, attributionControl: false })
    m.addControl(new maplibregl.AttributionControl({ compact: true }), 'top-right') // bottom is covered by the trip panel
    map.current = m
    me.current = new maplibregl.Marker({ element: meEl })
    dest.current = new maplibregl.Marker({ element: destEl, anchor: 'bottom' })
    m.on('dragstart', () => userMove.current())
    m.on('click', (e) => pick.current([e.lngLat.lat, e.lngLat.lng]))
    // keyboard: arrow keys pan (maplibre), Enter sets the destination under the centre crosshair
    const canvas = m.getCanvas()
    canvas.setAttribute('aria-label', 'Map. Arrow keys move it; Enter sets the destination at the centre.')
    canvas.addEventListener('keydown', (e) => {
      if (e.key.startsWith('Arrow')) userMove.current() // stop following the vehicle, or the next GPS fix pulls the map back
      if (e.key === 'Enter') {
        const c = m.getCenter()
        pick.current([c.lat, c.lng])
      }
    })
    m.on('load', () => {
      for (const id of ['heat', 'alt', 'gap', 'best', 'acc']) m.addSource(id, { type: 'geojson', data: EMPTY })
      m.addLayer({ id: 'heat', type: 'line', source: 'heat', paint: { 'line-color': LEVEL_COLOR as never, 'line-width': 3, 'line-opacity': 0.8 } })
      m.addLayer({ id: 'alt', type: 'line', source: 'alt', layout: { 'line-cap': 'round', 'line-join': 'round' }, paint: { 'line-color': '#71717a', 'line-width': 4, 'line-opacity': 0.6, 'line-dasharray': [2, 1.5] } })
      m.addLayer({ id: 'gap', type: 'line', source: 'gap', layout: { 'line-cap': 'round' }, paint: { 'line-color': '#2563eb', 'line-width': 3, 'line-opacity': 0.7, 'line-dasharray': [1, 2] } })
      m.addLayer({ id: 'best-casing', type: 'line', source: 'best', layout: { 'line-cap': 'round', 'line-join': 'round' }, paint: { 'line-color': '#ffffff', 'line-width': 10 } })
      m.addLayer({ id: 'best', type: 'line', source: 'best', layout: { 'line-cap': 'round', 'line-join': 'round' }, paint: { 'line-color': '#2563eb', 'line-width': 6 } })
      m.addLayer({ id: 'acc', type: 'fill', source: 'acc', paint: { 'fill-color': '#3b82f6', 'fill-opacity': 0.12 } })
      setReady(true)
    })
    return () => m.remove()
  }, [meEl, destEl])

  // own position
  useEffect(() => {
    const m = map.current
    if (!ready || !m || !fix) return
    ;(m.getSource('acc') as GeoJSONSource).setData(circle(fix.lat, fix.lon, Math.max(fix.accuracy_m ?? 0, 5)))
    me.current!.setLngLat([fix.lon, fix.lat]).addTo(m)
    if (follow) m.easeTo({ center: [fix.lon, fix.lat], duration: 600 })
  }, [ready, fix, follow])

  // show the whole route once per plan while not following (the preview); the crew sees where it goes before starting
  const fitted = useRef<string | null>(null)
  useEffect(() => {
    const m = map.current
    if (!ready || !m || !route || follow || fitted.current === route.route_request_id) return
    fitted.current = route.route_request_id
    const b = new maplibregl.LngLatBounds()
    for (const [lat, lon] of route.best.coords) b.extend([lon, lat])
    if (fix) b.extend([fix.lon, fix.lat])
    if (!b.isEmpty()) m.fitBounds(b, { padding: { top: 130, bottom: 360, left: 70, right: 70 }, maxZoom: 16, duration: 600 })
  }, [ready, route, follow, fix])

  // routes
  useEffect(() => {
    const m = map.current
    if (!ready || !m) return
    ;(m.getSource('best') as GeoJSONSource).setData(route ? lines([route.best]) : EMPTY)
    ;(m.getSource('alt') as GeoJSONSource).setData(route && showAlternatives ? lines(route.alternatives) : EMPTY)
  }, [ready, route, showAlternatives])

  // the graph holds main roads only, so a route starts and ends at the nearest one: dash the stretch to the vehicle and the pin
  useEffect(() => {
    const m = map.current
    if (!ready || !m) return
    const c = route?.best.coords ?? []
    const legs: { coords: [number, number][] }[] = []
    if (c.length && fix) legs.push({ coords: [[fix.lat, fix.lon], c[0]] })
    if (c.length && destination) legs.push({ coords: [c[c.length - 1], destination] })
    ;(m.getSource('gap') as GeoJSONSource).setData(lines(legs))
  }, [ready, route, fix, destination])

  useEffect(() => {
    if (!ready || !map.current) return
    if (destination) dest.current!.setLngLat([destination[1], destination[0]]).addTo(map.current)
    else dest.current!.remove()
  }, [ready, destination])

  // traffic heatmap around the visible area, refreshed every 60 s (CONTRACTS §3) and when the view leaves the loaded area
  useEffect(() => {
    const m = map.current
    if (!ready || !m) return
    const src = m.getSource('heat') as GeoJSONSource
    if (!showTraffic) {
      src.setData(EMPTY)
      return
    }
    let alive = true
    let loaded: maplibregl.LngLatBounds | null = null
    // following the vehicle moves the map every GPS fix; refetching on each moveend cost ~1.5 GB of data an hour
    const load = (force: unknown = false) => {
      if (m.getZoom() < TRAFFIC_MIN_ZOOM) {
        setZoomedOut(true)
        loaded = null
        return src.setData(EMPTY)
      }
      setZoomedOut(false)
      const b = m.getBounds()
      if (force !== true && loaded?.contains(b.getSouthWest()) && loaded.contains(b.getNorthEast())) return
      const dy = (b.getNorth() - b.getSouth()) / 2
      const dx = (b.getEast() - b.getWest()) / 2
      const area = new maplibregl.LngLatBounds([b.getWest() - dx, b.getSouth() - dy], [b.getEast() + dx, b.getNorth() + dy])
      loaded = area
      getHeatmap([area.getSouth(), area.getWest(), area.getNorth(), area.getEast()])
        .then((h) => {
          if (alive) src.setData({
            type: 'FeatureCollection',
            features: h.segments.map((s) => ({ type: 'Feature', properties: { level: s.level }, geometry: { type: 'LineString', coordinates: lonLat(s.coords) } })),
          })
        })
        .catch(() => {
          loaded = null // retry on the next move
        }) // keep the last layer; the trip card already badges data problems
    }
    load()
    m.on('moveend', load)
    const t = setInterval(() => load(true), 60_000)
    return () => {
      alive = false
      m.off('moveend', load)
      clearInterval(t)
    }
  }, [ready, showTraffic])

  return (
    <div className="group absolute inset-0">
      <div ref={box} className="size-full" />
      <span className="pointer-events-none absolute top-1/2 left-1/2 hidden size-8 -translate-1/2 rounded-full border-2 border-red-500 group-has-[canvas:focus-visible]:block" aria-hidden />
      {showTraffic && zoomedOut && (
        <p className="pointer-events-none absolute top-20 left-1/2 -translate-x-1/2 rounded-full bg-white/90 px-3 py-1 text-xs text-zinc-600 shadow">
          Zoom in to see traffic
        </p>
      )}
      {createPortal(
        <div className="relative size-24" style={{ '--foreground': '#3b82f6' } as CSSProperties}>
          <Ripple mainCircleSize={30} numCircles={2} className="mask-none" />
          <div className="absolute top-1/2 left-1/2 grid size-9 -translate-x-1/2 -translate-y-1/2 place-items-center rounded-full border-[3px] border-white bg-blue-600 text-white shadow-lg">
            <Navigation className="size-4" style={{ transform: `rotate(${fix?.heading ?? 0}deg)` }} fill="currentColor" aria-label="Your vehicle" />
          </div>
        </div>,
        meEl,
      )}
      {createPortal(<MapPin className="size-9 fill-red-500 text-white drop-shadow" aria-label="Destination" />, destEl)}
    </div>
  )
}
