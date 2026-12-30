import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { fileText, send, track, type FileItem } from './api'
import { Modal } from './Dialog'
import { Markdown } from './Markdown'
import { FileView } from './Viewer'
import { button, field, primary } from './ui'

type Props = { file: { id: number; name: string }; slides: FileItem | null; slideFiles: FileItem[]; onClose: () => void }

const SLIDES_LINE = /^Folien: (.+)$/m

/** Die Mitschrift merkt sich ihre Folien selbst (Zeile „Folien: …“ unter dem Titel), damit „Bearbeiten“ sie wieder daneben zeigt. */
function withSlides(text: string, name: string | null) {
  if (SLIDES_LINE.test(text)) return name ? text.replace(SLIDES_LINE, () => `Folien: ${name}`) : text.replace(/^Folien: .+\n*/m, '')
  if (!name) return text
  const at = text.match(/^# .*\n+/)?.[0].length ?? 0 // unter den Titel, sonst ganz oben
  return `${text.slice(0, at)}Folien: ${name}\n\n${text.slice(at)}`
}

/** Knopf der Leiste; nimmt dem Textfeld den Fokus nicht weg, sonst wäre die markierte Stelle weg. */
const Tool = ({ title, onClick, children }: { title?: string; onClick: () => void; children: React.ReactNode }) => (
  <button type="button" title={title} onMouseDown={(e) => e.preventDefault()} onClick={onClick} className="rounded px-2.5 py-1 text-sm hover:bg-gray-200">
    {children}
  </button>
)

/** Mitschreiben: links optional die Folien, rechts die Mitschrift als Markdown-Datei. Beim Schreiben sieht sie die Zeichen
 *  (**fett**, ## Überschrift, - Punkt); klickt sie hinaus, wird alles so dargestellt wie im Chat. */
export function Notes({ file, slides: firstSlides, slideFiles, onClose }: Props) {
  const area = useRef<HTMLTextAreaElement>(null)
  const pane = useRef<HTMLDivElement>(null)
  const stored = useRef('') // zuletzt gespeicherter Text
  const [text, setText] = useState<string | null>(null) // null = nicht geladen, dann speichert „Fertig“ auch nichts
  const [failed, setFailed] = useState<string | null>(null)
  const [tries, setTries] = useState(0)
  const [slides, setSlides] = useState(firstSlides)
  const [slidePage, setSlidePage] = useState<number | null>(null) // angesprungene Folie, wird eingerahmt
  const [editing, setEditing] = useState(true)
  const [saved, setSaved] = useState<'saved' | 'saving' | 'error'>('saved')
  const t = text ?? ''

  useEffect(() => {
    track('view_opened', { bereich: 'mitschreiben' })
  }, [])
  useEffect(() => {
    fileText(file.id)
      .then((loaded) => {
        stored.current = loaded
        const named = loaded.match(SLIDES_LINE)?.[1].trim()
        if (!firstSlides && named) setSlides(slideFiles.find((f) => f.name === named) ?? null)
        setText(firstSlides ? withSlides(loaded, firstSlides.name) : loaded)
      })
      .catch((e) => setFailed(e.message))
  }, [file.id, firstSlides, slideFiles, tries])
  // Automatisch speichern, 1,5 s nach dem letzten Tastendruck; eingelesen wird erst bei „Fertig“
  useEffect(() => {
    if (text === null || text === stored.current) return
    const timer = setTimeout(() => {
      send('PUT', `/files/${file.id}/text`, { text }).then(
        () => {
          stored.current = text
          setSaved('saved')
        },
        () => setSaved('error'),
      )
    }, 1500)
    return () => clearTimeout(timer)
  }, [text, file.id])
  // Zurück ins Schreiben: am Ende weiter, dort schreibt sie in der Vorlesung meist weiter
  const loaded = text !== null
  useEffect(() => {
    const el = area.current
    if (!editing || !el) return
    el.focus()
    el.setSelectionRange(el.value.length, el.value.length)
  }, [editing, loaded])

  // Schreibmarke nach einer Änderung per Knopf oder Taste: gleich nach dem Neuzeichnen setzen, vor dem nächsten Tastendruck
  // (mit requestAnimationFrame landete schnell Getipptes hinter den Sternchen statt dazwischen)
  const caret = useRef<[number, number] | null>(null)
  useLayoutEffect(() => {
    if (caret.current) area.current?.setSelectionRange(...caret.current)
    caret.current = null
  }, [text])

  function change(next: string, from: number, to = from) {
    caret.current = [from, to]
    setText(next)
    setSaved('saving')
  }

  function wrap(mark: string) {
    const { selectionStart: a, selectionEnd: b } = area.current!
    change(t.slice(0, a) + mark + t.slice(a, b) + mark + t.slice(b), a + mark.length, b + mark.length)
  }

  /** „## “ oder „- “ am Anfang der Zeile an- oder ausschalten. */
  function toggleLine(mark: string) {
    const a = area.current!.selectionStart
    const start = t.lastIndexOf('\n', a - 1) + 1
    if (t.startsWith(mark, start)) change(t.slice(0, start) + t.slice(start + mark.length), Math.max(start, a - mark.length))
    else change(t.slice(0, start) + mark + t.slice(start), a + mark.length)
  }

  function insert(s: string) {
    const { selectionStart: a, selectionEnd: b } = area.current!
    change(t.slice(0, a) + s + t.slice(b), a + s.length)
  }

  /** Gerade sichtbare Folie: bei PDFs fragt Vivi pdf.js, bei PowerPoint die oberste sichtbare Folie in der Ansicht. */
  function pdf() {
    const frame = pane.current?.querySelector('iframe')?.contentWindow as (Window & { PDFViewerApplication?: { page: number } }) | null | undefined
    return frame?.PDFViewerApplication
  }

  function showSlide(n: number) {
    const viewer = pdf()
    if (viewer) viewer.page = n
    else {
      pane.current?.querySelector(`#seite-${n}`)?.scrollIntoView({ block: 'start' })
      setSlidePage(n)
    }
  }

  function currentSlide() {
    const viewer = pdf()
    if (viewer) return viewer.page
    const top = (pane.current?.getBoundingClientRect().top ?? 0) + 80
    const passed = [...(pane.current?.querySelectorAll('section[id^="seite-"]') ?? [])].filter((s) => s.getBoundingClientRect().top <= top)
    return Number(passed.at(-1)?.id.slice(6)) || 1
  }

  function onKey(e: React.KeyboardEvent<HTMLTextAreaElement>) {
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'b') {
      e.preventDefault()
      wrap('**')
    } else if (e.key === 'Enter' && !e.shiftKey && !e.metaKey && !e.ctrlKey) {
      // Aufzählung fortsetzen; Enter auf einem leeren Punkt beendet sie
      const { selectionStart: a, selectionEnd: b } = e.currentTarget
      const start = t.lastIndexOf('\n', a - 1) + 1
      const item = t.slice(start, a).match(/^(\s*)(-|\d+\.)\s(.*)$/)
      if (!item || a !== b) return
      e.preventDefault()
      if (!item[3].trim()) return change(t.slice(0, start) + t.slice(a), start)
      const next = `\n${item[1]}${item[2] === '-' ? '-' : `${Number.parseInt(item[2]) + 1}.`} `
      change(t.slice(0, a) + next + t.slice(a), a + next.length)
    }
  }

  async function finish() {
    if (text === null) return onClose()
    setSaved('saving')
    try {
      await send('PUT', `/files/${file.id}/text`, { text, done: true }) // jetzt einlesen
      onClose()
    } catch {
      setSaved('error')
    }
  }

  // Im Lesemodus geht ein Knopf erst ins Schreiben
  function act(action: () => void) {
    if (editing) action()
    else setEditing(true)
  }

  return (
    // Esc: erst speichern, dann schließen
    <Modal label={`Mitschrift ${file.name}`} onClose={finish} className="h-[96vh] w-[96vw] max-w-none overflow-hidden rounded-xl border border-gray-300 bg-white shadow-2xl">
      <div className="flex h-full flex-col">
        <header className="flex flex-wrap items-center gap-3 border-b border-gray-200 px-4 py-2">
          <h2 className="mr-auto truncate font-medium">{file.name.replace(/\.(md|markdown|txt)$/i, '')}</h2>
          {slideFiles.length > 0 && (
            <label className="flex items-center gap-2 text-sm text-gray-600">
              Folien
              <select
                value={slides?.id ?? ''}
                onChange={(e) => {
                  const next = slideFiles.find((f) => String(f.id) === e.target.value) ?? null
                  setSlides(next)
                  setText((old) => (old === null ? old : withSlides(old, next?.name ?? null)))
                  setSaved('saving')
                }}
                className={`${field} max-w-56`}
              >
                <option value="">keine</option>
                {slideFiles.map((f) => (
                  <option key={f.id} value={f.id}>
                    {f.name}
                  </option>
                ))}
              </select>
            </label>
          )}
          <span role="status" className={`text-sm ${saved === 'error' ? 'text-red-700' : 'text-gray-500'}`}>
            {saved === 'saved' ? 'Gespeichert' : saved === 'saving' ? 'Speichert …' : 'Nicht gespeichert. Läuft Vivi noch?'}
          </span>
          <button onClick={finish} className={primary}>
            Fertig
          </button>
        </header>
        <div className="flex min-h-0 flex-1">
          {slides && (
            <div ref={pane} className="flex min-h-0 w-1/2 border-r border-gray-200">
              {/* PDF blättert über pdf.js selbst (showSlide); ein neues #page lüde den PDF-Viewer neu */}
              <FileView key={slides.id} file={slides} page={slides.name.toLowerCase().endsWith('.pdf') ? null : slidePage} onEscape={finish} />
            </div>
          )}
          <div className="flex min-h-0 flex-1 flex-col">
            <div role="toolbar" aria-label="Formatieren" className="flex flex-wrap items-center gap-1 border-b border-gray-200 px-3 py-1.5 text-gray-700">
              <Tool title="Fett (⌘B)" onClick={() => act(() => wrap('**'))}>
                <strong>B</strong>
              </Tool>
              <Tool onClick={() => act(() => toggleLine('## '))}>Überschrift</Tool>
              <Tool onClick={() => act(() => toggleLine('- '))}>• Punkt</Tool>
              {slides && (
                <Tool title="Verweis auf die gerade sichtbare Folie" onClick={() => act(() => insert(`(Folie ${currentSlide()}) `))}>
                  Folie
                </Tool>
              )}
              <span className="ml-auto text-xs text-gray-500">⌘B fett · Enter setzt die Aufzählung fort</span>
            </div>
            {text === null ? (
              failed ? (
                <div role="alert" className="space-y-3 p-6">
                  <p>Die Mitschrift lässt sich gerade nicht öffnen. {failed}</p>
                  <button className={button} onClick={() => { setFailed(null); setTries(tries + 1) }}>Noch einmal versuchen</button>
                </div>
              ) : <p className="p-6 text-gray-600">Lädt …</p>
            ) : editing ? (
              <textarea
                ref={area}
                value={text}
                onChange={(e) => {
                  setText(e.target.value)
                  setSaved('saving')
                }}
                onKeyDown={onKey}
                onBlur={() => setEditing(false)}
                aria-label="Mitschrift"
                className="min-h-0 flex-1 resize-none bg-white p-6 leading-relaxed outline-none"
              />
            ) : (
              <div onClick={() => setEditing(true)} className="min-h-0 flex-1 cursor-text overflow-auto bg-white p-6 leading-relaxed" title="Klicken zum Schreiben">
                <Markdown
                  text={text}
                  slide={
                    slides
                      ? (n, key) => (
                          <button
                            key={key}
                            type="button"
                            title="Folie daneben zeigen"
                            onClick={(e) => {
                              e.stopPropagation() // nicht gleich ins Schreiben wechseln
                              showSlide(n)
                            }}
                            className="rounded bg-blue-50 px-1.5 text-sm font-medium text-blue-700 hover:underline"
                          >
                            Folie {n}
                          </button>
                        )
                      : undefined
                  }
                />
              </div>
            )}
          </div>
        </div>
      </div>
    </Modal>
  )
}
