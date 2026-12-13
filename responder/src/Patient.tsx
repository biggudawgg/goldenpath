import { useEffect, useMemo, useRef, useState } from 'react'
import { Mic, MicOff, Phone, Stethoscope } from 'lucide-react'
import { Badge } from '@/components/ui/badge'
import { buttonVariants } from '@/components/ui/button'
import { Drawer, DrawerDescription, DrawerHeader, DrawerPanel, DrawerPopup, DrawerTitle } from '@/components/ui/drawer'
import { Spinner } from '@/components/ui/spinner'
import { getHospitals, HttpError, type Hospital, type HospitalLabels } from './api'
import { CONDITIONS, detect, evidence, suggest as rank, type ConditionKey, type Evidence } from './triage'

// Web Speech API: in Chrome/Edge/Android/Safari; not in TypeScript's DOM types yet, so the little we use is typed here
type SpeechResult = { isFinal: boolean; 0: { transcript: string } }
type Recognition = {
  lang: string; continuous: boolean; interimResults: boolean
  onresult: ((e: { resultIndex: number; results: ArrayLike<SpeechResult> }) => void) | null
  onerror: ((e: { error: string }) => void) | null
  onend: (() => void) | null
  start(): void; stop(): void
}
const SpeechCtor = (window as unknown as Record<string, (new () => Recognition) | undefined>).SpeechRecognition
  ?? (window as unknown as Record<string, (new () => Recognition) | undefined>).webkitSpeechRecognition
const LANGS = [['en-IN', 'English'], ['hi-IN', 'हिन्दी'], ['kn-IN', 'ಕನ್ನಡ']] as const

const minutes = (s?: number | null) => (s == null ? '–' : `${Math.max(1, Math.round(s / 60))} min`)
const telHref = (n: string) => `tel:${n.split(/[;,/]/)[0].replace(/[^\d+]/g, '')}`

const BADGE = { verified: ['success', '✓'], listed: ['warning', '?'], hint: ['warning', '~'], none: ['outline', '–'] } as const

function Option({ title, h, evidence: ev, labels, onOpen, onRoute }: {
  title: string; h: Hospital; evidence: Evidence[]; labels: HospitalLabels; onOpen: () => void; onRoute: () => void
}) {
  const unsure = ev.some((e) => e.level !== 'verified')
  return (
    <div className="space-y-2 rounded-2xl border border-zinc-200 p-3">
      <p className="text-xs font-medium tracking-wide text-red-600 uppercase">{title}</p>
      <button type="button" onClick={onOpen} className="block w-full text-left" aria-label={`${h.name}, ${minutes(h.eta_s)}. Open details`}>
        <span className="flex items-baseline justify-between gap-2">
          <span className="truncate font-semibold">{h.name}</span>
          <span className="shrink-0 text-sm font-semibold tabular-nums">{minutes(h.eta_s)}</span>
        </span>
        <span className="mt-1 flex flex-wrap gap-1">
          {ev.map((e) => (
            <Badge key={e.need} size="sm" variant={BADGE[e.level][0]}>
              {BADGE[e.level][1]} {(labels.facilities[e.need] ?? labels.schemes[e.need] ?? e.need).split(' (')[0]}{e.hint ? ` (lists ${e.hint})` : ''}
            </Badge>
          ))}
        </span>
      </button>
      {unsure && <p className="text-xs text-amber-800">Not confirmed by a person: call ahead before going.</p>}
      <div className="flex gap-2">
        <button type="button" onClick={onRoute} className={buttonVariants({ variant: 'destructive', className: 'flex-1' })}>Route here</button>
        {h.phone && <a href={telHref(h.phone.number)} className={buttonVariants({ variant: 'outline', className: 'flex-1' })}><Phone aria-hidden /> Call ahead</a>}
      </div>
    </div>
  )
}

type Props = {
  open: boolean
  onOpenChange: (o: boolean) => void
  at: [number, number] | null
  fromMap: boolean
  labels: HospitalLabels | null
  onOpenHospital: (h: Hospital) => void
  onRoute: (h: Hospital) => void
  /** The patient record the suggestions were made for (null when cleared); shown on the trip card, never stored. */
  onRecord: (summary: string | null) => void
}

/** Describe the patient (voice or typing) -> conditions the crew confirms -> nearest emergency vs best match. */
export function Patient({ open, onOpenChange, at, fromMap, labels: knownLabels, onOpenHospital, onRoute, onRecord }: Props) {
  const [text, setText] = useState('') // health details: kept in memory only, never stored or sent
  const [lang, setLang] = useState<string>('en-IN')
  const [listening, setListening] = useState(false)
  const [speechError, setSpeechError] = useState<string | null>(null)
  const [manual, setManual] = useState<Partial<Record<ConditionKey, boolean>>>({})
  const [result, setResult] = useState<{ closest: Hospital | null; best: { h: Hospital; evidence: Evidence[] } | null; needs: string[]; labels: HospitalLabels; offline: boolean } | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const rec = useRef<Recognition | null>(null)
  const base = useRef('')

  const detected = useMemo(() => detect(text), [text])
  const active = (Object.keys(CONDITIONS) as ConditionKey[])
    .filter((k) => manual[k] ?? detected.some((d) => d.key === k))
  const needs = [...new Set(active.flatMap((k) => CONDITIONS[k].needs))]

  useEffect(() => () => rec.current?.stop(), [])

  function listen() {
    if (listening) return rec.current?.stop()
    if (!SpeechCtor) return setSpeechError('This browser cannot turn speech into text. Type instead.')
    const r = new SpeechCtor()
    r.lang = lang
    r.continuous = true
    r.interimResults = true
    base.current = text ? `${text.trim()} ` : ''
    r.onresult = (e) => {
      let said = ''
      for (let i = 0; i < e.results.length; i++) said += e.results[i][0].transcript
      setText(base.current + said)
    }
    r.onerror = (e) => setSpeechError(e.error === 'not-allowed' ? 'Microphone permission denied' : e.error === 'network' ? 'Speech needs a network connection. Type instead.' : `Speech stopped (${e.error})`)
    r.onend = () => setListening(false)
    rec.current = r
    setSpeechError(null)
    setListening(true)
    r.start()
  }

  async function suggest() {
    if (!at) return setError('Waiting for the map or GPS')
    onRecord(active.length ? active.map((k) => CONDITIONS[k].label).join(', ') : null)
    setBusy(true)
    setError(null)
    try {
      // the 100 nearest by travel time, ranked here: evidence (verified > listed > related speciality) needs every hospital, not a filtered few
      const r = await getHospitals(at, [], 100)
      setResult({ ...rank(r.hospitals, needs), needs, labels: { facilities: r.facilities, schemes: r.schemes }, offline: !!r.offline })
    } catch (e) {
      setError(e instanceof HttpError && e.status < 500 ? e.message : 'Hospitals unavailable. Try again.')
    } finally {
      setBusy(false)
    }
  }

  function reset() {
    rec.current?.stop()
    onRecord(null)
    setText('')
    setManual({})
    setResult(null)
    setError(null)
  }

  const labels = result?.labels ?? knownLabels
  return (
    <Drawer open={open} onOpenChange={(o) => { if (!o) rec.current?.stop(); onOpenChange(o) }}>
      <DrawerPopup showBar>
        <DrawerHeader>
          <DrawerTitle>Patient</DrawerTitle>
          <DrawerDescription>Say or type what you see. GoldenPath suggests hospitals; you decide.</DrawerDescription>
        </DrawerHeader>
        <DrawerPanel className="space-y-3">
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={listen}
              aria-pressed={listening}
              className={`grid size-14 shrink-0 place-items-center rounded-full text-white shadow ${listening ? 'animate-pulse bg-red-600' : 'bg-red-500'}`}
              aria-label={listening ? 'Stop listening' : 'Speak'}
            >
              {listening ? <MicOff className="size-6" aria-hidden /> : <Mic className="size-6" aria-hidden />}
            </button>
            <div className="flex gap-1" role="group" aria-label="Language">
              {LANGS.map(([code, name]) => (
                <button key={code} type="button" aria-pressed={lang === code} disabled={listening} onClick={() => setLang(code)}
                  className={`rounded-full border px-2.5 py-1 text-xs ${lang === code ? 'border-red-500 bg-red-50 text-red-700' : 'border-zinc-200 text-zinc-600'}`}>
                  {name}
                </button>
              ))}
            </div>
          </div>
          <label className="block">
            <span className="sr-only">Situation</span>
            <textarea
              value={text}
              onChange={(e) => setText(e.target.value)}
              rows={3}
              placeholder="e.g. 60 year old, chest pain and sweating for 20 minutes"
              className="w-full rounded-xl border border-zinc-200 p-3 text-sm"
            />
          </label>
          {speechError && <p role="alert" className="text-xs text-red-600">{speechError}</p>}

          <div>
            <p className="mb-1.5 text-sm font-medium">Needs <span className="font-normal text-zinc-500">(tap to correct)</span></p>
            <div className="flex flex-wrap gap-1.5">
              {(Object.keys(CONDITIONS) as ConditionKey[]).map((k) => {
                const on = active.includes(k)
                const why = detected.find((d) => d.key === k)
                return (
                  <button key={k} type="button" aria-pressed={on} onClick={() => setManual((m) => ({ ...m, [k]: !on }))}
                    className={`rounded-full border px-2.5 py-1 text-xs ${on ? 'border-red-500 bg-red-50 font-medium text-red-700' : 'border-zinc-200 text-zinc-500'}`}
                    title={why ? `heard "${why.evidence}"` : undefined}>
                    {CONDITIONS[k].label}{on && why && manual[k] === undefined ? ` · "${why.evidence}"` : ''}
                  </button>
                )
              })}
            </div>
          </div>

          <div className="flex gap-2">
            <button type="button" onClick={() => void suggest()} disabled={busy}
              className={buttonVariants({ variant: 'default', size: 'lg', className: 'flex-1' })}>
              {busy ? <Spinner /> : <Stethoscope aria-hidden />} Suggest hospitals
            </button>
            <button type="button" onClick={reset} className={buttonVariants({ variant: 'outline', size: 'lg' })}>Clear</button>
          </div>
          {error && <p role="alert" className="text-sm text-red-600">{error}</p>}

          {result && labels && (
            <div className="space-y-2">
              {fromMap && <p role="status" className="text-xs text-zinc-500">No GPS position: times are from the centre of the map.</p>}
              {result.offline && (
                <p role="status" className="rounded-xl bg-amber-50 p-3 text-sm text-amber-900">
                  No signal: suggestions come from your last saved hospital list and may not fit this patient or place. Call ahead.
                </p>
              )}
              {result.closest && (
                <Option title={result.best?.h.id === result.closest.id ? 'Closest, and best equipped' : 'Closest emergency department'}
                  h={result.closest} evidence={(result.needs.length ? result.needs : ['emergency']).map((n) => evidence(result.closest!, n))} labels={labels}
                  onOpen={() => onOpenHospital(result.closest!)} onRoute={() => onRoute(result.closest!)} />
              )}
              {result.best && result.best.h.id !== result.closest?.id && (
                <Option title={`Best equipped for: ${active.map((k) => CONDITIONS[k].label).join(', ')}`} h={result.best.h} evidence={result.best.evidence} labels={labels}
                  onOpen={() => onOpenHospital(result.best!.h)} onRoute={() => onRoute(result.best!.h)} />
              )}
              {result.needs.length > 0 && !result.best && (
                <p className="rounded-xl bg-amber-50 p-3 text-sm text-amber-900">
                  No hospital within an hour lists {result.needs.map((n) => (labels.facilities[n] ?? n).split(' (')[0].toLowerCase()).join(' + ')} or a related speciality.
                  Go to the closest and call ahead.
                </p>
              )}
              {!result.closest && <p className="text-sm text-zinc-500">No hospital within an hour.</p>}
              <p className="text-xs text-zinc-400">
                ✓ verified · ? listed on OpenStreetMap · ~ related speciality listed · – not known. Suggestions only: the crew decides. What you said stays on this phone;
                {SpeechCtor ? ' speech-to-text is done by the browser (Chrome sends the audio to Google).' : ''}
              </p>
            </div>
          )}
        </DrawerPanel>
      </DrawerPopup>
    </Drawer>
  )
}
