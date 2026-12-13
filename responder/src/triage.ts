// What the crew said about the patient -> facilities the hospital needs. Plain keyword rules, run on the phone:
// predictable, explainable ("matched 'chest pain'"), and no health details leave the device. The crew confirms every
// suggestion; this never decides on its own. Hindi and Kannada words need review by native speakers.

export type ConditionKey = 'cardiac' | 'stroke' | 'trauma' | 'burns' | 'maternity' | 'child'
export type Detected = { key: ConditionKey; label: string; needs: string[]; evidence: string }

export const CONDITIONS: Record<ConditionKey, { label: string; needs: string[]; words: string[] }> = {
  cardiac: {
    label: 'Heart attack / chest pain', needs: ['cardiac'],
    words: ['chest pain', 'pain in the chest', 'pain in chest', 'chest tightness', 'heart attack', 'cardiac arrest', 'no pulse',
      'सीने में दर्द', 'छाती में दर्द', 'दिल का दौरा', 'हार्ट अटैक', 'ಎದೆ ನೋವು', 'ಹೃದಯಾಘಾತ', 'ಹಾರ್ಟ್ ಅಟ್ಯಾಕ್'],
  },
  stroke: {
    label: 'Stroke', needs: ['stroke'],
    words: ['stroke', 'face drooping', 'facial droop', 'slurred speech', 'cannot speak', "can't speak", 'paralysis', 'paralysed',
      'paralyzed', 'one side weak', 'weakness on one side', 'लकवा', 'ಪಾರ್ಶ್ವವಾಯು', 'ಲಕ್ವ'],
  },
  trauma: {
    label: 'Injury / accident', needs: ['trauma'],
    words: ['accident', 'crash', 'collision', 'hit by', 'fell from', 'fall from', 'fallen from', 'fracture', 'broken bone',
      'head injury', 'heavy bleeding', 'bleeding heavily', 'stab', 'stabbed', 'stabbing', 'gunshot', 'run over', 'दुर्घटना', 'एक्सीडेंट', 'ಅಪಘಾತ', 'ಆಕ್ಸಿಡೆಂಟ್'],
  },
  burns: {
    label: 'Burns', needs: ['burns'],
    words: ['burn', 'burns', 'burnt', 'burned', 'scald', 'electrocut', 'acid attack', 'जल गया', 'जल गई', 'झुलस', 'ಸುಟ್ಟ'],
  },
  maternity: {
    label: 'Pregnancy / labour', needs: ['maternity'],
    words: ['pregnant', 'pregnancy', 'childbirth', 'labour', 'labor pain', 'contractions', 'water broke', 'waters broke', 'delivery',
      'गर्भवती', 'प्रसव', 'डिलीवरी', 'ಗರ್ಭಿಣಿ', 'ಹೆರಿಗೆ'],
  },
  child: {
    label: 'Child', needs: ['paediatric'],
    words: ['child', 'baby', 'infant', 'toddler', 'newborn', 'बच्चा', 'बच्ची', 'शिशु', 'ಮಗು'],
  },
}

// English words match from a word start ("heartburn" is not a burn); these only as whole words ("stable", "childbirth")
const WHOLE = new Set(['stab', 'burn', 'child', 'crash', 'stroke'])
const esc = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
const pattern = (w: string) => /^[ -~]+$/.test(w) // printable ASCII: an English word
  ? new RegExp(`(?<![a-z])${esc(w)}${WHOLE.has(w) ? '(?![a-z])' : ''}`, 'g')
  : new RegExp(esc(w), 'g') // Devanagari / Kannada: plain substring

const NEGATION_BEFORE = /\b(no|not|denies|without|never)\s+(\w+\s+)?$/ // "no chest pain", "not having chest pain"
const NEGATION_AFTER = /^\s*(नहीं|ಇಲ್ಲ)/ // Hindi and Kannada negate after the noun: "सीने में दर्द नहीं"
const AGE = /(\d{1,3})\s*(?:-|\s)?(?:years?|yrs?)(?:\s*|-)old/g
const ADULT_AGE = 14

/** Conditions mentioned (and not negated) in the crew's description, each with the words that matched. */
export function detect(text: string): Detected[] {
  const t = text.toLowerCase()
  const out = new Map<ConditionKey, Detected>()
  for (const [key, c] of Object.entries(CONDITIONS) as [ConditionKey, (typeof CONDITIONS)[ConditionKey]][]) {
    for (const w of c.words) {
      for (const m of t.matchAll(pattern(w))) {
        const before = t.slice(Math.max(0, m.index - 20), m.index)
        const after = t.slice(m.index + w.length, m.index + w.length + 10)
        if (!NEGATION_BEFORE.test(before) && !NEGATION_AFTER.test(after)) {
          if (!out.has(key)) out.set(key, { key, label: c.label, needs: c.needs, evidence: w })
          break
        }
      }
    }
  }
  for (const m of t.matchAll(AGE)) { // "a 6 year old": a child even without the word
    if (Number(m[1]) < ADULT_AGE && !out.has('child')) out.set('child', { key: 'child', label: CONDITIONS.child.label, needs: CONDITIONS.child.needs, evidence: m[0] })
  }
  return [...out.values()]
}
