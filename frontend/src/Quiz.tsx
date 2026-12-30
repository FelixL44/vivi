import { useEffect, useRef, useState, useSyncExternalStore } from 'react'
import { send, track, type CardSource, type Grade, type QuizQuestion } from './api'
import { CardEditor } from './Cards'
import { button } from './Files'
import { Rich } from './Markdown'
import { play } from './reward'

type Props = { name: string; moduleId: number | null; choice: boolean; setChoice: (on: boolean) => void; openSource: (s: CardSource) => void }
type Result = Grade | 'unknown' // unknown = „Weiß ich nicht“

const VERDICT = {
  richtig: { text: 'Richtig', style: 'border-green-200 bg-green-50 text-green-800' },
  teilweise: { text: 'Teilweise richtig', style: 'border-amber-300 bg-amber-50 text-amber-900' },
  falsch: { text: 'Leider nicht richtig', style: 'border-red-200 bg-red-50 text-red-800' },
}
const MODES: [boolean, string][] = [
  [true, 'Multiple Choice'],
  [false, 'Freie Antwort'],
]
// Antwortkarten bei Multiple Choice: vor der Wahl, die richtige, die falsch gewählte, die übrigen
const OPTION = {
  open: 'border-gray-200 bg-white hover:border-blue-400 hover:bg-blue-50',
  right: 'border-green-600 bg-green-50 text-green-800',
  wrong: 'border-red-300 bg-red-50 text-red-800',
  other: 'border-gray-200 bg-white text-gray-500',
}

type Round = {
  question: QuizQuestion | null
  answer: string
  picked: number | null // gewählte Antwort bei Multiple Choice
  result: Result | null
  grading: boolean
  error: string | null
  waited: number // Sekunden, die sie auf die Frage gewartet hat (Nutzungsdaten)
  // Die nächste Frage entsteht schon, während sie antwortet; auf älteren Laptops dauert eine Frage bis zu einer Minute
  next: Promise<QuizQuestion> | null
  stats: { richtig: number; teilweise: number; falsch: number; unknown: number }
}
const FRESH: Round = {
  question: null, answer: '', picked: null, result: null, grading: false, error: null, waited: 0, next: null,
  stats: { richtig: 0, teilweise: 0, falsch: 0, unknown: 0 },
}
// Je Modul und Art eine Runde, außerhalb von React: Ein Blick ins Glossar kostet sonst Frage und Zählung
const rounds = new Map<string, Round>()
const listeners = new Set<() => void>()
const subscribe = (f: () => void) => {
  listeners.add(f)
  return () => listeners.delete(f)
}

export function Quiz({ name, moduleId, choice, setChoice, openSource }: Props) {
  const id = `${moduleId ?? 'alle'}-${choice}`
  const { question, answer, picked, result, grading, error, waited, stats } = useSyncExternalStore(subscribe, () => rounds.get(id) ?? FRESH)
  const options = question?.options
  const [saveCard, setSaveCard] = useState(false)
  const heading = useRef<HTMLHeadingElement>(null)

  function change(patch: Partial<Round>) {
    rounds.set(id, { ...(rounds.get(id) ?? FRESH), ...patch })
    listeners.forEach((f) => f())
  }

  const fetchQuestion = () => send<QuizQuestion>('POST', '/quiz/question', { folder_id: moduleId, choice })

  async function showNext() {
    const pending = rounds.get(id)?.next ?? fetchQuestion()
    change({ question: null, answer: '', picked: null, result: null, error: null, next: null })
    const asked = Date.now()
    try {
      const question = await pending
      const next = fetchQuestion()
      next.catch(() => {}) // Fehler zeigt erst showNext, falls sie die Frage wirklich braucht
      change({ question, waited: (Date.now() - asked) / 1000, next })
    } catch (e) {
      change({ error: (e as Error).message })
    }
  }

  useEffect(() => {
    if (!rounds.has(id)) showNext()
  }, []) // Wechsel von Modul oder Art baut die Komponente neu (key)
  useEffect(() => {
    if (options && !result) heading.current?.focus() // erst die Frage lesen, dann A–D
  }, [question])

  const count = (verdict: keyof Round['stats']) => ({ stats: { ...stats, [verdict]: stats[verdict] + 1 } })

  // Multiple Choice: sofort bewertet, ohne das Modell noch einmal zu fragen
  function pick(i: number) {
    const verdict = i === question?.correct ? 'richtig' : 'falsch'
    change({ picked: i, result: { verdict, feedback: '' }, ...count(verdict) })
    track('quiz_answered', { art: 'mc', ergebnis: verdict, wartezeit_s: waited })
    if (verdict === 'richtig') play('right')
  }

  // Multiple Choice per Tastatur: A–D oder 1–4
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!options || result || e.repeat || e.metaKey || e.ctrlKey || e.altKey) return
      if ((e.target as HTMLElement).closest('input, textarea, select, dialog')) return
      const key = e.key.toLowerCase()
      const i = Math.max('abcd'.indexOf(key), '1234'.indexOf(key))
      if (key.length === 1 && i >= 0 && i < options.length) pick(i)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  })

  async function grade() {
    if (!question || !answer.trim()) return
    change({ grading: true, error: null })
    const asked = Date.now()
    try {
      const graded = await send<Grade>('POST', '/quiz/grade', { question: question.question, expected: question.expected, answer })
      track('quiz_answered', { art: 'frei', ergebnis: graded.verdict, wartezeit_s: waited, bewertung_s: (Date.now() - asked) / 1000 })
      change({ result: graded, ...count(graded.verdict) })
      if (graded.verdict === 'richtig') play('right')
    } catch (e) {
      change({ error: (e as Error).message })
    }
    change({ grading: false })
  }

  function dontKnow() {
    change({ result: 'unknown', ...count('unknown') })
    track('quiz_answered', { art: question?.options ? 'mc' : 'frei', ergebnis: 'weiss_nicht', wartezeit_s: waited })
  }

  const answered = stats.richtig + stats.teilweise + stats.falsch + stats.unknown

  return (
    <div className="mx-auto max-w-3xl">
      <header className="mb-6 flex flex-wrap items-baseline gap-2">
        <h1 className="mr-auto text-3xl font-light tracking-[-0.04em]">Frag mich ab</h1>
        {answered > 0 && (
          <p className="text-sm text-gray-600">
            {stats.richtig} richtig{stats.teilweise ? ` · ${stats.teilweise} teilweise` : ''} · {stats.falsch} falsch{stats.unknown ? ` · ${stats.unknown} nicht gewusst` : ''}
          </p>
        )}
      </header>
      <div className="mb-6 flex flex-wrap items-center gap-x-4 gap-y-3">
        <p className="mr-auto text-gray-600">
          Vivi stellt dir Fragen zu zufälligen Stellen aus {moduleId === null ? 'allen Modulen' : 'diesem Modul'} und sagt dir, ob deine
          Antwort stimmt.
        </p>
        <div role="group" aria-label="Art der Fragen" className="flex gap-0.5">
          {MODES.map(([on, label]) => (
            <button
              key={label}
              onClick={() => setChoice(on)}
              aria-pressed={on === choice}
              className={`smallcaps rounded-sm px-3 py-1.5 ${on === choice ? 'bg-gray-900 text-white' : 'bg-gray-900/5 hover:bg-mint hover:text-ink'}`}
            >
              {label}
            </button>
          ))}
        </div>
      </div>

      {error && (
        <div role="alert" className="mb-4 rounded-md border border-red-200 bg-red-50 px-4 py-3 text-red-800">
          <p>{error}</p>
          <button className={`${button} mt-3`} onClick={showNext}>
            Noch einmal versuchen
          </button>
        </div>
      )}

      {!question && !error && (
        <p role="status" className="rounded-lg border border-gray-200 bg-white p-8 text-gray-600">
          Vivi denkt sich eine Frage aus … Auf älteren Laptops kann das bis zu einer Minute dauern.
        </p>
      )}

      {question && (
        <div className="rounded-xl border border-gray-200 bg-white p-8 shadow-sm">
          <h2 ref={heading} id="quiz-frage" tabIndex={-1} className="text-xl font-medium whitespace-pre-wrap outline-none"><Rich text={question.question} /></h2>
          {options && (
            <ul className="mt-6 space-y-2">
              {options.map((option, i) => {
                const state = !result ? 'open' : i === question.correct ? 'right' : i === picked ? 'wrong' : 'other'
                return (
                  <li key={i}>
                    <button
                      disabled={!!result}
                      onClick={() => pick(i)}
                      className={`flex w-full items-start gap-3 rounded-lg border px-4 py-3 text-left transition-colors focus:outline-2 focus:outline-blue-500 ${OPTION[state]}`}
                    >
                      <span aria-hidden className="flex size-6 shrink-0 items-center justify-center rounded-sm border border-current font-mono text-xs">
                        {state === 'right' ? '✓' : state === 'wrong' ? '✕' : 'ABCD'[i]}
                      </span>
                      <span><Rich text={option} /></span>
                    </button>
                  </li>
                )
              })}
            </ul>
          )}
          {!result && options ? (
            <div className="mt-4 flex justify-end">
              <button type="button" className={button} onClick={dontKnow}>
                Weiß ich nicht
              </button>
            </div>
          ) : !result ? (
            <form
              className="mt-6 space-y-3"
              onSubmit={(e) => {
                e.preventDefault()
                grade()
              }}
            >
              <label className="block">
                <span className="sr-only">Deine Antwort</span>
                <textarea
                  autoFocus
                  aria-describedby="quiz-frage"
                  rows={4}
                  value={answer}
                  disabled={grading}
                  onChange={(e) => change({ answer: e.target.value })}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) grade()
                  }}
                  placeholder="Deine Antwort, in eigenen Worten"
                  className="w-full rounded-md border border-gray-300 px-3 py-2 focus:outline-2 focus:outline-blue-500"
                />
              </label>
              <div className="flex flex-wrap items-center justify-end gap-2">
                {grading && (
                  <span role="status" className="mr-auto text-gray-600">
                    Vivi prüft deine Antwort …
                  </span>
                )}
                <button type="button" className={button} disabled={grading} onClick={dontKnow}>
                  Weiß ich nicht
                </button>
                <button
                  type="submit"
                  disabled={grading || !answer.trim()}
                  className="rounded-full bg-blue-600 px-4 py-2 font-medium text-white hover:bg-blue-700 disabled:opacity-50"
                >
                  Antwort prüfen
                </button>
              </div>
            </form>
          ) : (
            <div className="mt-6 space-y-4">
              {result !== 'unknown' && (
                <div role="status" className={`rounded-md border px-4 py-3 ${VERDICT[result.verdict].style}`}>
                  <p className="font-semibold">
                    {VERDICT[result.verdict].text}
                    {result.verdict === 'richtig' && name ? `, ${name}!` : ''}
                  </p>
                  {result.feedback && <p className="mt-1"><Rich text={result.feedback} /></p>}
                </div>
              )}
              {answer.trim() && (
                <div>
                  <p className="text-sm font-medium text-gray-500">Deine Antwort</p>
                  <p className="whitespace-pre-wrap">{answer}</p>
                </div>
              )}
              <div>
                <p className="text-sm font-medium text-gray-500">Laut deinen Unterlagen</p>
                {/* Multiple Choice: die richtige Antwort ist schon markiert, hier steht die Kernaussage dazu */}
                <p className="text-lg whitespace-pre-wrap"><Rich text={(options && question.explanation) || question.expected} /></p>
                <button className="py-1 mt-2 text-sm text-blue-700 hover:underline" onClick={() => openSource(question.source)}>
                  Quelle: {question.source.label}
                </button>
              </div>
              <div className="flex flex-wrap justify-end gap-2 border-t border-gray-200 pt-4">
                <button className={button} onClick={() => setSaveCard(true)}>
                  Als Karteikarte speichern
                </button>
                <button autoFocus className="rounded-full bg-blue-600 px-4 py-2 font-medium text-white hover:bg-blue-700" onClick={showNext}>
                  Nächste Frage
                </button>
              </div>
            </div>
          )}
        </div>
      )}

      {saveCard && question && (
        <CardEditor
          title="Als Karteikarte speichern"
          initial={{ front: question.question, back: [question.expected, question.explanation].filter(Boolean).join('\n\n') }}
          onClose={() => setSaveCard(false)}
          onSave={(c) => send('POST', '/cards', { ...c, file_id: question.source.file_id, page: question.source.page }).then(() => {})}
        />
      )}
    </div>
  )
}
