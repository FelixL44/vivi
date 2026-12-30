import { useEffect, useRef, useState } from 'react'
import { api, filesFromDrop, filesFromInput, send, uploadAll, type Folder, type Notebook, type NotebookDetail, type NotebookFile, type Source, type Tree, type Upload, type Switch, type WebSearch } from './api'
import { unseen } from './answers'
import { Chat } from './Chat'
import { fileOptions } from './Cards'
import { useDialog } from './Dialog'
import { button } from './Files'

type Note = { id: number; name: string }
type Props = {
  tree: Tree; module: Folder; name: string
  reloadTree: () => Promise<unknown>
  openFile: (file: Note) => void
  openSource: (source: Source) => void
  openNote: (file: Note) => void
  fastMode: boolean; setFastMode: (on: boolean) => void; shortAnswers: Switch; web?: WebSearch
  openAll: () => void
  onBusy: (busy: boolean) => void; canRate: boolean; memoryOn?: boolean
  modelLabels?: Record<string, string>
}

export function Notebooks({ tree, module, name, reloadTree, openFile, openSource, openNote, fastMode, setFastMode, shortAnswers, web, openAll, onBusy, canRate, modelLabels, memoryOn }: Props) {
  const [books, setBooks] = useState<Notebook[]>([])
  // Läuft hier noch eine Antwort, gleich wieder zu ihr
  const [bookId, setBookId] = useState<number | null>(() => unseen((a) => a.moduleId === module.id && a.notebookId !== null)?.notebookId ?? null)
  const [book, setBook] = useState<NotebookDetail | null>(null)
  const [revision, setRevision] = useState(0)
  const [editing, setEditing] = useState<Notebook | 'new' | null>(null)
  const [adding, setAdding] = useState<'existing' | 'text' | 'youtube' | null>(null)
  const [chosen, setChosen] = useState<number[]>([])
  const [title, setTitle] = useState('')
  const [text, setText] = useState('')
  const [url, setUrl] = useState('')
  const [busy, setBusy] = useState(false)
  const [chatBusy, setChatBusy] = useState(false)
  const [progress, setProgress] = useState('')
  const [error, setError] = useState('')
  const input = useRef<HTMLInputElement>(null)
  const { ask, dialog } = useDialog()

  useEffect(() => {
    if (busy) return
    let alive = true
    Promise.all([
      api<Notebook[]>(`/notebooks?module_id=${module.id}`),
      bookId === null ? Promise.resolve(null) : api<NotebookDetail>(`/notebooks/${bookId}`),
    ]).then(([all, current]) => {
      if (alive) { setBooks(all); setBook(current) }
    }).catch((e) => { if (alive) setError(e.message) })
    return () => { alive = false }
  }, [module.id, bookId, revision, tree, busy])

  useEffect(() => {
    onBusy(busy || chatBusy)
    return () => onBusy(false)
  }, [busy, chatBusy, onBusy])

  useEffect(() => {
    if (bookId !== null) send('POST', '/warmup', { folder_id: module.id }).catch(() => {})
  }, [bookId, module.id])

  async function act(action: () => Promise<unknown>) {
    if (busy) return
    setBusy(true)
    setError('')
    try { await action() }
    catch (e) { setError((e as Error).message) }
    finally {
      setBusy(false)
      setProgress('')
      setRevision((n) => n + 1)
      reloadTree().catch((e) => setError(e.message))
    }
  }

  function select(id: number | null) {
    setBookId(id)
    setBook(null)
    setAdding(null)
    setError('')
  }

  function add(kind: typeof adding) {
    setAdding(kind)
    setChosen([])
    setTitle('')
    setText('')
    setUrl('')
  }

  async function upload(items: Upload[]) {
    if (!book || !items.length) return
    await act(() => uploadAll(module.id, items, (done) => setProgress(`Lade Quellen hoch … ${done} von ${items.length}`), book.id))
  }

  async function remove(item: Notebook) {
    if (await ask({ title: 'Notebook entfernen?', message: `„${item.name}“ und seine Chats werden gelöscht. Alle Dateien und Notizen bleiben im Modul erhalten.`, confirm: 'Entfernen', danger: true }) === null) return
    await act(async () => { await send('DELETE', `/notebooks/${item.id}`); select(null) })
  }

  async function unlink(file: NotebookFile) {
    if (!book) return
    if (await ask({ title: 'Aus dem Notebook entfernen?', message: `„${file.name}“ bleibt als Datei im Modul erhalten. Der Notebook-Chat verwendet sie danach nicht mehr.`, confirm: 'Entfernen' }) === null) return
    await act(() => send('DELETE', `/notebooks/${book.id}/sources/${file.id}`))
  }

  async function toggle(file: NotebookFile, included: boolean) {
    if (!book || busy) return
    const id = book.id
    const apply = (value: boolean) => setBook((current) => current?.id === id
      ? { ...current, files: current.files.map((f) => f.id === file.id ? { ...f, included: value } : f) } : current)
    apply(included)
    await act(async () => {
      try { await send('PATCH', `/notebooks/${id}/sources/${file.id}`, { included }) }
      catch (e) { apply(file.included); throw e }
    })
  }

  const linked = new Set(book?.files.map((f) => f.id))
  const available = fileOptions(tree, module.id).filter((f) => !linked.has(Number(f.value)))
  const sources = book?.files.filter((f) => f.role === 'source') ?? []
  const notes = book?.files.filter((f) => f.role === 'note') ?? []
  const active = books.filter((b) => !b.archived)
  const archived = books.filter((b) => b.archived)

  function fileRow(file: NotebookFile) {
    return <div key={file.id} className="rounded-md border border-gray-200 p-3">
      <label className="mb-1 flex items-start gap-2 text-sm">
        <input type="checkbox" checked={file.included} disabled={busy || !file.in_module}
          aria-label={`„${file.name}“ im Notebook-Chat verwenden`}
          onChange={(e) => toggle(file, e.target.checked)} />
        <span className="min-w-0 break-words">{file.name}</span>
      </label>
      <p className="mb-2 text-xs text-gray-500">{!file.in_module ? 'In ein anderes Modul verschoben; im Chat ausgeschlossen.'
        : file.status === 'done' ? file.role === 'note' && !file.sha256 ? 'Im Editor mit „Fertig“ einlesen.' : 'Durchsuchbar'
        : file.status === 'error' ? file.error : file.status === 'unsupported' ? 'Dieses Format ist nicht durchsuchbar.' : 'Wird eingelesen …'}</p>
      <div className="flex flex-wrap gap-3 text-xs">
        <button onClick={() => file.role === 'note' ? openNote(file) : openFile(file)} className="text-blue-700 underline">{file.role === 'note' ? 'Bearbeiten' : 'Öffnen'}</button>
        {file.source_url && <a href={file.source_url} target="_blank" rel="noopener noreferrer" className="text-blue-700 underline">Auf YouTube öffnen</a>}
        {file.in_module && file.status === 'error' && <button disabled={busy} onClick={() => act(() => send('POST', `/files/${file.id}/retry`))} className="text-blue-700 underline disabled:opacity-50">Erneut einlesen</button>}
        <button disabled={busy} onClick={() => unlink(file)} className="text-gray-500 underline disabled:opacity-50">Entfernen</button>
      </div>
    </div>
  }

  return <div className="flex h-full min-h-0 flex-col gap-4">
    <header className="flex flex-wrap items-start gap-3">
      <div className="min-w-0 flex-1 basis-full xl:basis-0">
        <h2 className="break-words text-3xl font-light tracking-[-0.04em]">{bookId === null ? `Notebooks · ${module.name}` : book?.name ?? 'Notebook wird geladen …'}</h2>
        <p className="mt-1 whitespace-pre-wrap text-sm text-gray-600">{book?.description || 'Quellen, eigene Notizen und Chat zu einem Thema – alles an einem Ort.'}</p>
      </div>
      {bookId === null ? <button className={button} disabled={busy} onClick={() => setEditing('new')}>+ Neues Notebook</button> : <>
        <button className={button} disabled={busy} onClick={() => select(null)}>Alle Notebooks</button>
        {book && <button className={button} disabled={busy} onClick={() => setEditing(book)}>Bearbeiten</button>}
        {book && <button className={button} disabled={busy || chatBusy} onClick={() => act(async () => { await send('PATCH', `/notebooks/${book.id}`, { archived: true }); select(null) })}>Archivieren</button>}
        {book && <button className={button} disabled={busy || chatBusy} onClick={() => remove(book)}>Entfernen</button>}
      </>}
    </header>
    {error && <p role="alert" className="rounded border border-red-200 bg-red-50 p-3 text-red-800">{error}</p>}
    {busy && <p role="status" className="text-sm text-gray-600">{progress || (adding === 'youtube' ? 'Rufe das YouTube-Transkript ab …' : 'Speichert …')}</p>}
    {bookId === null ? <div className="min-h-0 flex-1 overflow-auto">
      {active.length === 0 && <p className="py-8 text-gray-600">Noch keine Notebooks. Lege zum Beispiel eines für eine Hausarbeit oder ein Prüfungsthema an.</p>}
      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
        {active.map((b) => <button key={b.id} onClick={() => select(b.id)} className="rounded-lg border border-gray-200 bg-white p-5 text-left hover:border-blue-400 focus:outline-2 focus:outline-blue-500">
          <h3 className="mb-2 text-lg font-semibold">{b.name}</h3>
          <p className="mb-3 line-clamp-3 text-sm text-gray-600">{b.description || 'Eigenes Thema mit Quellen, Notizen und Chat.'}</p>
          <span className="text-xs text-gray-500">{b.source_count ?? 0} Quellen · {b.note_count ?? 0} Notizen</span>
        </button>)}
      </div>
      {archived.length > 0 && <details className="mt-6"><summary className="cursor-pointer font-medium">Archivierte Notebooks ({archived.length})</summary>
        {archived.map((b) => <div key={b.id} className="flex flex-wrap items-center gap-4 border-b border-gray-200 py-3">
          <span className="mr-auto">{b.name}</span>
          <button disabled={busy} className="text-blue-700 underline" onClick={() => act(() => send('PATCH', `/notebooks/${b.id}`, { archived: false }))}>Wiederherstellen</button>
          <button disabled={busy} className="text-gray-500 underline" onClick={() => remove(b)}>Entfernen</button>
        </div>)}
      </details>}
    </div> : book && !book.archived ? <div className="flex min-h-0 flex-1 gap-4">
      <aside className="w-64 shrink-0 space-y-5 overflow-auto rounded-lg border border-gray-200 bg-white p-4"
        aria-label="Notebook-Quellen und Notizen" onDragOver={(e) => e.preventDefault()}
        onDrop={(e) => { e.preventDefault(); if (!busy) filesFromDrop(e.dataTransfer).then(upload).catch((e) => setError(e.message)) }}>
        <section>
          <h3 className="mb-2 font-semibold">Quellen ({sources.length})</h3>
          <p className="mb-3 text-xs text-gray-500">Die Häkchen bestimmen, welche Quellen der Chat verwendet. Dateien kannst du hierher ziehen.</p>
          <div className="mb-3 flex flex-wrap gap-2">
            <button className={button} disabled={busy} onClick={() => input.current?.click()}>Hochladen</button>
            <button className={button} disabled={busy} onClick={() => add('existing')}>Vorhandene</button>
            <button className={button} disabled={busy} onClick={() => add('text')}>Text</button>
            <button className={button} disabled={busy} onClick={() => add('youtube')}>YouTube</button>
          </div>
          <input ref={input} aria-label="Quellen hochladen" type="file" multiple className="hidden" onChange={(e) => {
            if (e.target.files) upload(filesFromInput(e.target.files))
            e.target.value = ''
          }} />
          {adding && <form className="mb-4 space-y-3 rounded border border-gray-300 p-3" onSubmit={(e) => {
            e.preventDefault()
            act(async () => {
              if (adding === 'existing') await send('POST', `/notebooks/${book.id}/sources`, { file_ids: chosen })
              if (adding === 'text') await send('POST', `/notebooks/${book.id}/text`, { title: title.trim(), text })
              if (adding === 'youtube') await send('POST', `/notebooks/${book.id}/youtube`, { url: url.trim(), title: title.trim() })
              setAdding(null)
            })
          }}>
            <h4 className="text-sm font-semibold">{adding === 'existing' ? 'Vorhandene Quellen' : adding === 'text' ? 'Textquelle' : 'YouTube-Transkript'}</h4>
            {adding === 'existing' ? <fieldset disabled={busy} className="max-h-52 space-y-2 overflow-auto">
              <legend className="text-xs text-gray-500">Eingelesene Dateien dieses Moduls</legend>
              {available.map((f) => <label key={f.value} className="flex items-start gap-2 text-sm">
                <input type="checkbox" checked={chosen.includes(Number(f.value))} onChange={(e) => setChosen(e.target.checked ? [...chosen, Number(f.value)] : chosen.filter((id) => id !== Number(f.value)))} />{f.label}
              </label>)}
              {available.length === 0 && <p className="text-sm text-gray-500">Keine weiteren eingelesenen Dateien.</p>}
            </fieldset> : <>
              <label className="block text-sm">Name {adding === 'youtube' && '(optional)'}
                <input required={adding === 'text'} disabled={busy} maxLength={200} value={title} onChange={(e) => setTitle(e.target.value)} className="mt-1 w-full rounded border border-gray-300 px-2 py-1" />
              </label>
              {adding === 'text' ? <textarea aria-label="Quellentext" required disabled={busy} maxLength={2_000_000} value={text} onChange={(e) => setText(e.target.value)} rows={7} className="w-full rounded border border-gray-300 p-2 text-sm" /> : <>
                <label className="block text-sm">Video-Link<input type="url" required disabled={busy} value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://www.youtube.com/watch?v=…" className="mt-1 w-full rounded border border-gray-300 px-2 py-1" /></label>
                <p className="text-xs text-gray-600">„Importieren“ verbindet Vivi mit YouTube und ruft vorhandene Untertitel ab. Deine lokalen Unterlagen und Fragen werden dabei nicht gesendet. Anschließend bleibt die Verarbeitung lokal. Ohne verfügbare Untertitel ist kein Import möglich.</p>
              </>}
            </>}
            <div className="flex flex-wrap gap-2">
              <button type="submit" className={button} disabled={busy || (adding === 'existing' && chosen.length === 0)}> {adding === 'youtube' ? 'Importieren' : 'Hinzufügen'}</button>
              <button type="button" className={button} disabled={busy} onClick={() => setAdding(null)}>Abbrechen</button>
            </div>
          </form>}
          <div className="space-y-2">{sources.map(fileRow)}</div>
          {sources.length === 0 && <p className="text-sm text-gray-500">Füge Dateien, Text oder ein YouTube-Transkript hinzu.</p>}
        </section>
        <section className="border-t border-gray-200 pt-4">
          <h3 className="mb-2 font-semibold">Notizen ({notes.length})</h3>
          <button className={`${button} mb-3`} disabled={busy} onClick={async () => {
            const title = await ask({ title: 'Neue Notebook-Notiz', input: 'Notiz', confirm: 'Anlegen' })
            if (title !== null) await act(async () => openNote(await send<Note>('POST', `/notebooks/${book.id}/notes`, { title })))
          }}>+ Neue Notiz</button>
          <p className="mb-3 text-xs text-gray-500">Antworten im Chat kannst du ebenfalls als Notebook-Notiz speichern. Notizen werden erst mit „Fertig“ im Editor durchsuchbar.</p>
          <div className="space-y-2">{notes.map(fileRow)}</div>
        </section>
      </aside>
      <div className="min-h-0 min-w-0 flex-1">
        <Chat key={book.id} tree={tree} name={name} moduleId={module.id} initialFileId={null} notebook={book}
          fastMode={fastMode} setFastMode={setFastMode} shortAnswers={shortAnswers} web={web} canRate={canRate} memoryOn={memoryOn} onBusy={setChatBusy} openAll={openAll} openSource={openSource} modelLabels={modelLabels}
          onNoteCreated={(note) => { setRevision((n) => n + 1); openNote(note); reloadTree().catch((e) => setError(e.message)) }} />
      </div>
    </div> : book?.archived ? <p>Dieses Notebook ist archiviert. Unter „Alle Notebooks“ kannst du es wiederherstellen.</p> : <p role="status">Lade Notebook …</p>}
    {editing && <NotebookEditor key={editing === 'new' ? 'new' : editing.id} notebook={editing === 'new' ? null : editing} moduleId={module.id}
      onClose={() => setEditing(null)} onSaved={(saved) => { setEditing(null); select(saved.id); setRevision((n) => n + 1) }} />}
    {dialog}
  </div>
}

function NotebookEditor({ notebook, moduleId, onClose, onSaved }: { notebook: Notebook | null; moduleId: number; onClose: () => void; onSaved: (notebook: Notebook) => void }) {
  const ref = useRef<HTMLDialogElement>(null)
  const [name, setName] = useState(notebook?.name ?? '')
  const [description, setDescription] = useState(notebook?.description ?? '')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  useEffect(() => { if (!ref.current?.open) ref.current?.showModal() }, [])
  return <dialog ref={ref} aria-label={notebook ? 'Notebook bearbeiten' : 'Neues Notebook'} onCancel={(e) => { e.preventDefault(); if (!busy) onClose() }} className="m-auto w-[32rem] max-w-[95vw] rounded-xl p-6 shadow-xl backdrop:bg-black/40">
    <form className="space-y-4" onSubmit={async (e) => {
      e.preventDefault()
      if (busy) return
      setBusy(true)
      setError('')
      try { onSaved(await send<Notebook>(notebook ? 'PATCH' : 'POST', notebook ? `/notebooks/${notebook.id}` : '/notebooks', { module_id: moduleId, name: name.trim(), description })) }
      catch (e) { setError((e as Error).message); setBusy(false) }
    }}>
      <h2 className="text-xl font-semibold">{notebook ? 'Notebook bearbeiten' : 'Neues Notebook'}</h2>
      <label className="block text-sm">Name<input autoFocus required maxLength={200} disabled={busy} value={name} onChange={(e) => setName(e.target.value)} className="mt-1 w-full rounded border border-gray-300 px-3 py-2" /></label>
      <label className="block text-sm">Beschreibung (optional)<textarea maxLength={1000} disabled={busy} value={description} onChange={(e) => setDescription(e.target.value)} rows={4} className="mt-1 w-full rounded border border-gray-300 px-3 py-2" /></label>
      <p className="text-xs text-gray-500">Zum Beispiel das Thema deiner Hausarbeit oder eine Lernfrage. Die Beschreibung hilft dem lokalen Chat bei der Einordnung.</p>
      {error && <p role="alert" className="text-red-700">{error}</p>}
      <div className="flex justify-end gap-3"><button type="button" disabled={busy} onClick={onClose}>Abbrechen</button><button type="submit" disabled={busy || !name.trim()} className={button}>{busy ? 'Speichert …' : 'Speichern'}</button></div>
    </form>
  </dialog>
}
