import { useMemo, useRef, useState, type ChangeEvent } from 'react'
import { api, byName, effectiveShare, filesFromDrop, filesFromInput, folderPaths, send, type FileItem, type Folder, type Kind, type Tree, type Upload } from './api'
import { useDialog } from './Dialog'
import { claudeItem, dragged, endDrag, FolderTree, type Actions } from './FolderTree'
import { Menu } from './Menu'
import { Summaries } from './Summaries'

export const button =
  'rounded-sm bg-gray-900/5 px-3 py-1.5 hover:bg-mint hover:text-ink focus-within:outline-2 focus-within:outline-blue-600 disabled:cursor-not-allowed disabled:opacity-40 disabled:hover:bg-gray-900/5 disabled:hover:text-inherit'

function group<T extends { name: string }, K>(items: T[], key: (t: T) => K) {
  const map = new Map<K, T[]>()
  for (const item of [...items].sort(byName)) {
    const list = map.get(key(item))
    if (list) list.push(item)
    else map.set(key(item), [item])
  }
  return map
}

type Props = {
  tree: Tree
  module: Folder
  run: (action: () => Promise<unknown>) => Promise<void>
  upload: (folderId: number, items: Upload[]) => Promise<void>
  openFile: (file: FileItem) => void
  chatWithFile: (file: FileItem) => void
  notify: (text: string) => void
  openNotes: (file: { id: number; name: string }, slides: FileItem | null, slideFiles: FileItem[]) => void
  groqReady: boolean // Groq-Schlüssel eingetragen: dann gibt es „Mit Groq abschreiben“
  claudeReady: boolean // Claude verbunden
  moodle: boolean // Moodle verbunden und diesem Modul ein Kurs zugeordnet: dann gibt es „Neu aus Moodle“
}

export type MoodleResult = { neu: number; bekannt: number; zu_gross: number; fehler: number }
export const moodleResult = (r: MoodleResult) =>
  (r.neu ? `${r.neu === 1 ? 'Eine neue Datei' : `${r.neu} neue Dateien`} aus Moodle geholt, Vivi liest sie jetzt ein.` : 'Nichts Neues in Moodle.')
  + (r.zu_gross ? ` ${r.zu_gross} zu große übersprungen (meist Videos).` : '')
  + (r.fehler ? ` ${r.fehler} ließen sich nicht laden.` : '')

const duration = (minutes: number) =>
  minutes < 90 ? `${minutes} Minuten` : `${(minutes / 60).toLocaleString('de-DE', { maximumFractionDigits: 1 })} Stunden`

export function Files({ tree, module, run, upload, openFile, chatWithFile, notify, openNotes, groqReady, claudeReady, moodle }: Props) {
  const [open, setOpen] = useState(new Set<number>())
  const folderInput = useRef<HTMLInputElement>(null)
  const { ask, dialog } = useDialog()

  const folders = useMemo(() => group(tree.folders, (f) => f.parent_id), [tree.folders])
  const files = useMemo(() => group(tree.files, (f) => f.folder_id), [tree.files])
  const paths = useMemo(() => folderPaths(tree.folders), [tree.folders])
  const descendants = (id: number): number[] => [id, ...(folders.get(id) ?? []).flatMap((f) => descendants(f.id))]

  const openFolder = (id: number) => setOpen((o) => new Set(o).add(id))
  const toggle = (id: number) =>
    setOpen((o) => {
      const next = new Set(o)
      if (!next.delete(id)) next.add(id)
      return next
    })

  async function uploadInto(folderId: number, items: Upload[]) {
    await upload(folderId, items)
    openFolder(folderId)
  }

  const moveTo = (kind: Kind, id: number, folderId: number) =>
    run(() => send('PATCH', `/${kind}s/${id}`, kind === 'file' ? { folder_id: folderId } : { parent_id: folderId }))

  // Folien dieses Moduls, die neben der Mitschrift stehen können (neueste zuerst)
  const slideFiles = descendants(module.id)
    .flatMap((id) => files.get(id) ?? [])
    .filter((f) => /\.(pdf|pptx?)$/i.test(f.name))
    .sort((a, b) => b.id - a.id)

  async function startNotes() {
    const title = await ask({
      title: 'Mitschreiben',
      message: 'Die Mitschrift landet als Datei im Ordner „Notizen“. Wie soll sie heißen?',
      input: `Mitschrift ${new Date().toLocaleDateString('de-DE')}`,
      confirm: 'Weiter',
    })
    if (!title) return
    let slides: FileItem | null = null
    if (slideFiles.length) {
      const pick = await ask({
        title: 'Folien daneben zeigen?',
        message: 'Vivi zeigt die Folien links neben deiner Mitschrift. Mit „Folie“ fügst du einen Verweis auf die gerade sichtbare Folie ein.',
        options: [...slideFiles.map((f) => ({ value: String(f.id), label: f.name })), { value: '', label: 'Ohne Folien' }],
        confirm: "Los geht's",
      })
      if (pick === null) return
      slides = slideFiles.find((f) => String(f.id) === pick) ?? null
    }
    await run(async () => {
      const note = await send<{ id: number; name: string }>('POST', '/notes', { folder_id: module.id, title })
      openNotes(note, slides, slideFiles)
    })
  }

  // FEL-185: Freigabe für Claude direkt am Ordner; gleicht er danach seinem Elternordner, erbt er wieder (null)
  const claudeShared = (f: Folder) => effectiveShare(tree.folders, f).includes('anthropic')
  async function toggleClaude(f: Folder) {
    const on = !claudeShared(f)
    if (on && (await ask({
      title: `„${f.name}“ für Claude freigeben?`,
      message: 'Claude bekommt bei Fragen passende Ausschnitte aus diesem Ordner, mit Dateinamen. Schon Gesendetes lässt sich nicht zurückholen.',
      confirm: 'Freigeben',
    })) === null) return
    const now = effectiveShare(tree.folders, f)
    const next = on ? [...now, 'anthropic'] : now.filter((k) => k !== 'anthropic')
    const parent = tree.folders.find((x) => x.id === f.parent_id)
    const inherits = parent && [...next].sort().join() === [...effectiveShare(tree.folders, parent)].sort().join()
    await run(() => send('PATCH', `/folders/${f.id}`, { freigabe: inherits ? null : next }))
  }

  const actions: Actions = {
    openFile,
    claude: toggleClaude,
    claudeShared,
    claudeReady,
    chat: chatWithFile,
    write: (file) => openNotes(file, null, slideFiles),
    retry: (file) => run(() => send('POST', `/files/${file.id}/retry`)),
    groqReady,
    async transcription(file, groq) {
      if (
        groq &&
        (await ask({
          title: `„${file.name}“ mit Groq abschreiben?`,
          message:
            'Die Aufnahme wird dafür ins Internet an Groq (USA) geschickt. Das ist viel schneller, aber nur für eigene Aufnahmen gedacht, z. B. wenn du mit Freundinnen lernst, und alle auf der Aufnahme müssen einverstanden sein. Vorlesungen bitte nicht: die schreibt Vivi auf deinem Laptop ab.',
          confirm: 'An Groq schicken',
        })) === null
      )
        return
      await run(() => send('PUT', `/files/${file.id}/transcription`, { groq }))
    },
    async summarize(file) {
      await run(async () => {
        const { parts } = await api<{ parts: number }>(`/summaries/parts/${file.id}`)
        // shortcut: 2–3 min je Teil aus dem Zusammenfassungs-Test auf dem i9 (CLAUDE.md, ~2 min je 7.000 Zeichen); nach dem Hardwaretest anpassen
        const confirmed = await ask({
          title: `Lernzusammenfassung aus „${file.name}“`,
          message: `Vivi verarbeitet die ganze Datei in ${parts} ${parts === 1 ? 'Teil' : 'Teilen'} im Hintergrund. `
            + `Auf dem Intel-MacBook dauert ein Teil grob 2–3 Minuten, insgesamt also etwa ${duration(parts * 2)} bis ${duration(parts * 3)}; auf neueren Macs deutlich kürzer. `
            + 'Karteikarten- und Glossar-Aufträge warten so lange. Du kannst jederzeit abbrechen und später fortsetzen. '
            + 'Den Fortschritt und den Entwurf zum Prüfen findest du hier unter „Lernzusammenfassungen“.',
          confirm: 'Erstellen',
        })
        if (confirmed !== null) await send('POST', '/summaries/generate', { file_id: file.id })
      })
    },
    async makeCards(file) {
      const count = await ask({
        title: `Karteikarten aus „${file.name}“`,
        message: 'Vivi schlägt Karten vor, du prüfst sie danach im Bereich „Karten“ unter „Vorschläge“. Das läuft im Hintergrund.',
        options: ['5', '10', '20'].map((n) => ({ value: n, label: `${n} Karten` })),
        confirm: 'Erstellen',
      })
      if (!count) return
      await run(() => send('POST', '/cards/generate', { file_id: file.id, count: Number(count) }))
      notify(`Vivi erstellt Karteikarten aus „${file.name}“. Du findest sie gleich unter „Karten“ → „Vorschläge“.`)
    },
    async newFolder(parent) {
      const name = await ask({ title: `Neuer Ordner in „${parent.name}“`, input: '', confirm: 'Anlegen' })
      if (!name) return
      await run(() => send('POST', '/folders', { name, parent_id: parent.id }))
      openFolder(parent.id)
    },
    async rename(kind, item) {
      const name = await ask({ title: 'Umbenennen', input: item.name, confirm: 'Umbenennen' })
      if (name && name !== item.name) await run(() => send('PATCH', `/${kind}s/${item.id}`, { name }))
    },
    async move(kind, item) {
      const exclude = new Set(kind === 'folder' ? descendants(item.id) : [])
      const options = tree.folders
        .filter((f) => !exclude.has(f.id))
        .map((f) => ({ value: String(f.id), label: paths.get(f.id)! }))
        .sort((a, b) => a.label.localeCompare(b.label, 'de'))
      const target = await ask({ title: `„${item.name}“ verschieben nach`, options, confirm: 'Verschieben' })
      if (target) await moveTo(kind, item.id, Number(target))
    },
    async remove(kind, item) {
      const count = kind === 'folder' ? descendants(item.id).reduce((n, id) => n + (files.get(id)?.length ?? 0), 0) : 0
      let message =
        kind === 'file'
          ? `„${item.name}“ wird in den Papierkorb verschoben.`
          : `„${item.name}“ und ${count === 1 ? 'eine Datei' : `${count} Dateien`} darin werden in den Papierkorb verschoben.`
      message += ' Dort kannst du sie wiederherstellen.'
      if (kind === 'folder' && (item as Folder).parent_id === null) message += ' Die Chats, Karteikarten und das Glossar dieses Moduls werden endgültig gelöscht.'
      const ok = await ask({ title: 'Löschen?', message, confirm: 'In den Papierkorb', danger: true })
      if (ok !== null) await run(() => send('DELETE', `/${kind}s/${item.id}`))
    },
    drop(folderId, e) {
      e.preventDefault()
      e.stopPropagation()
      // Verschieben nur, wenn Vivi das Ziehen selbst gestartet hat; die Drag-Daten selbst kann jede Webseite fälschen
      const moved = dragged
      endDrag()
      if (moved) {
        if (!(moved.kind === 'folder' && moved.id === folderId)) moveTo(moved.kind, moved.id, folderId)
        return
      }
      filesFromDrop(e.dataTransfer).then((items) => uploadInto(folderId, items))
    },
  }

  const fromInput = (e: ChangeEvent<HTMLInputElement>) => {
    const items = e.target.files ? filesFromInput(e.target.files) : []
    e.target.value = ''
    uploadInto(module.id, items)
  }

  return (
    <div className="min-h-full" onDragOver={(e) => e.preventDefault()} onDrop={(e) => actions.drop(module.id, e)}>
      <header className="mb-6 flex flex-wrap items-center gap-x-4 gap-y-3">
        <h1 className="mr-auto min-w-0 text-3xl font-light tracking-[-0.04em] break-words">{module.name}</h1>
        <div className="flex flex-wrap items-center gap-2">
          <label data-tour="add-files" className="cursor-pointer rounded-full bg-blue-600 px-4 py-1.5 font-medium text-white outline-offset-2 focus-within:outline-2 focus-within:outline-blue-600 hover:bg-blue-700">
            Dateien hinzufügen
            <input type="file" multiple className="sr-only" onChange={fromInput} />
          </label>
          <button className={button} onClick={startNotes}>
            Mitschreiben
          </button>
          {moodle && (
            <button className={button} onClick={() => run(async () => notify(moodleResult(await send<MoodleResult>('POST', '/moodle/sync', { module_id: module.id }))))}>
              Neu aus Moodle
            </button>
          )}
          <Menu label={`Aktionen für das Modul „${module.name}“`} className="h-9 w-9 bg-gray-900/5 hover:bg-mint hover:text-ink" items={[
            { label: 'Neuer Ordner', onClick: () => actions.newFolder(module) },
            { label: 'Ordner hochladen', onClick: () => folderInput.current?.click() },
            { label: 'Neu einlesen', title: 'Änderungen übernehmen, die im Finder gemacht wurden', onClick: () => run(() => send('POST', '/rescan')) },
            { label: 'Umbenennen', onClick: () => actions.rename('folder', module) },
            claudeItem(module, actions),
            { label: 'Modul löschen', danger: true, onClick: () => actions.remove('folder', module) },
          ]} />
          <input ref={folderInput} type="file" className="hidden" onChange={fromInput} {...{ webkitdirectory: '' }} />
        </div>
      </header>

      <Summaries moduleId={module.id} openNote={(file) => openNotes(file, null, slideFiles)} />
      <section className="rounded-lg border border-gray-200 bg-white p-2">
        <FolderTree parentId={module.id} folders={folders} files={files} open={open} toggle={toggle} actions={actions} />
      </section>
      <p className="mt-4 rounded-lg border-2 border-dashed border-gray-300 p-6 text-center text-gray-500">
        Dateien oder ganze Ordner hierher ziehen. Auf einen Ordner gezogen, landen sie direkt dort.
      </p>
      {dialog}
    </div>
  )
}
