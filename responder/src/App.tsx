import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { Briefcase, CloudRain, Layers, LocateFixed, MessageSquare } from 'lucide-react'
import { AnimatedCircularProgressBar } from '@/components/ui/animated-circular-progress-bar'
import { AnimatedShinyText } from '@/components/ui/animated-shiny-text'
import { Avatar, AvatarFallback } from '@/components/ui/avatar'
import { Badge } from '@/components/ui/badge'
import { Drawer, DrawerHeader, DrawerPanel, DrawerPopup, DrawerTitle } from '@/components/ui/drawer'
import { DynamicContainer, DynamicIsland, DynamicIslandProvider, useDynamicIslandSize } from '@/components/ui/dynamic-island'
import { FloatingPanelBody, FloatingPanelContent, FloatingPanelHeader, FloatingPanelRoot, FloatingPanelTrigger } from '@/components/ui/floating-panel'
import { Switch } from '@/components/ui/switch'
import { toastManager } from '@/components/ui/toast'
import CountUp from '@/components/CountUp'
import HoldButton from '@/components/kokonutui/hold-button'
import ProfileDropdown from '@/components/kokonutui/profile-dropdown'
import {
  AuthError, clearAssignment, getAssignment, getForecast, getMessages, getWeather, HttpError, loadSession, logout,
  planRoute, postLocation, recheckRoute, sendMessage, setSharing as apiSetSharing,
  type Assignment, type Forecast, type Message, type RouteResponse, type Session, type VehicleStatus, type Weather,
} from './api'
import { JobSheet } from './JobSheet'
import { Login } from './Login'
import { MapView } from './MapView'
import { Messages } from './Messages'
import { acceptFix, addMileage, Outbox, shouldSend, type Fix, type Mileage } from './track'

const today = () => new Date().toLocaleDateString('en-CA')
const stored = <T,>(key: string, fallback: T): T => {
  try {
    return (JSON.parse(localStorage.getItem(key) ?? 'null') as T) ?? fallback
  } catch {
    return fallback
  }
}

export default function App() {
  const [session, setSession] = useState<Session | null>(loadSession)
  if (!session) return <Login onLogin={setSession} />
  return (
    <DynamicIslandProvider initialSize="long">
      <Responder session={session} onLogout={() => setSession(null)} />
    </DynamicIslandProvider>
  )
}

function useNow(everyMs: number) {
  const [now, setNow] = useState(Date.now)
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), everyMs)
    return () => clearInterval(t)
  }, [everyMs])
  return now
}

/** Runs `fn` now and every `ms` while `enabled`; restarts when `deps` change. */
function usePoll(fn: () => Promise<void>, ms: number, enabled: boolean, deps: unknown[]) {
  const ref = useRef(fn)
  ref.current = fn
  useEffect(() => {
    if (!enabled) return
    const run = () => void ref.current().catch(() => {})
    run()
    const t = setInterval(run, ms)
    return () => clearInterval(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ms, enabled, ...deps])
}

type Tone = 'green' | 'amber' | 'red'
const DOT: Record<Tone, string> = { green: 'bg-emerald-400', amber: 'bg-amber-400', red: 'bg-red-500' }

function Island({ tone, text, alert }: { tone: Tone; text: string; alert: { title: string; body: string } | null }) {
  const { setSize } = useDynamicIslandSize()
  useEffect(() => setSize(alert ? 'large' : 'long'), [alert, setSize])
  return (
    <div className="h-24" role="status" aria-live="polite">
      <DynamicIsland id="tracking">
        <DynamicContainer className="flex size-full items-center gap-3 px-4 text-left text-white">
          {alert ? (
            <div className="min-w-0">
              <p className="text-sm font-semibold">{alert.title}</p>
              <p className="truncate text-xs text-white/70">{alert.body}</p>
            </div>
          ) : (
            <>
              <span className={`size-3 shrink-0 rounded-full ${DOT[tone]} ${tone === 'green' ? 'animate-pulse' : ''}`} aria-hidden />
              {tone === 'green'
                ? <AnimatedShinyText className="truncate text-sm text-emerald-300">{text}</AnimatedShinyText>
                : <span className="truncate text-sm">{text}</span>}
            </>
          )}
        </DynamicContainer>
      </DynamicIsland>
    </div>
  )
}

function RailButton({ label, count, onClick, children }: { label: string; count?: number; onClick: () => void; children: ReactNode }) {
  return (
    <button type="button" onClick={onClick} className="flex flex-col items-center gap-1 text-[10px] text-zinc-600" aria-label={count ? `${label}, ${count} new` : label}>
      <span className="relative grid size-10 place-items-center rounded-full bg-blue-50 text-blue-600">
        {children}
        {!!count && <Badge variant="error" className="absolute -top-1 -right-1 h-4 min-w-4 px-1 text-[10px]">{count}</Badge>}
      </span>
      {label}
    </button>
  )
}

function Responder({ session, onLogout }: { session: Session; onLogout: () => void }) {
  const vid = session.vehicle_id!
  const now = useNow(1000)
  const [sharing, setSharingState] = useState(true)
  const [fix, setFix] = useState<Fix | null>(null)
  const [gpsError, setGpsError] = useState<string | null>(null)
  const [lastSentAt, setLastSentAt] = useState<number | null>(null)
  const [queued, setQueued] = useState(0)
  const [sendFailing, setSendFailing] = useState(false)
  const [status, setStatus] = useState<VehicleStatus>(() => stored('gp_status', 'available'))
  const [mileage, setMileage] = useState<Mileage>(() => stored('gp_mileage', { day: today(), m: 0 }))
  const [assignment, setAssignment] = useState<Assignment | null>(null)
  const [route, setRoute] = useState<RouteResponse | null>(null)
  const [routeError, setRouteError] = useState<string | null>(null)
  const [routeVersion, setRouteVersion] = useState(0)
  const [messages, setMessages] = useState<Message[]>([])
  const [lastSeen, setLastSeen] = useState(() => stored(`gp_seen_${vid}`, 0))
  const [weather, setWeather] = useState<Weather | null>(null)
  const [forecast, setForecast] = useState<Forecast | null>(null)
  const [follow, setFollow] = useState(true)
  const [showTraffic, setShowTraffic] = useState(false)
  const [showAlt, setShowAlt] = useState(true)
  const [open, setOpen] = useState<'job' | 'messages' | 'weather' | null>(null)
  const [alert, setAlert] = useState<{ title: string; body: string } | null>(null)

  const outbox = useRef(new Outbox())
  const lastAccepted = useRef<Fix | null>(null)
  const lastQueued = useRef<Fix | null>(null)
  const fixRef = useRef(fix)
  fixRef.current = fix
  const statusRef = useRef(status)
  statusRef.current = status
  const assignmentId = useRef<number | null>(null)
  const lastMsgId = useRef(0)

  const handle = useCallback((e: unknown) => {
    if (e instanceof AuthError) onLogout()
  }, [onLogout])

  const notify = useCallback((title: string, body: string) => {
    setAlert({ title, body })
    navigator.vibrate?.(200)
    setTimeout(() => setAlert(null), 5000)
  }, [])

  // --- location sharing ---------------------------------------------------
  const flush = useCallback(async () => {
    const ok = await outbox.current.flush((f) =>
      postLocation(vid, f, statusRef.current).then(
        () => setLastSentAt(Date.now()),
        (e) => {
          if (e instanceof HttpError && e.status === 422) return // a fix the server rejects would block the queue forever
          throw e
        },
      ))
    if (!loadSession()) return onLogout() // a 401 cleared the session
    if (ok === null) return
    setQueued(outbox.current.items.length)
    setSendFailing(!ok)
  }, [vid, onLogout])

  useEffect(() => {
    if (!sharing) return
    if (!('geolocation' in navigator)) {
      setGpsError('This browser cannot share location')
      return
    }
    const id = navigator.geolocation.watchPosition(
      (p) => {
        setGpsError(null)
        const { latitude, longitude, accuracy, heading, speed } = p.coords
        const f: Fix = {
          lat: latitude, lon: longitude, accuracy_m: accuracy ?? null, t: p.timestamp,
          heading: heading != null && heading >= 0 && heading < 360 ? heading : null,
          speed_kph: speed != null && speed >= 0 ? Math.min(speed * 3.6, 300) : null,
        }
        const prev = lastAccepted.current
        if (!acceptFix(prev, f)) return
        lastAccepted.current = f
        setFix(f)
        setMileage((m) => addMileage(m, prev, f, today()))
        if (shouldSend(lastQueued.current, f)) {
          lastQueued.current = f
          outbox.current.push(f)
          void flush()
        }
      },
      (e) => setGpsError(e.code === e.PERMISSION_DENIED ? 'Location permission denied' : 'No GPS signal'),
      { enableHighAccuracy: true, maximumAge: 2000, timeout: 20000 },
    )
    return () => navigator.geolocation.clearWatch(id)
  }, [sharing, flush])

  // retry the queue while offline
  useEffect(() => {
    if (!queued) return
    const t = setInterval(() => void flush(), 10_000)
    const online = () => void flush()
    window.addEventListener('online', online)
    return () => {
      clearInterval(t)
      window.removeEventListener('online', online)
    }
  }, [queued, flush])

  // keep the screen (and so GPS) on while sharing
  useEffect(() => {
    if (!sharing || !('wakeLock' in navigator)) return
    let lock: WakeLockSentinel | null = null
    let alive = true
    const get = () => {
      if (document.visibilityState !== 'visible') return
      navigator.wakeLock.request('screen').then((l) => {
        if (alive) lock = l
        else void l.release()
      }, () => {})
    }
    get()
    document.addEventListener('visibilitychange', get)
    return () => {
      alive = false
      document.removeEventListener('visibilitychange', get)
      void lock?.release()
    }
  }, [sharing])

  useEffect(() => localStorage.setItem('gp_mileage', JSON.stringify(mileage)), [mileage])

  const changeStatus = useCallback(async (s: VehicleStatus) => {
    setStatus(s)
    statusRef.current = s
    localStorage.setItem('gp_status', JSON.stringify(s))
    const f = fixRef.current
    if (f) await postLocation(vid, { ...f, t: Date.now() }, s).then(() => setLastSentAt(Date.now()), handle)
  }, [vid, handle])

  async function toggleSharing() {
    if (sharing) {
      setSharingState(false)
      await apiSetSharing(vid, false).catch(handle)
    } else {
      lastQueued.current = null
      setSharingState(true)
    }
  }

  // --- job, messages, weather ---------------------------------------------
  usePoll(async () => {
    try {
      const a = await getAssignment(vid)
      if (a && a.assignment_id !== assignmentId.current) notify('New job', a.label)
      assignmentId.current = a?.assignment_id ?? null
      setAssignment(a)
      const fresh = await getMessages(vid, lastMsgId.current)
      if (fresh.length) {
        if (lastMsgId.current) {
          const theirs = fresh.filter((m) => m.from !== session.username)
          if (theirs.length) notify('Message from dispatch', theirs[theirs.length - 1].body)
        }
        lastMsgId.current = fresh[fresh.length - 1].id
        setMessages((ms) => [...ms, ...fresh].slice(-100))
      }
    } catch (e) {
      handle(e)
    }
  }, 5000, true, [vid])

  usePoll(async () => {
    setWeather(await getWeather())
    setForecast(await getForecast())
  }, 600_000, true, [])

  // plan the job's route from where we are, then re-check every 30 s (CONTRACTS §3)
  const hasFix = fix != null
  useEffect(() => {
    if (!assignment) {
      setRoute(null)
      setRouteError(null)
      return
    }
    let alive = true
    let rid: string | null = null
    const run = async () => {
      const f = fixRef.current
      if (!f) return setRouteError('Waiting for GPS to plan the route')
      const from: [number, number] = [f.lat, f.lon]
      try {
        let r: RouteResponse
        try {
          r = rid ? await recheckRoute(rid, from) : await planRoute(from, assignment.destination)
        } catch (e) {
          if (!(rid && e instanceof HttpError && e.status === 404)) throw e
          r = await planRoute(from, assignment.destination) // prediction service restarted
        }
        if (!alive) return
        rid = r.route_request_id
        setRoute(r)
        setRouteError(null)
        if (r.changed) {
          setRouteVersion((v) => v + 1)
          toastManager.add({ title: 'Route changed', description: 'A faster way was found', type: 'info' })
        }
      } catch {
        if (alive) setRouteError('Route unavailable, retrying…')
      }
    }
    void run()
    const t = setInterval(run, 30_000)
    return () => {
      alive = false
      clearInterval(t)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [assignment?.assignment_id, hasFix])

  // --- derived --------------------------------------------------------------
  const unread = messages.filter((m) => m.id > lastSeen && m.from !== session.username).length
  const rainy = !!weather && (weather.rain_mm_h > 0 || !!forecast?.hours.some((h) => (h.precip_probability ?? 0) >= 50))
  const age = lastSentAt ? Math.max(0, Math.round((now - lastSentAt) / 1000)) : null
  const [tone, text]: [Tone, string] =
    !sharing ? ['red', 'Not sharing location']
      : gpsError ? ['red', gpsError]
        : sendFailing ? ['red', `Offline · ${queued} queued`]
          : !fix ? ['amber', 'Finding GPS…']
            : (fix.accuracy_m ?? 0) > 50 ? ['amber', `Weak GPS · ±${Math.round(fix.accuracy_m!)} m`]
              : ['green', age == null ? 'Tracking live' : `Tracking live · ${age}s ago`]

  function openPanel(p: typeof open) {
    setOpen(p)
    if (p === 'messages' && messages.length) {
      const top = messages[messages.length - 1].id
      setLastSeen(top)
      localStorage.setItem(`gp_seen_${vid}`, JSON.stringify(top))
    }
  }

  async function arrive() {
    await clearAssignment(vid).catch(handle)
    assignmentId.current = null
    setAssignment(null)
    await changeStatus('busy')
  }

  const action = assignment
    ? status === 'en_route'
      ? { key: 'arrive', label: 'Hold when arrived', done: 'Arrived', variant: 'green' as const, run: arrive }
      : { key: 'start', label: 'Hold to start job', done: 'En route', variant: 'red' as const, run: () => changeStatus('en_route') }
    : status !== 'available'
      ? { key: 'free', label: 'Hold when available', done: 'Available', variant: 'blue' as const, run: () => changeStatus('available') }
      : null

  const speed = Math.round(fix?.speed_kph ?? 0)
  const initials = session.username.slice(0, 2).toUpperCase()

  return (
    <main className="relative h-dvh overflow-hidden bg-zinc-100">
      <MapView
        fix={fix}
        follow={follow}
        onUserMove={() => setFollow(false)}
        route={route}
        destination={assignment?.destination ?? null}
        showTraffic={showTraffic}
        showAlternatives={showAlt}
      />

      {/* top: crew chip, menu */}
      <header className="pointer-events-none absolute inset-x-0 top-0 flex items-start justify-between p-3">
        <div className="pointer-events-auto flex items-center gap-2 rounded-full bg-white/95 py-1.5 pr-4 pl-1.5 shadow-md">
          <Avatar className="size-9"><AvatarFallback>{initials}</AvatarFallback></Avatar>
          <div className="leading-tight">
            <p className="text-sm font-semibold">Hi {session.username}</p>
            <p className="text-xs text-zinc-500">{vid}</p>
          </div>
        </div>
        <div className="pointer-events-auto">
          <ProfileDropdown
            accounts={[{ id: vid, name: session.username, email: vid, initials }]}
            items={[{ label: sharing ? 'Stop sharing location' : 'Start sharing location', onSelect: () => void toggleSharing() }]}
            status={status}
            onStatusChange={(s) => void changeStatus(s)}
            onSignOut={() => void logout().then(onLogout)}
          />
        </div>
      </header>

      {/* left rail */}
      <nav className="absolute top-24 left-3 flex flex-col gap-3 rounded-full bg-white/95 px-1.5 py-3 shadow-md" aria-label="Quick actions">
        <RailButton label="Messages" count={unread} onClick={() => openPanel('messages')}><MessageSquare className="size-5" aria-hidden /></RailButton>
        {assignment && <RailButton label="Job" onClick={() => openPanel('job')}><Briefcase className="size-5" aria-hidden /></RailButton>}
        <RailButton label="Weather" count={rainy ? 1 : 0} onClick={() => openPanel('weather')}><CloudRain className="size-5" aria-hidden /></RailButton>
      </nav>

      {/* right controls */}
      <div className="absolute top-1/2 right-3 flex -translate-y-1/2 flex-col gap-1 rounded-full bg-white/95 p-1.5 shadow-md">
        <FloatingPanelRoot>
          <FloatingPanelTrigger title="Map layers" className="size-10 justify-center rounded-full border-0 px-0">
            <Layers className="size-5" aria-label="Map layers" />
          </FloatingPanelTrigger>
          <FloatingPanelContent className="w-64">
            <FloatingPanelHeader>Map layers</FloatingPanelHeader>
            <FloatingPanelBody className="space-y-3">
              <label className="flex items-center justify-between text-sm">Live traffic<Switch checked={showTraffic} onCheckedChange={setShowTraffic} /></label>
              <label className="flex items-center justify-between text-sm">Alternative routes<Switch checked={showAlt} onCheckedChange={setShowAlt} /></label>
            </FloatingPanelBody>
          </FloatingPanelContent>
        </FloatingPanelRoot>
        <button
          type="button"
          onClick={() => setFollow(true)}
          className={`grid size-10 place-items-center rounded-full ${follow ? 'text-blue-600' : 'text-zinc-700'}`}
          aria-label="Recenter on my vehicle"
          aria-pressed={follow}
        >
          <LocateFixed className="size-5" aria-hidden />
        </button>
      </div>

      {/* bottom: tracking pill, job card, action bar */}
      <section className="absolute inset-x-0 bottom-0 space-y-2 p-3">
        <Island tone={tone} text={text} alert={alert} />
        <JobSheet
          assignment={assignment}
          route={route}
          routeError={routeError}
          routeVersion={routeVersion}
          status={status}
          fix={fix}
          open={open === 'job'}
          onOpenChange={(o) => setOpen(o ? 'job' : null)}
        />
        <div className="flex items-center justify-between gap-2 rounded-3xl bg-white p-3 shadow-lg">
          <div className="w-20 text-center">
            <p className="text-lg font-semibold tabular-nums"><CountUp to={mileage.m / 1000} decimals={1} duration={0.6} /></p>
            <p className="text-xs text-zinc-500">km today</p>
          </div>
          {action ? (
            <HoldButton
              key={action.key}
              variant={action.variant}
              completeLabel={action.done}
              onHoldComplete={() => void action.run()}
              className="h-14 flex-1 rounded-full text-base"
            >
              {action.label}
            </HoldButton>
          ) : (
            <p className="flex-1 text-center text-sm text-zinc-500">Available · waiting for a job</p>
          )}
          <div className="w-20" aria-label={`Speed ${speed} kilometres per hour`}>
            <AnimatedCircularProgressBar
              value={Math.min(speed, 120)}
              max={120}
              gaugePrimaryColor="#2563eb"
              gaugeSecondaryColor="#e4e4e7"
              className="mx-auto size-14 text-sm font-semibold"
              label={speed}
            />
            <p className="text-center text-xs text-zinc-500">km/h</p>
          </div>
        </div>
      </section>

      <Messages
        open={open === 'messages'}
        onOpenChange={(o) => openPanel(o ? 'messages' : null)}
        messages={messages}
        me={session.username}
        onSend={async (body) => {
          await sendMessage(vid, body).catch((e) => {
            handle(e)
            throw e
          })
          const fresh = await getMessages(vid, lastMsgId.current)
          if (fresh.length) {
            lastMsgId.current = fresh[fresh.length - 1].id
            setMessages((ms) => [...ms, ...fresh].slice(-100))
          }
        }}
      />

      <Drawer open={open === 'weather'} onOpenChange={(o) => setOpen(o ? 'weather' : null)}>
        <DrawerPopup showBar>
          <DrawerHeader><DrawerTitle>Weather</DrawerTitle></DrawerHeader>
          <DrawerPanel className="space-y-3">
            {weather ? (
              <>
                <p className="text-sm">
                  Now: <strong>{weather.rain_mm_h > 0 ? `${weather.rain_mm_h} mm/h rain` : 'dry'}</strong>
                  {weather.temperature_c != null && ` · ${Math.round(weather.temperature_c)} °C`}
                  {weather.source === 'mock' && <Badge variant="warning" className="ml-2">Simulated</Badge>}
                </p>
                {rainy && <p className="rounded-xl bg-amber-50 p-3 text-sm text-amber-900">Rain expected. Routes avoid flood-prone roads while it rains.</p>}
                <ul className="divide-y text-sm">
                  {forecast?.hours.map((h) => (
                    <li key={h.timestamp} className="flex justify-between py-2">
                      <span>{new Date(h.timestamp).toLocaleTimeString(undefined, { hour: 'numeric' })}</span>
                      <span className="tabular-nums">{h.rain_mm_h} mm/h · {h.precip_probability ?? '–'}%</span>
                    </li>
                  ))}
                </ul>
              </>
            ) : (
              <p className="text-sm text-zinc-500">Weather unavailable</p>
            )}
          </DrawerPanel>
        </DrawerPopup>
      </Drawer>
    </main>
  )
}
