import { useState, type DragEvent } from 'react'
import { formatSize, isMedia, rawUrl, type FileItem, type FileStatus, type Folder, type Kind } from './api'
import { Icon } from './Icon'
import { Menu } from './Menu'

export const DRAG_TYPE = 'application/x-studirag'

export type Actions = {
  openFile: (f: FileItem) => void
  chat: (f: FileItem) => void
  retry: (f: FileItem) => void
  groqReady: boolean
  transcription: (f: FileItem, groq: boolean) => void // Aufnahme lokal oder über Groq abschreiben
  makeCards: (f: FileItem) => void
  summarize: (f: FileItem) => void
  write: (f: FileItem) => void
  newFolder: (parent: Folder) => void
  claude: (f: Folder) => void // für Claude freigeben bzw. aufheben (FEL-185)
  claudeShared: (f: Folder) => boolean
  claudeReady: boolean // Claude verbunden: erst dann gibt es „Für Claude freigeben“
  rename: (kind: Kind, item: Folder | FileItem) => void
  move: (kind: Kind, item: Folder | FileItem) => void
  remove: (kind: Kind, item: Folder | FileItem) => void
  drop: (folderId: number, e: DragEvent) => void
}

type TreeProps = {
  parentId: number
  folders: Map<number | null, Folder[]>
  files: Map<number, FileItem[]>
  open: Set<number>
  toggle: (id: number) => void
  actions: Actions
  depth?: number
}

/** Was gerade in der Ablage gezogen wird. Nur im Speicher: Drag-Daten kann auch eine fremde Webseite setzen. */
export let dragged: { kind: Kind; id: number } | null = null

const startDrag = (kind: Kind, id: number) => (e: DragEvent) => {
  e.stopPropagation()
  dragged = { kind, id }
  e.dataTransfer.setData(DRAG_TYPE, JSON.stringify({ kind, id })) // nur damit jeder Browser das Ziehen startet; gelesen wird es nicht
}

export const endDrag = () => {
  dragged = null
}

const rowMenu = 'w-9 self-stretch text-gray-500 hover:bg-gray-200 hover:text-gray-900'

/** Freigeben nur, wenn Claude verbunden ist; aufheben lässt sich eine Freigabe immer. */
export const claudeItem = (f: Folder, actions: Pick<Actions, 'claude' | 'claudeShared' | 'claudeReady'>) => {
  const shared = actions.claudeShared(f)
  return (shared || actions.claudeReady) && { label: shared ? 'Claude-Freigabe aufheben' : 'Für Claude freigeben', onClick: () => actions.claude(f) }
}

export function FolderTree(p: TreeProps) {
  const depth = p.depth ?? 0
  return (
    <ul className="relative">
      {/* Gepunktete Führungslinie unter dem Pfeil des Elternordners */}
      {depth > 0 && <span aria-hidden className="absolute top-0 bottom-1 border-l border-dotted border-gray-400" style={{ left: depth * 20 - 9 }} />}
      {(p.folders.get(p.parentId) ?? []).map((f) => (
        <FolderRow key={f.id} {...p} folder={f} depth={depth} />
      ))}
      {(p.files.get(p.parentId) ?? []).map((f) => (
        <FileRow key={f.id} file={f} depth={depth} actions={p.actions} />
      ))}
    </ul>
  )
}

function FolderRow({ folder, depth, ...p }: TreeProps & { folder: Folder; depth: number }) {
  const [over, setOver] = useState(false)
  const isOpen = p.open.has(folder.id)
  return (
    <li>
      <div
        draggable
        onDragStart={startDrag('folder', folder.id)}
        onDragEnd={endDrag}
        onDragOver={(e) => {
          e.preventDefault()
          e.stopPropagation()
          setOver(true)
        }}
        onDragLeave={() => setOver(false)}
        onDrop={(e) => {
          setOver(false)
          p.actions.drop(folder.id, e)
        }}
        className={`flex items-center rounded-md ${over ? 'bg-blue-100 ring-2 ring-blue-400' : 'hover:bg-gray-100'}`}
      >
        <button
          onClick={() => p.toggle(folder.id)}
          aria-expanded={isOpen}
          style={{ paddingLeft: depth * 20 + 4 }}
          className="flex min-w-0 flex-1 items-center gap-2 py-1.5 text-left"
        >
          <span className="flex w-4 justify-center text-gray-500">
            <Icon name={isOpen ? 'chevronDown' : 'chevronRight'} scale={1} />
          </span>
          <Icon name={isOpen ? 'folderOpen' : 'folder'} />
          <span className="truncate">{folder.name}</span>
          {p.actions.claudeShared(folder) && <span className="smallcaps shrink-0 text-blue-700" title="Für Claude freigegeben">Claude</span>}
        </button>
        <Menu label={`Aktionen für „${folder.name}“`} className={rowMenu} items={[
          { label: 'Neuer Ordner', onClick: () => p.actions.newFolder(folder) },
          { label: 'Umbenennen', onClick: () => p.actions.rename('folder', folder) },
          { label: 'Verschieben', onClick: () => p.actions.move('folder', folder) },
          claudeItem(folder, p.actions),
          { label: 'Löschen', danger: true, onClick: () => p.actions.remove('folder', folder) },
        ]} />
      </div>
      {isOpen && <FolderTree {...p} parentId={folder.id} depth={depth + 1} />}
    </li>
  )
}

const BADGES: Record<FileStatus, { text: string; className: string } | null> = {
  pending: { text: 'wartet', className: 'text-gray-600' },
  processing: { text: 'wird gelesen …', className: 'bg-mint text-ink' },
  done: null,
  error: { text: 'Fehler', className: 'text-red-700' },
  unsupported: { text: 'nicht durchsuchbar', className: 'text-gray-500' },
}

function FileRow({ file, depth, actions }: { file: FileItem; depth: number; actions: Actions }) {
  const badge = BADGES[file.status]
  const waiting = isMedia(file.name) && (file.status === 'pending' || file.status === 'error') // Wahl lokal/Groq nur vor dem Abschreiben
  return (
    <li>
      <div
        draggable
        onDragStart={startDrag('file', file.id)}
        onDragEnd={endDrag}
        onDragOver={(e) => e.preventDefault()}
        onDrop={(e) => actions.drop(file.folder_id, e)}
        className="flex items-center rounded-md hover:bg-gray-100"
      >
        <button onClick={() => actions.openFile(file)} style={{ paddingLeft: depth * 20 + 24 }} className="flex min-w-0 flex-1 items-start gap-2 py-1.5 text-left">
          <Icon name="file" className="mt-[3px] text-gray-600" />
          <span className="min-w-0">
            <span className="block truncate">{file.name}</span>
            {file.error && <span className="block text-sm text-red-700">{file.error}</span>}
          </span>
          {badge && (
            <span className={`tag mt-[3px] shrink-0 ${badge.className}`}>
              {file.status === 'processing' && isMedia(file.name) ? 'wird abgeschrieben …' : badge.text}
              {file.transcribe_with === 'groq' && file.status !== 'error' ? ' (Groq)' : ''}
            </span>
          )}
          <span className="mt-1 ml-auto shrink-0 px-2 font-mono text-xs text-gray-500">{formatSize(file.size)}</span>
        </button>
        <Menu label={`Aktionen für „${file.name}“`} className={rowMenu} items={[
          file.status === 'error' && { label: 'Erneut versuchen', onClick: () => actions.retry(file) },
          waiting && file.transcribe_with !== 'groq' && actions.groqReady && { label: 'Mit Groq abschreiben', onClick: () => actions.transcription(file, true) },
          waiting && file.transcribe_with === 'groq' && { label: 'Doch lokal abschreiben', onClick: () => actions.transcription(file, false) },
          file.status === 'done' && { label: 'Mit dieser Datei chatten', onClick: () => actions.chat(file) },
          file.status === 'done' && { label: 'Karteikarten erstellen', onClick: () => actions.makeCards(file) },
          file.status === 'done' && { label: 'Lernzusammenfassung erstellen', onClick: () => actions.summarize(file) },
          /\.(md|markdown|txt)$/i.test(file.name) && { label: 'Bearbeiten', onClick: () => actions.write(file) },
          { label: 'Herunterladen', href: rawUrl(file.id, true) },
          { label: 'Umbenennen', onClick: () => actions.rename('file', file) },
          { label: 'Verschieben', onClick: () => actions.move('file', file) },
          { label: 'Löschen', danger: true, onClick: () => actions.remove('file', file) },
        ]} />
      </div>
    </li>
  )
}
