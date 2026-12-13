import { describe, expect, it } from 'vitest'
import { detect, suggest } from './triage'

const keys = (t: string) => detect(t).map((d) => d.key).sort()

describe('triage', () => {
  it('finds conditions with the words that matched', () => {
    const d = detect('Male, 55, severe chest pain and sweating')
    expect(d).toEqual([{ key: 'cardiac', label: 'Heart attack / chest pain', needs: ['cardiac'], evidence: 'chest pain' }])
    expect(keys('Bike accident, head injury, the rider is unconscious')).toEqual(['trauma'])
    expect(keys('Fire in a kitchen, burns on both arms')).toEqual(['burns'])
    expect(keys('Pregnant woman, contractions every 5 minutes')).toEqual(['maternity'])
    expect(keys('Face drooping and slurred speech since 20 minutes')).toEqual(['stroke'])
  })

  it('combines conditions and reads ages', () => {
    expect(keys('A 6 year old fell from the terrace')).toEqual(['child', 'trauma'])
    expect(keys('A 40-year-old with a fracture')).toEqual(['trauma'])
    expect(keys('baby with burns')).toEqual(['burns', 'child'])
  })

  it('ignores negated mentions', () => {
    expect(keys('No chest pain, not pregnant, fever and vomiting')).toEqual([])
    expect(keys('denies chest pain but has slurred speech')).toEqual(['stroke'])
    expect(keys('no chest pain at first, now chest pain is severe')).toEqual(['cardiac']) // a later, positive mention counts
    expect(keys('सीने में दर्द नहीं है')).toEqual([])
  })

  it('understands Hindi and Kannada', () => {
    expect(keys('मरीज को सीने में दर्द है')).toEqual(['cardiac'])
    expect(keys('ರಸ್ತೆ ಅಪಘಾತ, ಮಗು ಗಾಯಗೊಂಡಿದೆ')).toEqual(['child', 'trauma'])
    expect(keys('ಗರ್ಭಿಣಿ ಮಹಿಳೆ')).toEqual(['maternity'])
  })

  it('does not match inside other words', () => {
    expect(keys('patient is stable, mild heartburn')).toEqual([])
    expect(keys('stabbed in the arm')).toEqual(['trauma'])
    expect(keys('childbirth started an hour ago')).toEqual(['maternity'])
    expect(keys('a heatstroke? no, a stroke: slurred speech')).toEqual(['stroke'])
  })

  it('finds nothing in an empty or unrelated description', () => {
    expect(detect('')).toEqual([])
    expect(keys('high fever and cough')).toEqual([])
  })
})

describe('hospital suggestions', () => {
  const fact = (available: boolean | null, status: 'verified' | 'unverified' | 'unknown') => ({ available, status, source: null, checked_on: null, checked_by: null })
  const h = (id: string, eta: number, opts: { er?: boolean; specs?: string[]; cardiac?: ['verified' | 'unverified', boolean] } = {}) => ({
    id, name: id, lat: 0, lon: 0, address: null, website: null, operator_type: null, beds_total: null, osm_specialities: opts.specs ?? [],
    facilities: { emergency: opts.er ? fact(true, 'unverified') : fact(null, 'unknown'), cardiac: opts.cardiac ? fact(opts.cardiac[1], opts.cardiac[0]) : fact(null, 'unknown') },
    schemes: { pmjay: fact(null, 'unknown') }, entrance: null, phone: null, destination: [0, 0] as [number, number], eta_s: eta, verified_count: 0,
  })

  it('offers the closest emergency department and the best equipped', () => {
    const hs = [h('clinic', 60), h('er', 120, { er: true }), h('cardio', 300, { specs: ['cardiology'] }), h('far-cathlab', 900, { cardiac: ['verified', true] })]
    const { closest, best } = suggest(hs, ['cardiac'])
    expect(closest?.id).toBe('er')
    expect(best?.h.id).toBe('far-cathlab') // verified beats a nearer hint
    expect(suggest(hs.slice(0, 3), ['cardiac']).best).toMatchObject({ h: { id: 'cardio' }, evidence: [{ level: 'hint', hint: 'cardiology' }] })
  })

  it('never suggests a hospital verified not to have it, and says when nothing fits', () => {
    const hs = [h('no-cathlab', 60, { er: true, specs: ['cardiology'], cardiac: ['verified', false] }), h('plain', 90, { er: true })]
    expect(suggest(hs, ['cardiac']).best).toBeNull()
    expect(suggest(hs, []).best).toBeNull()
    expect(suggest([], ['cardiac'])).toEqual({ closest: null, best: null })
  })
})
