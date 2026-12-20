import { useEffect, useRef, useState } from 'react'
import { api, send, type Job } from './api'
import { CancelJob, JobFailures, useJobs } from './Jobs'
import { Markdown } from './Markdown'
import { useDialog } from './Dialog'

type Note = { id: number; name: string }

export function Summaries({ moduleId, openNote }: { moduleId: number; openNote: (note: Note) => void }) {
  const { jobs: all, error: jobError } = useJobs('summary', moduleId)
  const [removed, setRemoved] = useState(new Set<string>())
  const jobs = all.filter((j) => !removed.has(j.id))
  const [draft, setDraft] = useState<{ id: string; text: string } | null>(null)
  const [error, setError] = useState('')
  const { ask, dialog } = useDialog()
  async function remove(job: Job) {
    if (await ask({
      title: `Zusammenfassung aus „${job.file}“ entfernen?`,
      message: job.note_id === null
        ? 'Der Entwurf ist noch nicht als Notiz gespeichert und geht verloren.'
        : 'Die gespeicherte Notiz bleibt erhalten, nur der Eintrag hier verschwindet.',
      confirm: 'Entfernen', danger: job.note_id === null,
    }) === null) return
    setError('')
    try {
      await send('DELETE', `/jobs/${job.id}`)
      setRemoved((r) => new Set(r).add(job.id))
    } catch (e) {
      setError((e as Error).message)
    }
  }
  async function review(job: Job) {
    setError('')
    try {
      const loaded = await api<Job & { result: string }>(`/jobs/${job.id}`)
      if (loaded.note_id !== null && loaded.note_name) openNote({ id: loaded.note_id, name: loaded.note_name })
      else setDraft({ id: job.id, text: loaded.result })
    } catch (e) {
      setError((e as Error).message)
    }
  }
  if (!jobs.length && !jobError) return null
  return (
    <section className="my-4 rounded-lg border border-gray-200 bg-white p-4">
      <h3 className="mb-2 font-semibold">Lernzusammenfassungen</h3>
      <JobFailures jobs={jobs} error={jobError} />
      {jobs.filter((j) => j.status === 'waiting' || j.status === 'running').map((j) => (
        <p key={j.id} role="status" className="mb-2 text-sm text-gray-600">
          „{j.file}“: {j.status === 'waiting' ? 'wartet auf den vorigen Auftrag' : `${j.next_batch} von ${j.total} Teilen fertig`}.
          <CancelJob job={j} />
        </p>
      ))}
      {jobs.filter((j) => j.status === 'done').map((j) => (
        <div key={j.id} className="flex flex-wrap items-center gap-3 py-1 text-sm">
          <span>„{j.file}“ – {j.total} von {j.total} Teilen verarbeitet</span>
          <button onClick={() => review(j)} className="text-blue-700 underline">{j.note_id === null ? 'Entwurf prüfen' : 'Notiz öffnen'}</button>
          <button onClick={() => remove(j)} className="text-gray-500 underline hover:text-red-700">Entfernen</button>
        </div>
      ))}
      {error && <p role="alert" className="mt-2 text-red-700">{error}</p>}
      {draft && <SummaryDraft key={draft.id} draft={draft} onClose={() => setDraft(null)} onSaved={(note) => { setDraft(null); openNote(note) }} />}
      {dialog}
    </section>
  )
}

function SummaryDraft({ draft, onClose, onSaved }: { draft: { id: string; text: string }; onClose: () => void; onSaved: (note: Note) => void }) {
  const ref = useRef<HTMLDialogElement>(null)
  const [title, setTitle] = useState('Lernzusammenfassung')
  const [text, setText] = useState(draft.text)
  const [preview, setPreview] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const { ask, dialog } = useDialog()
  useEffect(() => {
    if (!ref.current?.open) ref.current?.showModal()
  }, [])
  async function close() {
    if (busy) return
    if ((text !== draft.text || title !== 'Lernzusammenfassung') && await ask({
      title: 'Änderungen verwerfen?',
      message: 'Der ursprüngliche Entwurf bleibt erhalten. Deine Änderungen hier werden ohne Speichern verworfen.',
      confirm: 'Verwerfen', danger: true,
    }) === null) return
    onClose()
  }
  async function save(confirm_share = false) {
    if (busy && !confirm_share) return
    setBusy(true)
    setError('')
    try {
      onSaved(await send<Note>('POST', `/summaries/${draft.id}/note`, { title: title.trim(), text, confirm_share }))
    } catch (e) {
      setBusy(false)
      if (!confirm_share && (e as { status?: number }).status === 409 && (e as Error).message.includes('freigegeben')) {
        if (await ask({
          title: 'In freigegebenem Ordner speichern?',
          message: (e as Error).message,
          confirm: 'Trotzdem speichern',
        }) !== null) await save(true)
        return
      }
      setError((e as Error).message)
    }
  }
  return <>
    <dialog
      ref={ref}
      aria-label="Lernzusammenfassung prüfen"
      onCancel={(e) => { e.preventDefault(); close() }}
      // Chromium schließt beim zweiten Escape trotz preventDefault selbst: wieder öffnen und wie „Schließen“ nachfragen
      onClose={() => {
        if (!ref.current?.isConnected) return
        ref.current.showModal()
        close()
      }}
      className="m-auto h-[90vh] w-[70rem] max-w-[95vw] rounded-xl p-0 shadow-xl backdrop:bg-black/40">
      <form onSubmit={(e) => { e.preventDefault(); save() }} className="flex h-full flex-col gap-3 p-5">
        <h2 className="text-lg font-semibold">Lernzusammenfassung prüfen</h2>
        <p className="text-sm text-gray-600">KI-generierter Entwurf: Bitte an den Quellen prüfen. Vor dem Speichern kannst du ihn bearbeiten. Erst mit „Fertig“ im Notiz-Editor wird die Notiz eingelesen.</p>
        <label className="flex items-center gap-3">Name der Notiz
          <input required disabled={busy} value={title} onChange={(e) => setTitle(e.target.value)} className="min-w-0 flex-1 rounded border border-gray-300 px-3 py-2" />
        </label>
        <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={preview} onChange={(e) => setPreview(e.target.checked)} />Vorschau anzeigen</label>
        {preview ? <div className="min-h-0 flex-1 overflow-auto rounded border border-gray-200 p-4"><Markdown text={text} /></div> : (
          <textarea aria-label="Zusammenfassung bearbeiten" disabled={busy} maxLength={2_000_000} value={text} onChange={(e) => setText(e.target.value)} className="min-h-0 flex-1 resize-none rounded border border-gray-300 p-4" />
        )}
        {error && <p role="alert" className="text-red-700">{error}</p>}
        <div className="flex justify-end gap-3">
          <button type="button" disabled={busy} onClick={close}>Schließen</button>
          <button type="submit" disabled={busy || !title.trim() || !text.trim()} className="rounded-full bg-blue-600 px-4 py-2 text-white disabled:opacity-50">{busy ? 'Speichert …' : 'Als Notiz speichern'}</button>
        </div>
      </form>
    </dialog>
    {dialog}
  </>
}
