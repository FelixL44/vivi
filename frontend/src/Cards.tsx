import { useCallback, useEffect, useRef, useState } from 'react'
import { api, folderPaths, send, track, type Card, type CardSource, type Tree } from './api'
import { useDialog } from './Dialog'
import { useUndo } from './Undo'
import { button } from './Files'
import { Rich } from './Markdown'
import { Vivi } from './Onboarding'
import { CancelJob, JobFailures, useJobs } from './Jobs'
import { confetti, play } from './reward'

type Props = { tree: Tree; name: string; moduleId: number | null; openSource: (s: CardSource) => void; onRoundDone: () => void }
type Mode = 'learn' | 'all' | 'drafts'

export function Cards({ tree, name, moduleId, openSource, onRoundDone }: Props) {
  const [mode, setMode] = useState<Mode>('learn')
  const [cards, setCards] = useState<Card[]>([])
  const [drafts, setDrafts] = useState<Card[]>([])
  const [editing, setEditing] = useState<Card | 'new' | null>(null)
  const [error, setError] = useState<string | null>(null)
  const { ask, dialog } = useDialog()
  const { remove, bar } = useUndo()

  const params = moduleId === null ? '' : `module_id=${moduleId}&`
  const load = useCallback(async () => {
    setCards(await api<Card[]>(`/cards?${params}status=active`))
    setDrafts(await api<Card[]>(`/cards?${params}status=draft`))
  }, [params])
  useEffect(() => {
    load().catch((e) => setError(e.message))
  }, [load])

  const { jobs, error: jobError } = useJobs('cards', moduleId, load)
  const moduleName = tree.folders.find((f) => f.id === moduleId)?.name

  async function generate() {
    const options = fileOptions(tree, moduleId)
    if (!options.length) return setError('Hier gibt es noch keine eingelesenen Dateien.')
    const file = await ask({
      title: 'Karteikarten aus einer Datei erstellen',
      message: 'Vivi schlägt Karten vor, du prüfst sie danach unter „Vorschläge“. Das läuft im Hintergrund und kann auf älteren Laptops einige Minuten dauern.',
      options,
      confirm: 'Weiter',
    })
    if (!file) return
    const count = await ask({
      title: 'Wie viele Karten?',
      options: ['5', '10', '20'].map((n) => ({ value: n, label: `${n} Karten` })),
      confirm: 'Erstellen',
    })
    if (!count) return
    try {
      await send('POST', '/cards/generate', { file_id: Number(file), count: Number(count) })
      setMode('drafts')
    } catch (e) {
      setError((e as Error).message)
    }
  }

  async function act(action: () => Promise<unknown>) {
    setError(null)
    try {
      await action()
    } catch (e) {
      setError((e as Error).message)
    }
    await load()
  }

  const tabs: [Mode, string][] = [
    ['learn', 'Lernen'],
    ['all', `Alle Karten (${cards.length})`],
    ['drafts', `Vorschläge (${drafts.length})`],
  ]
  const running = jobs.filter((j) => j.status === 'waiting' || j.status === 'running')
  // Weniger als gewünscht: sagen, warum, statt sie suchen zu lassen (Pilot: „5 bestellt, nur eine kam“)
  const short = jobs.find((j) => j.status === 'done' && j.created < j.count)

  return (
    <div className="mx-auto max-w-3xl">
      <header className="mb-6 flex flex-wrap items-center gap-2">
        <h2 className="mr-auto text-3xl font-light tracking-[-0.04em]">Karteikarten{moduleName ? ` – ${moduleName}` : ''}</h2>
        <button className={button} disabled={moduleId === null} title={moduleId === null ? 'Erst links ein Modul wählen' : undefined} onClick={() => setEditing('new')}>
          Neue Karte
        </button>
        <button className={button} onClick={generate}>
          Aus Datei erstellen
        </button>
      </header>
      {moduleId === null && <p className="mb-4 text-sm text-gray-600">Für eine neue Karte links ein Modul wählen. Lernen und „Aus Datei erstellen“ gehen auch über alle Module.</p>}

      <nav aria-label="Karteikarten" className="mb-6 flex gap-1 border-b border-gray-200">
        {tabs.map(([m, label]) => (
          <button
            key={m}
            onClick={() => setMode(m)}
            aria-current={m === mode}
            className={`-mb-px border-b-2 px-4 py-2 ${m === mode ? 'border-blue-600 font-medium text-blue-800' : 'border-transparent text-gray-600 hover:text-gray-900'}`}
          >
            {label}
          </button>
        ))}
      </nav>

      {running.map((j) => (
        <p key={j.id} role="status" className="mb-3 rounded-md bg-blue-50 px-4 py-2 text-blue-800">
          Vivi erstellt Karten aus „{j.file}“ … {j.status === 'waiting' ? '(wartet auf die vorige Datei)' : ''}
          <CancelJob job={j} />
        </p>
      ))}
      {short && (
        <p role="status" className="mb-3 rounded-md bg-blue-50 px-4 py-2 text-blue-800">
          Aus „{short.file}“ sind {short.created} von {short.count} Karten übrig geblieben. Doppelte oder unbrauchbare Vorschläge und
          Fragen, die es aus dieser Datei schon gibt, hat Vivi aussortiert; du findest die Karten unter „Vorschläge“.
        </p>
      )}
      <JobFailures jobs={jobs} error={jobError} />
      {error && (
        <p role="alert" className="mb-3 rounded-md border border-red-200 bg-red-50 px-4 py-2 text-red-800">
          {error}
        </p>
      )}

      {mode === 'learn' && <Learn name={name} cards={cards} reload={load} fail={setError} remove={remove} openSource={openSource} onRoundDone={onRoundDone} />}

      {mode === 'all' &&
        (cards.length ? (
          <ul className="space-y-3">
            {cards.map((c) => (
              <CardRow key={c.id} card={c} openSource={openSource}>
                <button className="text-blue-700 hover:underline" onClick={() => setEditing(c)}>
                  Bearbeiten
                </button>
                <button className="text-red-700 hover:underline" onClick={() => act(() => remove(`/cards/${c.id}`, 'Karte gelöscht', load))}>
                  Löschen
                </button>
              </CardRow>
            ))}
          </ul>
        ) : (
          <Empty />
        ))}

      {mode === 'drafts' &&
        (drafts.length ? (
          <>
            <div className="mb-3 flex justify-end">
              <button
                className={button}
                onClick={() => act(() => Promise.all(drafts.map((d) => send('PATCH', `/cards/${d.id}`, { accept: true }))))}
              >
                Alle übernehmen
              </button>
            </div>
            <ul className="space-y-3">
              {drafts.map((c) => (
                <CardRow key={c.id} card={c} openSource={openSource}>
                  <button className="text-green-700 hover:underline" onClick={() => act(() => send('PATCH', `/cards/${c.id}`, { accept: true }))}>
                    Übernehmen
                  </button>
                  <button className="text-blue-700 hover:underline" onClick={() => setEditing(c)}>
                    Bearbeiten
                  </button>
                  <button className="text-red-700 hover:underline" onClick={() => act(() => remove(`/cards/${c.id}`, 'Vorschlag verworfen', load))}>
                    Verwerfen
                  </button>
                </CardRow>
              ))}
            </ul>
          </>
        ) : (
          <p className="text-gray-600">Keine Vorschläge offen. Mit „Aus Datei erstellen“ schlägt Vivi Karten aus deinen Unterlagen vor.</p>
        ))}

      {editing && (
        <CardEditor
          title={editing === 'new' ? 'Neue Karteikarte' : 'Karte bearbeiten'}
          initial={editing === 'new' ? { front: '', back: '' } : editing}
          onClose={() => setEditing(null)}
          onSave={async (c) => {
            if (editing === 'new') await send('POST', '/cards', { ...c, module_id: moduleId })
            else await send('PATCH', `/cards/${editing.id}`, c)
            await load()
          }}
        />
      )}
      {dialog}
      {bar}
    </div>
  )
}

/** Auswahl für „Aus Datei …“: eingelesene Dateien des Moduls samt Unterordnern, bei „Alle Module“ alle (Modul in Klammern). */
export function fileOptions(tree: Tree, moduleId: number | null) {
  const inModule = new Set<number>()
  const walk = (id: number) => {
    inModule.add(id)
    tree.folders.filter((f) => f.parent_id === id).forEach((f) => walk(f.id))
  }
  if (moduleId !== null) walk(moduleId)
  const paths = folderPaths(tree.folders)
  return tree.files
    .filter((f) => f.status === 'done' && f.folder_id !== tree.inbox && (moduleId === null || inModule.has(f.folder_id)))
    .map((f) => {
      const module = paths.get(f.folder_id)!.split(' / ')[0] // Namen enthalten kein „/“
      return { value: String(f.id), label: moduleId === null ? `${f.name} (${module})` : f.name, module }
    })
    .sort((a, b) => a.module.localeCompare(b.module, 'de') || a.label.localeCompare(b.label, 'de'))
}

function Learn({ name, cards, reload, fail, remove, openSource, onRoundDone }: { name: string; cards: Card[]; reload: () => Promise<void>; fail: (message: string | null) => void; remove: ReturnType<typeof useUndo>['remove']; openSource: (s: CardSource) => void; onRoundDone: () => void }) {
  // Eine Runde = Reihenfolge beim Start (weniger gut zuerst); Bewertungen gelten sofort, die Runde läuft weiter
  const [round, setRound] = useState<Card[] | null>(null)
  const [index, setIndex] = useState(0)
  const [shown, setShown] = useState(false)
  const [stats, setStats] = useState({ known: 0, weak: 0 })
  const queue = round ?? cards
  const card = queue[index]

  function start() {
    refocus.current = true
    setRound(null) // neue Runde mit der frisch geladenen Reihenfolge; eingefroren wird sie bei der ersten Bewertung
    setIndex(0)
    setShown(false)
    setStats({ known: 0, weak: 0 })
  }

  const at = useRef(0) // für „Rückgängig“: wo die Runde inzwischen steht
  useEffect(() => {
    at.current = index
  }, [index])
  const flip = useRef<HTMLButtonElement>(null)
  const refocus = useRef(false)
  useEffect(() => {
    if (refocus.current) flip.current?.focus() // nach dem Bewerten weiter bei der nächsten Karte, nicht auf dem alten Knopf
    refocus.current = false
  }, [card?.id])
  const rating = useRef(false) // schnelles Doppeldrücken bewertet sonst dieselbe Karte zweimal

  async function rate(result: 'known' | 'weak') {
    if (!card || rating.current) return
    rating.current = true
    try {
      await send('POST', `/cards/${card.id}/review`, { known: result === 'known' })
      fail(null)
    } catch (e) {
      return fail(`Nicht gespeichert: ${(e as Error).message}`) // die Karte bleibt liegen, gleich noch einmal versuchen
    } finally {
      rating.current = false
    }
    const last = index + 1 === queue.length
    if (last) finish()
    else if (result === 'known') play('right')
    track('card_reviewed', { bewertung: { known: 'gut', weak: 'weniger_gut' }[result], stufe: card.level, rundenende: last })
    refocus.current = true
    setStats((s) => ({ ...s, [result]: s[result] + 1 }))
    setRound(queue)
    setIndex((i) => i + 1)
    setShown(false)
  }

  function finish() {
    onRoundDone()
    play('done')
    confetti()
  }

  /** Löschen nimmt die Karte aus der Runde, „Rückgängig“ legt sie als nächste wieder hinein. */
  async function removeCard() {
    if (!card || rating.current) return
    rating.current = true
    try {
      await remove(`/cards/${card.id}`, 'Karte gelöscht', async (id) => {
        setShown(false)
        refocus.current = !id
        if (id) {
          setRound((r) => r!.toSpliced(at.current, 0, { ...card, id }))
        } else setRound(queue.filter((c) => c !== card))
        await reload() // Anzahl im Reiter; die laufende Runde ist eingefroren
      }, false)
      fail(null)
    } catch (e) {
      return fail(`Nicht gelöscht: ${(e as Error).message}`)
    } finally {
      rating.current = false
    }
    const last = index + 1 === queue.length
    track('card_reviewed', { bewertung: 'verworfen', stufe: card.level, rundenende: last })
    if (last && index > 0) finish()
  }

  // Per Tab oder per Mausklick auf dem Knopf? Beim Tastendruck selbst gilt :focus-visible in Chromium immer.
  const tabbed = useRef(false)
  useEffect(() => {
    const onFocus = () => {
      tabbed.current = !!document.activeElement?.matches('button:focus-visible, a:focus-visible, summary:focus-visible')
    }
    onFocus()
    window.addEventListener('focusin', onFocus)
    return () => window.removeEventListener('focusin', onFocus)
  }, [])

  // Leertaste dreht um, 1 = weniger gut, 2 = gut; „Karte löschen“ bewusst ohne Taste
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!card || e.repeat || e.metaKey || e.ctrlKey || e.altKey) return
      if ((e.target as HTMLElement).closest('input, textarea, select, [contenteditable], dialog')) return
      if (e.key === ' ') {
        // Steht sie per Tab auf einem anderen Knopf, drückt die Leertaste diesen
        if (tabbed.current && document.activeElement !== flip.current) return
        e.preventDefault() // sonst scrollt die Seite
        setShown((s) => !s)
      } else if (shown && e.key === '1') rate('weak')
      else if (shown && e.key === '2') rate('known')
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  })

  if (!queue.length) return <Empty />
  if (!card)
    return (
      <div className="rounded-lg border border-gray-200 bg-white p-8 text-center">
        <Vivi mood="happy" className="mx-auto mb-3 h-32" />
        <p className="mb-2 text-xl font-semibold">Runde geschafft{name ? `, ${name}` : ''}!</p>
        <p className="mb-6 text-gray-600">
          {stats.known} gut, {stats.weak} weniger gut. Beim nächsten Mal kommen die
          schwierigen Karten zuerst.
        </p>
        <button autoFocus className="rounded-full bg-blue-600 px-5 py-2 font-medium text-white hover:bg-blue-700" onClick={() => reload().then(start)}>
          Noch eine Runde
        </button>
      </div>
    )

  return (
    <div>
      <p className="smallcaps mb-2 flex items-center gap-3 text-gray-600">
        <span>Karte {index + 1} von {queue.length}{card.level === 0 ? ' · noch unsicher' : ''}</span>
        {/* Lernstufe 0–4 als Segmentbalken */}
        <span className="ml-auto flex items-center gap-1" title={`Stufe ${card.level} von 4`}>
          Stufe {card.level}/4
          {[1, 2, 3, 4].map((n) => <span key={n} aria-hidden className={`size-2 ${n <= card.level ? 'bg-blue-600' : 'bg-gray-900/15'}`} />)}
        </span>
      </p>
      {/* Umdrehen in 3D: Vorder- und Rückseite liegen in derselben Rasterzelle, die Karte ist so hoch wie die längere Seite.
          key: eine neue Karte beginnt vorne, ohne sichtbar zurückzudrehen (sonst blitzte ihre Antwort auf) */}
      <button key={card.id} ref={flip} onClick={() => setShown((s) => !s)} className="block w-full rounded-xl text-left perspective-distant focus-visible:outline-2 focus-visible:outline-blue-500">
        <span className={`grid transition-transform duration-500 transform-3d motion-reduce:transition-none ${shown ? 'rotate-y-180' : ''}`}>
          <span aria-hidden={shown} className={`${face} flex flex-col`}>
            <span className="text-xl font-medium whitespace-pre-wrap"><Rich text={card.front} /></span>
            <span className="mt-auto pt-8 text-sm text-gray-500">
              Klicken oder <Key>Leertaste</Key>: umdrehen
            </span>
          </span>
          <span aria-hidden={!shown} className={`${face} rotate-y-180`}>
            <span className="block text-sm whitespace-pre-wrap text-gray-500"><Rich text={card.front} /></span>
            <span className="mt-3 block text-lg whitespace-pre-wrap"><Rich text={card.back} /></span>
          </span>
        </span>
      </button>
      <p role="status" className="sr-only">{shown && <Rich text={card.back} />}</p>
      <div className={`mt-4 flex flex-wrap items-center justify-end gap-2 transition-opacity duration-300 ${shown ? '' : 'invisible opacity-0'}`}>
        {card.source && (
          <button className="mr-auto text-sm text-blue-700 hover:underline" onClick={() => openSource(card.source!)}>
            Quelle: {card.source.label}
          </button>
        )}
        <button className="rounded-md border border-red-300 px-4 py-2 text-red-700 hover:bg-red-50" onClick={removeCard}>
          Karte löschen
        </button>
        <button className="rounded-md bg-amber-400 px-4 py-2 font-medium text-ink hover:bg-amber-500" onClick={() => rate('weak')}>
          Kann ich weniger gut <Key>1</Key>
        </button>
        <button className="rounded-md bg-green-500 px-4 py-2 font-medium text-ink hover:bg-green-400" onClick={() => rate('known')}>
          Kann ich gut <Key>2</Key>
        </button>
      </div>
    </div>
  )
}

const face = 'col-start-1 row-start-1 min-h-56 rounded-xl border border-gray-200 bg-white p-8 shadow-sm backface-hidden'

/** Tastenkürzel neben einem Knopf oder Hinweis. */
const Key = ({ children }: { children: React.ReactNode }) => (
  <kbd className="ml-1 rounded-sm border border-dotted border-current px-1.5 py-px font-mono text-[11px] uppercase opacity-80">{children}</kbd>
)

function CardRow({ card, openSource, children }: { card: Card; openSource: (s: CardSource) => void; children: React.ReactNode }) {
  return (
    <li className="rounded-lg border border-gray-200 bg-white p-4">
      <p className="font-medium whitespace-pre-wrap"><Rich text={card.front} /></p>
      <p className="mt-1 whitespace-pre-wrap text-gray-700"><Rich text={card.back} /></p>
      <div className="mt-3 flex flex-wrap items-center gap-4 text-sm">
        {card.source && (
          <button className="mr-auto text-gray-500 hover:underline" onClick={() => openSource(card.source!)}>
            {card.source.label}
          </button>
        )}
        {children}
      </div>
    </li>
  )
}

const Empty = () => (
  <p className="text-gray-600">
    Noch keine Karten. Leg mit „Neue Karte“ eine an, lass Vivi mit „Aus Datei erstellen“ welche vorschlagen, oder speichere im Chat
    eine Antwort als Karte.
  </p>
)

/** Vorder- und Rückseite bearbeiten; auch Chat, Abfrage („Als Karteikarte speichern“) und Glossar benutzen ihn. */
export function CardEditor({
  title,
  initial,
  onSave,
  onClose,
  labels = ['Vorderseite (Frage)', 'Rückseite (Antwort)'],
}: {
  title: string
  initial: { front: string; back: string }
  labels?: [string, string]
  onSave: (c: { front: string; back: string }) => Promise<void>
  onClose: () => void
}) {
  const ref = useRef<HTMLDialogElement>(null)
  const [front, setFront] = useState(initial.front)
  const [back, setBack] = useState(initial.back)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    if (!ref.current?.open) ref.current?.showModal() // StrictMode ruft Effekte doppelt auf
  }, [])
  const field = 'w-full rounded-md border border-gray-300 px-3 py-2 focus:outline-2 focus:outline-blue-500'

  return (
    <dialog ref={ref} onCancel={onClose} className="m-auto rounded-xl p-0 shadow-xl backdrop:bg-black/30">
      <form
        className="w-[34rem] max-w-full space-y-4 p-6"
        onSubmit={async (e) => {
          e.preventDefault()
          try {
            await onSave({ front, back })
            onClose()
          } catch (err) {
            setError((err as Error).message)
          }
        }}
      >
        <h2 className="text-lg font-semibold">{title}</h2>
        <label className="block space-y-1">
          <span className="font-medium">{labels[0]}</span>
          <textarea autoFocus required rows={2} value={front} onChange={(e) => setFront(e.target.value)} className={field} />
        </label>
        <label className="block space-y-1">
          <span className="font-medium">{labels[1]}</span>
          <textarea required rows={5} value={back} onChange={(e) => setBack(e.target.value)} className={field} />
        </label>
        {error && <p className="text-red-700">{error}</p>}
        <div className="flex justify-end gap-2">
          <button type="button" onClick={onClose} className="rounded-md px-4 py-2 hover:bg-gray-100">
            Abbrechen
          </button>
          <button type="submit" className="rounded-full bg-blue-600 px-4 py-2 font-medium text-white hover:bg-blue-700">
            Speichern
          </button>
        </div>
      </form>
    </dialog>
  )
}
