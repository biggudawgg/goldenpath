import { Check, CircleHelp, ExternalLink, MapPin, Navigation, Phone, X } from 'lucide-react'
import { Badge } from '@/components/ui/badge'
import { buttonVariants } from '@/components/ui/button'
import { Drawer, DrawerDescription, DrawerHeader, DrawerPanel, DrawerPopup, DrawerTitle } from '@/components/ui/drawer'
import { Spinner } from '@/components/ui/spinner'
import type { Fact, Hospital, HospitalLabels } from './api'

const minutes = (s?: number | null) => (s == null ? '–' : `${Math.max(1, Math.round(s / 60))} min`)
const when = (d: string | null) => (d ? new Date(`${d}T00:00:00`).toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' }) : '')
const telHref = (n: string) => `tel:${n.split(/[;,/]/)[0].replace(/[^\d+]/g, '')}` // OSM may hold several numbers

/** One fact with how far it can be trusted: the crew must see the difference between "checked" and "someone tagged it". */
export function FactLine({ label, fact }: { label: string; fact: Fact }) {
  const { available, status } = fact
  const icon = available === true ? <Check className="size-4" aria-hidden /> : available === false ? <X className="size-4" aria-hidden /> : <CircleHelp className="size-4" aria-hidden />
  const tone = status === 'verified' ? (available ? 'bg-emerald-100 text-emerald-700' : 'bg-red-100 text-red-700')
    : status === 'unverified' ? 'bg-amber-100 text-amber-700' : 'bg-zinc-100 text-zinc-400'
  const text = status === 'verified'
    ? `${available ? 'Available' : 'Not available'} · verified ${when(fact.checked_on)}${fact.checked_by ? ` by ${fact.checked_by}` : ''} (${fact.source})`
    : status === 'unverified' ? `${available ? 'Listed' : 'Listed as not available'} on OpenStreetMap · not verified` : 'Not checked'
  return (
    <li className="flex items-start gap-3 py-2">
      <span className={`mt-0.5 grid size-6 shrink-0 place-items-center rounded-full ${tone}`}>{icon}</span>
      <div className="min-w-0">
        <p className={`text-sm font-medium ${status === 'unknown' ? 'text-zinc-500' : ''}`}>{label}</p>
        <p className="text-xs text-zinc-500">{text}</p>
      </div>
    </li>
  )
}

/** Facility badges for a list row: only what is (said to be) available; verified ones solid. */
function Chips({ h, labels }: { h: Hospital; labels: HospitalLabels }) {
  const facts = Object.entries({ ...h.facilities, ...h.schemes }).filter(([, f]) => f.available)
  if (!facts.length) return <p className="text-xs text-zinc-400">No facilities checked yet</p>
  return (
    <div className="flex flex-wrap gap-1">
      {facts.map(([k, f]) => (
        <Badge key={k} variant={f.status === 'verified' ? 'success' : 'warning'} size="sm">
          {f.status === 'verified' ? '✓ ' : '? '}{(labels.facilities[k] ?? labels.schemes[k] ?? k).split(' (')[0]}
        </Badge>
      ))}
    </div>
  )
}

type ListProps = {
  open: boolean
  onOpenChange: (o: boolean) => void
  labels: HospitalLabels | null
  hospitals: Hospital[] | null
  error: string | null
  offline: boolean
  fromMap: boolean
  needs: string[]
  onNeeds: (n: string[]) => void
  onSelect: (h: Hospital) => void
}

export function HospitalList({ open, onOpenChange, labels, hospitals, error, offline, fromMap, needs, onNeeds, onSelect }: ListProps) {
  const toggle = (k: string) => onNeeds(needs.includes(k) ? needs.filter((n) => n !== k) : [...needs, k])
  return (
    <Drawer open={open} onOpenChange={onOpenChange}>
      <DrawerPopup showBar>
        <DrawerHeader>
          <DrawerTitle>Hospitals</DrawerTitle>
          <DrawerDescription>
            {fromMap ? 'No GPS position here: times are from the centre of the map. Move the map to change it.' : 'By predicted travel time from your position.'} Tap one for details.
          </DrawerDescription>
        </DrawerHeader>
        <DrawerPanel className="space-y-3">
          {labels && (
            <div className="flex flex-wrap gap-1.5" role="group" aria-label="Must have">
              {Object.entries({ ...labels.facilities, ...labels.schemes }).map(([k, label]) => (
                <button
                  key={k}
                  type="button"
                  aria-pressed={needs.includes(k)}
                  onClick={() => toggle(k)}
                  className={`rounded-full border px-2.5 py-1 text-xs ${needs.includes(k) ? 'border-red-500 bg-red-50 font-medium text-red-700' : 'border-zinc-200 text-zinc-600'}`}
                >
                  {label.split(' (')[0]}
                </button>
              ))}
            </div>
          )}
          {offline && <p role="status" className="rounded-xl bg-amber-50 p-3 text-sm text-amber-900">No signal: this is the list from your last connection. Travel times may be out of date.</p>}
          {needs.length > 0 && <p className="text-xs text-zinc-500">Showing hospitals where every selected facility is listed (verified or not). Unchecked hospitals are hidden.</p>}
          {error ? <p role="alert" className="text-sm text-red-600">{error}</p>
            : !hospitals ? <p className="flex items-center gap-2 text-sm text-zinc-500"><Spinner /> Finding hospitals…</p>
              : !hospitals.length ? <p className="text-sm text-zinc-500">No hospital within an hour has all of these listed. Remove a filter.</p>
                : (
                  <ul className="divide-y">
                    {hospitals.map((h) => (
                      <li key={h.id}>
                        <button type="button" onClick={() => onSelect(h)} className="flex w-full items-start gap-3 py-2.5 text-left">
                          <span className="w-14 shrink-0 pt-0.5 text-sm font-semibold tabular-nums">{minutes(h.eta_s)}</span>
                          <span className="min-w-0 flex-1 space-y-1">
                            <span className="block truncate font-medium">{h.name}</span>
                            {labels && <Chips h={h} labels={labels} />}
                          </span>
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
          <p className="text-xs text-zinc-400">✓ verified by a person · ? listed on OpenStreetMap, not verified. Free beds are not shown: no public live source exists.</p>
        </DrawerPanel>
      </DrawerPopup>
    </Drawer>
  )
}

type PanelProps = {
  hospital: Hospital | null
  labels: HospitalLabels | null
  onOpenChange: (o: boolean) => void
  onRoute: (h: Hospital) => void
  fromMap: boolean
}

export function HospitalPanel({ hospital: h, labels, onOpenChange, onRoute, fromMap }: PanelProps) {
  return (
    <Drawer open={!!h} onOpenChange={onOpenChange}>
      <DrawerPopup showBar>
        {h && labels && (
          <>
            <DrawerHeader>
              <DrawerTitle>{h.name}</DrawerTitle>
              <DrawerDescription>
                {h.eta_s != null && <strong className="text-zinc-900">{minutes(h.eta_s)} {fromMap ? 'from the map centre' : 'away'} · </strong>}
                {h.address ?? 'No address on record'}
              </DrawerDescription>
            </DrawerHeader>
            <DrawerPanel className="space-y-4">
              <div className="flex gap-2">
                <button type="button" onClick={() => onRoute(h)} className={buttonVariants({ variant: 'destructive', size: 'lg', className: 'flex-1' })}>
                  <Navigation aria-hidden /> Route here
                </button>
                {h.phone && (
                  <a href={telHref(h.phone.number)} className={buttonVariants({ variant: 'outline', size: 'lg', className: 'flex-1' })}>
                    <Phone aria-hidden /> Call
                  </a>
                )}
              </div>
              {h.phone && (
                <p className="text-xs text-zinc-500">
                  {h.phone.number} · {h.phone.status === 'verified' ? `verified ${when(h.phone.checked_on)}` : 'from OpenStreetMap, not verified'}
                </p>
              )}

              <section aria-labelledby="fac">
                <h3 id="fac" className="text-sm font-semibold">Facilities</h3>
                <ul className="divide-y">
                  {Object.entries(labels.facilities).map(([k, label]) => <FactLine key={k} label={label} fact={h.facilities[k]} />)}
                  {Object.entries(labels.schemes).map(([k, label]) => <FactLine key={k} label={label} fact={h.schemes[k]} />)}
                </ul>
              </section>

              <section className="space-y-1 text-sm">
                <h3 className="font-semibold">Emergency entrance</h3>
                <p className="flex items-start gap-2 text-zinc-600">
                  <MapPin className="mt-0.5 size-4 shrink-0" aria-hidden />
                  {h.entrance
                    ? `${h.entrance.status === 'verified' ? `Verified ${when(h.entrance.checked_on)} (${h.entrance.source})` : 'From OpenStreetMap, not verified'}. Routes go to it.`
                    : 'Not known. Routes go to the hospital building; the emergency gate may be elsewhere.'}
                </p>
              </section>

              {(h.osm_specialities.length > 0 || h.operator_type || h.beds_total) && (
                <section className="space-y-1 text-sm">
                  <h3 className="font-semibold">Also on OpenStreetMap (not verified)</h3>
                  {h.osm_specialities.length > 0 && <p className="text-zinc-600">Specialities: {h.osm_specialities.join(', ')}</p>}
                  {h.operator_type && <p className="text-zinc-600">Run by: {h.operator_type}</p>}
                  {h.beds_total && <p className="text-zinc-600">Beds in total: {h.beds_total} (not free beds)</p>}
                </section>
              )}

              {h.website && (
                <a href={h.website.startsWith('http') ? h.website : `https://${h.website}`} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-sm text-blue-600 underline">
                  Website <ExternalLink className="size-3.5" aria-hidden />
                </a>
              )}
              <p className="text-xs text-zinc-400">
                {h.verified_count ? `${h.verified_count} fact${h.verified_count > 1 ? 's' : ''} checked by a person.` : 'Nothing here has been checked by a person yet.'}{' '}
                Free beds and doctors on duty are not shown: there is no public live source.
              </p>
            </DrawerPanel>
          </>
        )}
      </DrawerPopup>
    </Drawer>
  )
}
