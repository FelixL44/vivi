import { useEffect, useMemo, useState, type ChangeEvent } from 'react'
import { api, byName, filesFromDrop, filesFromInput, folderPaths, send, track, type FileItem, type Tree, type Upload } from './api'
import { useDialog } from './Dialog'
import { button } from './Files'
import { Icon } from './Icon'

type Props = {
  tree: Tree
  run: (action: () => Promise<unknown>) => Promise<void>
  upload: (items: Upload[]) => Promise<void> // legt flach im Eingang ab
  openFile: (file: FileItem) => void
}

/** Eingang: lose Dateien, die sie in kein Modul gelegt hat. Nach dem Einlesen schlägt Vivi vor, wohin sie gehören. */
export function Inbox({ tree, run, upload, openFile }: Props) {
  const [suggested, setSuggested] = useState<Record<string, number[]>>({})
  const { ask, dialog } = useDialog()
  const paths = useMemo(() => folderPaths(tree.folders), [tree.folders])
  const where = (id: number) => paths.get(id)?.replaceAll(' / ', ' › ') ?? ''
  const files = tree.files.filter((f) => f.folder_id === tree.inbox).sort(byName)
  const hasModules = tree.folders.some((f) => f.parent_id === null && f.id !== tree.inbox)

  // Neu fragen, sobald eine Datei fertig gelesen ist oder ein Ordner dazukommt
  const ready = files
    .filter((f) => f.status === 'done')
    .map((f) => f.id)
    .join()
  useEffect(() => {
    if (ready) api<Record<string, number[]>>('/inbox/suggestions').then(setSuggested, () => {})
  }, [ready, tree.folders.length])

  function sort(file: FileItem, folderId: number) {
    const s = suggested[file.id] ?? []
    track('inbox_sorted', { wahl: folderId === s[0] ? 'vorschlag1' : folderId === s[1] ? 'vorschlag2' : 'anders', anzahl: 1 })
    return run(() => send('PATCH', `/files/${file.id}`, { folder_id: folderId }))
  }
  const sortable = files.filter((f) => suggested[f.id])

  async function sortAll() {
    track('inbox_sorted', { wahl: 'alle', anzahl: sortable.length })
    await run(async () => {
      for (const f of sortable) await send('PATCH', `/files/${f.id}`, { folder_id: suggested[f.id][0] })
    })
  }

  async function choose(file: FileItem) {
    const first = String(suggested[file.id]?.[0])
    const options = tree.folders
      .filter((f) => f.id !== tree.inbox)
      .map((f) => ({ value: String(f.id), label: where(f.id) }))
      .sort((a, b) => a.label.localeCompare(b.label, 'de'))
      .sort((a, b) => Number(b.value === first) - Number(a.value === first)) // Vorschlag vorausgewählt
    const target = await ask({ title: `Wohin mit „${file.name}“?`, options, confirm: 'Einsortieren' })
    if (target) await sort(file, Number(target))
  }

  const fromInput = (e: ChangeEvent<HTMLInputElement>) => {
    const items = e.target.files ? filesFromInput(e.target.files) : []
    e.target.value = ''
    upload(items)
  }

  return (
    <div
      className="mx-auto min-h-full max-w-3xl"
      onDragOver={(e) => e.preventDefault()}
      onDrop={(e) => {
        e.preventDefault()
        filesFromDrop(e.dataTransfer).then(upload)
      }}
    >
      <header className="mb-2 flex flex-wrap items-center gap-2">
        <h2 className="mr-auto text-3xl font-light tracking-[-0.04em]">Eingang</h2>
        {sortable.length > 1 && (
          <button onClick={sortAll} className="rounded-full bg-blue-600 px-3 py-1.5 font-medium text-white hover:bg-blue-700">
            Alle wie vorgeschlagen einsortieren
          </button>
        )}
        <label className={`${button} cursor-pointer`}>
          Dateien hinzufügen
          <input type="file" multiple className="sr-only" onChange={fromInput} />
        </label>
      </header>
      <p className="mb-6 text-gray-600">
        Hier landen einzelne Dateien, die du in kein Modul gezogen hast. Sobald Vivi eine gelesen hat, schlägt sie vor, wohin sie gehört.
      </p>
      {!hasModules && files.length > 0 && (
        <p className="mb-4 rounded-md bg-blue-50 px-4 py-3 text-blue-800">Leg zuerst links ein Modul an, dann weiß Vivi, wohin damit.</p>
      )}

      {files.length ? (
        <ul className="space-y-2">
          {files.map((f) => {
            const s = suggested[f.id]
            const reading = f.status === 'pending' || f.status === 'processing'
            return (
              <li key={f.id} className="rounded-lg border border-gray-200 bg-white px-4 py-3">
                <button onClick={() => openFile(f)} className="flex max-w-full items-center gap-2 truncate text-left font-medium hover:underline">
                  <Icon name="file" /> {f.name}
                </button>
                <div className="mt-2 flex flex-wrap items-center gap-2">
                  {reading ? (
                    <span className="text-sm text-gray-500">Vivi liest die Datei …</span>
                  ) : s ? (
                    <>
                      <span className="text-sm text-gray-600">Gehört wohl zu</span>
                      <button onClick={() => sort(f, s[0])} className="rounded-full bg-blue-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-blue-700">
                        {where(s[0])}
                      </button>
                      {s[1] !== undefined && (
                        <button onClick={() => sort(f, s[1])} className={`${button} text-sm`}>
                          oder {where(s[1])}
                        </button>
                      )}
                      <button onClick={() => choose(f)} className="text-sm text-gray-600 underline hover:text-gray-900">
                        woandershin …
                      </button>
                    </>
                  ) : (
                    <>
                      <span className="text-sm text-gray-500">
                        {f.status === 'error' ? f.error : f.status === 'unsupported' ? 'Nicht durchsuchbar, such den Ort bitte selbst aus.' : 'Wohin damit?'}
                      </span>
                      {hasModules && (
                        <button onClick={() => choose(f)} className={`${button} text-sm`}>
                          Einsortieren …
                        </button>
                      )}
                    </>
                  )}
                </div>
              </li>
            )
          })}
        </ul>
      ) : (
        <p className="rounded-lg border-2 border-dashed border-gray-300 p-10 text-center text-gray-500">
          Alles einsortiert ✓<br />
          Einzelne Dateien hierher oder auf die Modulliste ziehen.
        </p>
      )}
      {dialog}
    </div>
  )
}
