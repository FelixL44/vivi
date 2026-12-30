import { useEffect, useRef, useState, type ReactNode } from 'react'
import { api, clock, fileText, isMedia, isVideo, rawUrl, unescape } from './api'
import { Modal } from './Dialog'
import { Markdown } from './Markdown'
import { quiet } from './ui'

const IMAGE = ['png', 'jpg', 'jpeg', 'gif', 'webp', 'svg']
const MARKDOWN = ['md', 'markdown']
const TEXT = ['txt', 'csv', 'json', ...MARKDOWN]
const OFFICE = ['docx', 'pptx', 'xlsx', 'doc', 'ppt', 'xls'] // Browser kann sie nicht anzeigen: gelesener Text je Seite

// Einstellungen für pdf.js, bevor es startet
if (typeof document !== 'undefined') {
  document.addEventListener('webviewerloaded', (e) => {
    const opts = (e as CustomEvent<{ source?: { PDFViewerApplicationOptions?: { set: (k: string, v: unknown) => void } } }>)
      .detail?.source?.PDFViewerApplicationOptions
    opts?.set('disablePreferences', true)
    // Links in PDFs öffnen im neuen Tab/Standardbrowser statt das App-Fenster ohne Adresszeile zu ersetzen
    opts?.set('externalLinkTarget', 2) // LinkTarget.BLANK
    // Markieren, Text und Zeichnen aus: Vivi speichert sie nicht, beim Schließen wären sie weg
    opts?.set('annotationEditorMode', -1) // AnnotationEditorType.DISABLE
  })
}

type Page = { page: number | null; text: string }

/** Hebt die Fundstelle ab ihrem Anfang bis zum Zeilenende hervor; der Viewer scrollt zum Element mit data-mark. */
function mark(text: string, quote?: string): ReactNode {
  const at = quote ? text.indexOf(quote) : -1
  if (!quote || at < 0) return text
  const end = text.includes('\n', at) ? text.indexOf('\n', at) : text.length
  return (
    <>
      {text.slice(0, at)}
      <mark data-mark className="rounded bg-amber-300/60 text-inherit">
        {text.slice(at, end)}
      </mark>
      {text.slice(end)}
    </>
  )
}

/** Docling liefert Markdown: Überschriften fett statt „# …“, Escapes entfernen, Fundstelle markieren. */
const readable = (text: string, quote?: string) =>
  text.split('\n').map((line, i) => {
    const clean = unescape(line)
    const heading = clean.match(/^#+\s+(.*)/)
    return (
      <span key={i}>
        {heading ? <strong>{mark(heading[1], quote)}</strong> : mark(clean, quote)}
        {'\n'}
      </span>
    )
  })

type Shown = { file: { id: number; name: string }; page?: number | null; quote?: string }

export function Viewer({ file, page, quote, onClose }: Shown & { onClose: () => void }) {
  return (
    <Modal label={file.name} onClose={onClose} className="h-[92vh] w-[92vw] max-w-none overflow-hidden rounded-xl border border-gray-300 bg-white shadow-2xl">
      <div className="flex h-full flex-col">
        <header className="flex items-center gap-3 border-b border-gray-200 px-4 py-2">
          <h2 className="flex-1 truncate font-medium">
            {file.name}
            {page ? (
              <span className="text-gray-500">
                {' '}
                · {isMedia(file.name) ? `ab ${clock((page - 1) * 60)}` : `${unitOf(file.name)} ${page}`}
              </span>
            ) : null}
          </h2>
          <a href={rawUrl(file.id, true)} className={quiet}>
            Herunterladen
          </a>
          <button data-autofocus onClick={onClose} className={quiet}>
            Schließen
          </button>
        </header>
        <FileView file={file} page={page} quote={quote} onEscape={onClose} />
      </div>
    </Modal>
  )
}

const extOf = (name: string) => name.split('.').pop()?.toLowerCase() ?? ''
const unitOf = (name: string) => (extOf(name).startsWith('ppt') ? 'Folie' : extOf(name).startsWith('xls') ? 'Blatt' : 'Seite')

/** Inhalt einer Datei (ohne Rahmen): im Viewer und neben der Mitschrift für die Folien. */
export function FileView({ file, page, quote, onEscape }: Shown & { onEscape: () => void }) {
  const ext = extOf(file.name)
  const unit = unitOf(file.name)
  const [text, setText] = useState<string | null>(null)
  const [pages, setPages] = useState<Page[] | string | null>(null) // string = Meldung, warum es keine Ansicht gibt
  const media = isMedia(file.name)
  const escape = useRef(onEscape)
  useEffect(() => {
    escape.current = onEscape
  })

  useEffect(() => {
    if (TEXT.includes(ext)) fileText(file.id).then(setText).catch((e) => setPages(e.message))
    // Aufnahmen: das Transkript ist der gelesene Text
    if (OFFICE.includes(ext) || media) api<Page[]>(`/files/${file.id}/pages`).then(setPages).catch((e) => setPages(e.message))
  }, [file.id, ext, media])
  // Zur markierten Fundstelle scrollen (zuerst auf der richtigen Seite), sonst an den Anfang der Seite
  useEffect(() => {
    const marked = document.querySelector(`#seite-${page} [data-mark]`) ?? document.querySelector('[data-mark]')
    if (marked) marked.scrollIntoView({ block: 'center' })
    else if (Array.isArray(pages) && page) document.getElementById(`seite-${page}`)?.scrollIntoView({ block: 'start' })
  }, [pages, text, page])

  const download = (
    <a href={rawUrl(file.id, true)} className="text-blue-700 underline">
      Datei herunterladen
    </a>
  )
  let body
  if (media) {
    const seek = (seconds: number) => {
      const player = document.querySelector<HTMLMediaElement>('[data-aufnahme]')
      if (!player) return
      player.currentTime = seconds
      player.play().catch(() => {}) // Browser kann Abspielen verweigern; die Position stimmt trotzdem
    }
    // #t= startet an der Fundstelle (Media Fragments, Safari und Chrome)
    const src = `${rawUrl(file.id)}${page ? `#t=${(page - 1) * 60}` : ''}`
    const Player = isVideo(file.name) ? 'video' : 'audio'
    body = (
      <div className="h-full w-full overflow-auto p-6">
        <Player data-aufnahme src={src} controls preload="metadata" className={Player === 'video' ? 'mb-4 max-h-[50vh] w-full bg-black' : 'mb-4 w-full'} />
        {typeof pages === 'string' || pages === null ? (
          <p className="text-gray-600">{pages ?? 'Lädt …'}</p>
        ) : (
          <>
            <p className="mb-4 text-sm text-gray-500">Automatisch abgeschrieben, Namen und Zahlen bitte in der Aufnahme nachhören. Ein Klick auf eine Zeit spielt ab dort.</p>
            <pre className="whitespace-pre-wrap rounded-lg bg-white p-5 font-sans leading-relaxed shadow-sm">
              {pages.flatMap((p) =>
                p.text.split('\n').map((line, i) => {
                  const at = unescape(line).match(/^#+\s+Zeit (\d+):(\d\d):00/)
                  if (!at) return <span key={i}>{readable(line, quote)}</span>
                  const seconds = +at[1] * 3600 + +at[2] * 60
                  return (
                    <button key={i} onClick={() => seek(seconds)} className="tag mt-2 hover:bg-mint hover:text-ink">
                      {clock(seconds)}
                    </button>
                  )
                }),
              )}
            </pre>
          </>
        )}
      </div>
    )
  } else if (ext === 'pdf') {
    // Eigener pdf.js-Viewer statt Browser-Viewer: springt auch in Safari zur richtigen Seite und markiert die Fundstelle
    const find = quote ? `&search=${encodeURIComponent(quote)}&phrase=true` : ''
    const src = `/pdfjs/web/viewer.html?file=${encodeURIComponent(rawUrl(file.id))}#page=${page ?? 1}${find}`
    body = <iframe title={file.name} src={src} className="h-full w-full" onLoad={(e) => {
      // Nach einem Klick ins PDF bekommt nur noch der Rahmen die Tasten; pdf.js selbst nimmt Esc für seine Suchleiste
      e.currentTarget.contentWindow!.addEventListener('keydown', (key) => {
        if (key.key === 'Escape') setTimeout(() => key.defaultPrevented || escape.current())
      })
    }} />
  } else if (IMAGE.includes(ext)) {
    body = <img src={rawUrl(file.id)} alt={file.name} className="m-auto max-h-full max-w-full object-contain" />
  } else if (MARKDOWN.includes(ext) && text !== null) {
    body = (
      <div className="h-full w-full overflow-auto p-6">
        <div className="mx-auto max-w-[70ch] leading-relaxed">
          <Markdown text={text} quote={quote} breaks />
        </div>
      </div>
    )
  } else if (TEXT.includes(ext)) {
    body = <pre className="h-full w-full overflow-auto whitespace-pre-wrap p-6 font-sans leading-relaxed">{text === null ? (typeof pages === 'string' ? pages : 'Lädt …') : mark(text, quote)}</pre>
  } else if (ext === 'html' || ext === 'htm') {
    body = <iframe title={file.name} sandbox="" src={rawUrl(file.id)} className="h-full w-full bg-white" />
  } else if (OFFICE.includes(ext)) {
    body =
      typeof pages === 'string' || pages === null ? (
        <p className="m-auto p-6 text-center text-gray-600">
          {pages ?? 'Lädt …'}
          <br />
          {download}
        </p>
      ) : (
        <div className="h-full w-full overflow-auto p-6">
          <p className="mb-4 text-sm text-gray-500">Gelesener Text der Datei. Das Original zeigt {download}.</p>
          {pages.map((p) => (
            <section
              key={p.page ?? 0}
              id={`seite-${p.page}`}
              className={`mb-6 rounded-lg bg-white p-5 shadow-sm ${p.page !== null && p.page === page ? 'ring-2 ring-blue-400' : ''}`}
            >
              {p.page !== null && (
                <h3 className="mb-2 text-sm font-semibold text-gray-500">
                  {unit} {p.page}
                </h3>
              )}
              <pre className="whitespace-pre-wrap font-sans leading-relaxed">{readable(p.text, quote)}</pre>
            </section>
          ))}
        </div>
      )
  } else {
    body = (
      <p className="m-auto p-6 text-center text-gray-600">
        Für diesen Dateityp gibt es keine Vorschau.
        <br />
        {download}
      </p>
    )
  }

  return <div className="flex min-h-0 flex-1 bg-gray-50">{body}</div>
}
