import { useCallback, useEffect, useId, useMemo, useRef, useState, useSyncExternalStore, type ReactNode } from 'react'
import { forget, startAnswer, stopAnswer, unseen, useAnswers } from './answers'
import { api, byName, chatNoteText, copyText, descendants, effectiveShare, folderPaths, send, track, type ChatModel, type ChatRow, type Memory, type Message, type Notebook, type Source, type Switch, type Tree, type WebSearch } from './api'
import { CardEditor, fileOptions } from './Cards'
import { useDialog } from './Dialog'
import { draft, draftKey, openedChat, setDraft, setOpenedChat, useDraft } from './drafts'
import { Markdown } from './Markdown'
import { Icon } from './Icon'
import { Vivi } from './Onboarding'
import { button, field, PageHeader, primary, quiet } from './ui'

type Props = {
  tree: Tree
  name: string
  moduleId: number | null
  initialFileId: number | null
  openSource: (s: Source) => void
  onNoteCreated: (file: { id: number; name: string }) => void
  fastMode: boolean
  setFastMode: (on: boolean) => void
  shortAnswers: Switch
  web?: WebSearch
  onBusy: (busy: boolean) => void // während Antworten und Notiz-Dialogen fragt Vivi nicht nach Rückmeldung
  canRate: boolean // 👍/👎 nur mit Nutzungsstatistik, sonst käme die Bewertung nirgends an
  notebook?: Notebook
  modelLabels?: Record<string, string> // technischer Modellname → Anzeigename („Jura-Modell“, „Claude Sonnet“)
  fach?: string // Fachpaket des Moduls („Jura“): sucht zusätzlich mit Beispielfragen
  reloadTree?: () => void // nach einer Freigabe im Chat
  openConnections?: () => void // Einstellungen → Verbindungen
  openAll: () => void // Chat über alle Module zeigen
  memoryOn?: boolean // Erinnerungen an (FEL-189): Merken-Knopf und Hinweise
}

export function Chat({ tree, name, moduleId, initialFileId, openSource, onNoteCreated, fastMode, setFastMode, shortAnswers, web, onBusy, canRate, notebook, modelLabels, fach, reloadTree, openConnections, openAll, memoryOn = false }: Props) {
  const notebookId = notebook?.id ?? null
  const [chats, setChats] = useState<ChatRow[]>([])
  // Zurück im Chat: die Antwort, die inzwischen weiterlief, statt eines leeren „Neuer Chat“
  const [resumed] = useState(() => initialFileId === null ? unseen((a) => a.moduleId === moduleId && a.notebookId === notebookId) : undefined)
  const [chatId, setChatId] = useState<number | null>(() => resumed?.chatId ?? (initialFileId === null ? openedChat(moduleId, notebookId) : null))
  const [reopening, setReopening] = useState(!resumed && chatId !== null) // zuletzt offener Chat wird noch geladen
  const running = useAnswers()
  const answer = chatId === null ? undefined : running.get(chatId)
  const [loaded, setLoaded] = useState<Message[]>([])
  const messages = answer?.messages ?? loaded
  const [chatModels, setChatModels] = useState<ChatModel[]>([])
  const [modelsReady, setModelsReady] = useState(false) // dauert beim ersten Mal über eine Sekunde (Anmeldung der CLIs)
  const [chosenModel, setChosenModel] = useState<string | null>(resumed?.model ?? null)
  // Cloud-Modell gewählt, aber nicht verbunden bzw. im Bereich nicht freigegeben: Vivi fragt direkt hier (FEL-185)
  const [pending, setPending] = useState<{ model: ChatModel; kind: 'connect' | 'share' } | null>(null)
  const [shareIds, setShareIds] = useState<number[]>([])
  const inputKey = draftKey(chatId, moduleId, notebookId)
  const input = useDraft(inputKey)
  const setInput = (next: Parameters<typeof setDraft>[1]) => setDraft(inputKey, next)
  const [listOff, setListOff] = useState(() => localStorage.getItem('vivi-chatliste') === 'aus')
  // Schmales Fenster: Die Liste ist zu und legt sich auf Wunsch über das Gespräch, statt ihm den Platz zu nehmen
  const narrow = useSyncExternalStore(narrowWindow.subscribe, () => narrowWindow.query.matches)
  const [listOver, setListOver] = useState(false)
  const listHidden = narrow ? !listOver : listOff
  const setListHidden = narrow ? (hide: boolean) => setListOver(!hide) : setListOff
  const [chatQuery, setChatQuery] = useState('')
  useEffect(() => {
    localStorage.setItem('vivi-chatliste', listOff ? 'aus' : 'an')
  }, [listOff])
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key === '\\') {
        e.preventDefault()
        setListHidden(!listHidden)
      }
      if (e.key === 'Escape' && listOver) {
        setListOver(false)
        setTimeout(() => document.querySelector<HTMLElement>('[aria-label="Chatliste einblenden"]')?.focus())
      }
    }
    window.addEventListener('keydown', key)
    return () => window.removeEventListener('keydown', key)
  })
  // Aus dem Chat angehängte Dateien: liegen danach normal im Modul (bzw. Eingang/Notebook), der Chip zeigt, ob sie eingelesen sind
  const [attached, setAttached] = useState<number[]>([])
  const fileInput = useRef<HTMLInputElement>(null)
  const [mic, setMic] = useState<'idle' | 'rec' | 'busy'>('idle') // Frage einsprechen: aufnehmen, dann lokal mit Whisper abschreiben
  const recorder = useRef<MediaRecorder | null>(null)
  const leaving = useRef(false)
  useEffect(() => () => {
    leaving.current = true // Chat geschlossen: Mikrofon aus, nichts mehr abschreiben
    recorder.current?.stop()
  }, [])
  const [scope, setScope] = useState('') // '' = ganzes Modul bzw. alle Module
  const [selectedFiles, setSelectedFiles] = useState<number[] | null>(initialFileId === null ? null : [initialFileId])
  const [starting, setStarting] = useState(false)
  const busy = starting || Boolean(answer?.active) // nur dieser Chat; in anderen kann sie weiterarbeiten
  const [savingNote, setSavingNote] = useState(false)
  useEffect(() => {
    onBusy(busy || savingNote)
    return () => onBusy(false)
  }, [busy, savingNote, onBusy])
  const [heard, setHeard] = useState('') // wie die letzte Antwort hier endete, für Vorleseprogramme
  const waiting = useSeconds(answer?.since ?? null) // Sekunden bis zum ersten Wort
  const [error, setError] = useState<string | null>(null)
  const [cardFrom, setCardFrom] = useState<{ front: string; back: string; source?: Source } | null>(null)
  const { ask, dialog } = useDialog()
  const scroller = useRef<HTMLDivElement>(null)
  const atEnd = useRef(true) // nur dann neuem Text folgen, sonst liest sie weiter oben

  const paths = useMemo(() => folderPaths(tree.folders), [tree.folders])
  const moduleName = moduleId === null ? 'Alle Module' : paths.get(moduleId) ?? ''
  const folderOptions = tree.folders
    .filter((f) => f.id !== moduleId && moduleId !== null && paths.get(f.id)?.startsWith(`${moduleName} / `))
    .map((f) => ({ id: f.id, label: paths.get(f.id)!.slice(moduleName.length + 3) }))
    .sort((a, b) => a.label.localeCompare(b.label, 'de'))

  const loadChats = useCallback(
    () => api<ChatRow[]>('/chats').then((all) => setChats(all.filter((c) => notebookId === null
      ? c.module_id === moduleId && c.notebook_id === null : c.notebook_id === notebookId))),
    [moduleId, notebookId],
  )
  const writing = [...running.values()].filter((a) => a.active).length
  useEffect(() => {
    loadChats().catch((e) => setError(e.message)) // auch wenn irgendwo eine Antwort beginnt oder endet; Modulwechsel: App legt Chat per key neu an
  }, [loadChats, writing])
  useEffect(() => {
    atEnd.current = true // anderer Chat: beim Neuesten anfangen
  }, [chatId])
  useEffect(() => {
    if (atEnd.current) scroller.current?.scrollTo({ top: messages.length ? scroller.current.scrollHeight : 0 }) // leerer Chat: Begrüßung von oben
  }, [messages, chatId])

  useEffect(() => {
    setOpenedChat(moduleId, notebookId, chatId)
  }, [moduleId, notebookId, chatId])
  useEffect(() => {
    if (!reopening || chatId === null) return
    let alive = true
    api<ChatRow & { messages: Message[] }>(`/chats/${chatId}`).then((chat) => {
      if (!alive) return
      if (chat.module_id !== moduleId || chat.notebook_id !== notebookId) return setChatId(null) // Nummer eines gelöschten Chats neu vergeben
      setChosenModel(chat.model)
      setLoaded(chat.messages)
    }).catch(() => { if (alive) setChatId(null) }) // inzwischen gelöscht
      .finally(() => { if (alive) setReopening(false) })
    return () => { alive = false }
  }, [reopening, chatId, moduleId, notebookId])

  const modelsUrl = useMemo(() => {
    const params = new URLSearchParams()
    if (chatId !== null) params.set('chat_id', String(chatId))
    else if (notebookId !== null) params.set('notebook_id', String(notebookId))
    else {
      const folderId = scope ? Number(scope) : moduleId
      if (folderId !== null) params.set('folder_id', String(folderId))
      if (selectedFiles !== null) {
        params.set('files_only', 'true')
        for (const id of selectedFiles) params.append('file_ids', String(id))
      }
    }
    const qs = params.toString()
    return `/chat/models${qs ? `?${qs}` : ''}`
  }, [chatId, notebookId, moduleId, scope, selectedFiles])

  const loadModels = useCallback(() => {
    let alive = true
    api<ChatModel[]>(modelsUrl).then((list) => { if (alive) setChatModels(list) }).catch(() => {}).finally(() => { if (alive) setModelsReady(true) })
    return () => { alive = false }
  }, [modelsUrl])

  // Antwort zu Ende und hier zu sehen: erst übernehmen, dann vergessen (umgekehrt blitzte kurz der alte Stand auf)
  useEffect(() => {
    if (!answer || answer.active) return
    if (loaded !== answer.messages) return setLoaded(answer.messages)
    if (answer.unsaved) {
      const { question, error } = answer.unsaved
      setDraft(String(answer.chatId), (started) => [question, started].filter((t) => t.trim()).join('\n\n'))
      setError(error)
      loadModels() // z. B. Freigabe entzogen
    }
    setHeard(answer.unsaved ? (answer.unsaved.error ? '' : 'Angehalten. Deine Frage steht wieder im Eingabefeld.') // Fehler liest schon das rote Feld vor
      : answer.messages.at(-1)?.aborted != null ? 'Antwort abgebrochen.' : 'Antwort fertig.')
    forget(answer.chatId)
  }, [answer, loaded, loadModels])

  useEffect(() => {
    return loadModels() // Aufräumfunktion: verwirft veraltete Antworten beim Bereichswechsel
  }, [loadModels, tree, notebook])

  const activeModel = (chosenModel ? chatModels.find((m) => m.model === chosenModel) : undefined)
    ?? chatModels.find((m) => m.default)
    ?? chatModels.find((m) => m.allowed)
  const isCloud = Boolean(activeModel?.anbieter)
  const fast = fastMode && !isCloud // „Schnell“ gilt nur lokal und antwortet immer kurz
  const formatModel = (id: string) => modelLabels?.[id.replace(/:latest$/, '')] ?? chatModels.find((m) => m.model === id)?.label ?? id

  // Freigeben im Chat: der Bereich des Chats (Ordner, Modul, Modul des Notebooks); bei „Alle Module“ wählt sie Module
  const shareRoot = notebook ? notebook.module_id : scope ? Number(scope) : moduleId
  const shareFolders = tree.folders.filter((f) => f.id !== tree.inbox)
  const shareChoices = shareRoot !== null ? descendants(shareFolders, shareRoot) : shareFolders.filter((f) => f.parent_id === null)
  const provName = (m: ChatModel) => (m.anbieter_label ?? '').split(' (')[0]

  async function confirmShare() {
    if (!pending?.model.anbieter) return
    const prov = pending.model.anbieter
    const add = (f: (typeof shareFolders)[number]) => send('PATCH', `/folders/${f.id}`, { freigabe: [...new Set([...effectiveShare(shareFolders, f), prov])] })
    try {
      if (shareRoot !== null) {
        await add(shareFolders.find((f) => f.id === shareRoot)!)
        for (const d of shareChoices) {
          if (!shareIds.includes(d.id)) await send('PATCH', `/folders/${d.id}`, { freigabe: effectiveShare(shareFolders, d).filter((k) => k !== prov) })
          else if (d.freigabe !== null && !d.freigabe.includes(prov)) await send('PATCH', `/folders/${d.id}`, { freigabe: [...d.freigabe, prov] })
        }
      } else {
        for (const m of shareChoices.filter((f) => shareIds.includes(f.id))) await add(m)
      }
      setChosenModel(pending.model.model)
      setPending(null)
      reloadTree?.()
      loadModels()
    } catch (e) {
      setError((e as Error).message)
    }
  }

  function pickModel(next: string) {
    const picked = chatModels.find((m) => m.model === next)
    if (picked?.anbieter && !picked.allowed) {
      setPending({ model: picked, kind: picked.connected ? 'share' : 'connect' })
      // Vorauswahl: alle Unterordner außer Klausuren; bei „Alle Module“ erst einmal keins
      setShareIds(shareRoot !== null ? shareChoices.filter((f) => !/klausur/i.test(f.name)).map((f) => f.id) : [])
      return
    }
    setPending(null)
    setChosenModel(next)
    if (picked && !picked.anbieter) send('POST', '/warmup', { model: next }).catch(() => {})
  }

  async function openChat(id: number) {
    setError(null)
    const chat = await api<ChatRow & { messages: Message[] }>(`/chats/${id}`)
    setChatId(id)
    setChosenModel(chat.model)
    setLoaded(chat.messages)
    if (listOver) document.querySelector<HTMLElement>('[data-tour=composer] textarea')?.focus() // die Liste verschwindet mit dem angeklickten Chat
    setListOver(false)
  }

  async function removeChat(chat: ChatRow) {
    if ((await ask({ title: 'Chat löschen?', message: `„${chat.title}“ wird endgültig gelöscht.`, confirm: 'Löschen', danger: true })) === null) return
    await send('DELETE', `/chats/${chat.id}`)
    forget(chat.id)
    setDraft(String(chat.id), '')
    if (chat.id === chatId) newChat()
    loadChats()
  }

  function newChat() {
    setListOver(false)
    setChatId(null)
    setChosenModel(null)
    setLoaded([])
    setError(null)
    setScope('')
    setSelectedFiles(null)
  }

  async function attach(list: FileList | null) {
    if (!list?.length) return
    setError(null)
    try {
      const form = new FormData()
      let path = '/files'
      if (notebookId !== null) path = `/notebooks/${notebookId}/files` // wird Quelle des Notebooks
      else {
        form.append('folder_id', String(moduleId ?? (await send<{ id: number }>('POST', '/inbox')).id))
        if (moduleId !== null) form.append('sort', 'true') // Ordner im Modul nach Dateiart, wie beim Eingang
      }
      for (const f of Array.from(list)) form.append('files', f)
      const { ids } = await api<{ ids: number[] }>(path, { method: 'POST', body: form })
      const files = Array.from(list)
      track('files_added', { anzahl: files.length, endungen: files.map((f) => f.name.split('.').at(-1)!.toLowerCase()), mb: files.reduce((n, f) => n + f.size, 0) / 2 ** 20, ziel: 'chat' })
      setAttached((a) => [...new Set([...a, ...ids])])
      if (chatId === null && notebookId === null) {
        // Neuer Chat: nur in den angehängten Dateien suchen (wie „Nur ausgewählte Dateien verwenden“)
        setScope('')
        setSelectedFiles((sel) => [...new Set([...(sel ?? []), ...ids])])
      }
      reloadTree?.()
    } catch (e) {
      setError((e as Error).message)
    } finally {
      if (fileInput.current) fileInput.current.value = ''
    }
  }

  function detach(id: number) {
    setAttached((a) => a.filter((i) => i !== id))
    if (chatId === null) setSelectedFiles((sel) => (sel === null ? null : sel.filter((i) => i !== id)))
  }

  async function toggleMic() {
    if (recorder.current) return recorder.current.stop()
    setError(null)
    let stream: MediaStream
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true })
    } catch {
      return setError('Vivi darf das Mikrofon nicht benutzen. Erlaube es unter Systemeinstellungen → Datenschutz & Sicherheit → Mikrofon und versuche es noch einmal.')
    }
    const chunks: Blob[] = []
    const rec = new MediaRecorder(stream)
    recorder.current = rec
    rec.ondataavailable = (e) => chunks.push(e.data)
    rec.onstop = async () => {
      stream.getTracks().forEach((t) => t.stop())
      recorder.current = null
      if (leaving.current) return
      setMic('busy')
      try {
        const form = new FormData()
        form.append('audio', new Blob(chunks, { type: rec.mimeType }), 'frage')
        const { text } = await api<{ text: string }>('/transcribe', { method: 'POST', body: form })
        setInput((i) => (i.trim() ? `${i.trimEnd()} ${text}` : text))
      } catch (e) {
        setError((e as Error).message)
      } finally {
        setMic('idle')
      }
    }
    rec.start()
    setMic('rec')
  }

  async function saveNote(question: string, message: Message) {
    if (savingNote) return
    setSavingNote(true)
    setError(null)
    try {
      const modules = tree.folders
        .filter((f) => f.parent_id === null && f.id !== tree.inbox)
        .sort((a, b) => Number(b.id === moduleId) - Number(a.id === moduleId) || byName(a, b))
      if (!modules.length) throw new Error('Bitte zuerst ein Modul anlegen, in dem die Notiz gespeichert werden kann.')
      const target = notebookId !== null ? String(moduleId) : await ask({
        title: 'Notiz in welchem Modul speichern?',
        options: modules.map((m) => ({ value: String(m.id), label: m.name })),
        confirm: 'Weiter',
      })
      if (target === null) return
      const title = await ask({
        title: 'Wie soll die Notiz heißen?',
        input: `Chatnotiz ${new Date().toLocaleDateString('de-DE')}`,
        message: 'Frage, Antwort und Quellen werden als KI-generierte Notiz gespeichert. Danach kannst du sie prüfen und bearbeiten. Erst mit „Fertig“ liest Vivi sie ein.',
        confirm: 'Speichern und prüfen',
      })
      if (title === null) return
      const note = await send<{ id: number; name: string }>('POST', notebookId === null ? '/notes' : `/notebooks/${notebookId}/notes`, {
        folder_id: Number(target), title: title.trim(), text: chatNoteText(title.trim(), question, message),
      })
      onNoteCreated(note)
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setSavingNote(false)
    }
  }

  async function askVivi(question: string) {
    setStarting(true)
    setError(null)
    const model = activeModel?.model
    try {
      let id = chatId
      if (id === null) {
        const created = await send<ChatRow>('POST', '/chats', notebookId === null
          ? { folder_id: scope ? Number(scope) : moduleId, file_ids: selectedFiles } : { notebook_id: notebookId })
        id = created.id
        setDraft(String(id), draft(inputKey)) // inzwischen Weitergetipptes kommt mit
        setInput('')
        setChatId(id)
        setChats((all) => [created, ...all])
      }
      if (model) setChosenModel(model)
      atEnd.current = true
      startAnswer({ chatId: id, moduleId, notebookId, model }, messages, question)
    } catch (e) {
      setInput(question)
      setError((e as Error).message)
    } finally {
      setStarting(false)
    }
  }

  /** „Nichts gefunden“ in einem Teil: dieselbe Frage in einem neuen Chat über alle Module. */
  async function askEverywhere(question: string) {
    setError(null)
    try {
      const { id } = await send<ChatRow>('POST', '/chats', { folder_id: null, file_ids: null })
      startAnswer({ chatId: id, moduleId: null, notebookId: null, model: activeModel?.model }, [], question)
      if (moduleId === null && notebookId === null) {
        setLoaded([])
        setChatId(id)
      } else openAll() // die neue Ansicht zeigt die laufende Antwort von selbst (unseen)
    } catch (e) {
      setError((e as Error).message)
    }
  }

  function submit() {
    if (!canSend) return // auch per Enter: nicht, solange eine angehängte Datei noch eingelesen wird
    setInput('')
    setAttached([])
    askVivi(input.trim())
  }

  const current = chats.find((c) => c.id === chatId)
  const fileById = new Map(tree.files.map((f) => [f.id, f]))
  const reading = attached.some((id) => ['pending', 'processing'].includes(fileById.get(id)?.status ?? ''))
  const canSend = !busy && !(reopening && chatId !== null) && !reading && input.trim() !== '' && !(chatId === null && selectedFiles?.length === 0)
  const options = fileOptions(tree, current ? current.folder_id ?? current.module_id : scope ? Number(scope) : moduleId)
  const availableFiles = new Set(options.map((o) => Number(o.value)))
  const fileNames = new Map(tree.files.map((f) => [f.id, `${paths.get(f.folder_id)} / ${f.name}`]))
  const scopeLabel = current
    ? current.folder_id
      ? `Ordner ${paths.get(current.folder_id)}`
      : moduleName
    : null
  // Gibt es außerhalb dessen, was dieser Chat durchsucht, noch etwas?
  const partial = notebookId !== null || Boolean(current && (current.file_ids !== null || current.folder_id !== null
    || (current.module_id !== null && tree.folders.filter((f) => f.parent_id === null).length > 1)))
  const isCloudModel = (id: string) => Boolean(chatModels.find((m) => m.model === id)?.anbieter) || /^(claude|gemini|chatgpt)\//.test(id)
  // Erst mit dem ersten Wort bekommt ein neuer Chat seinen Namen; bis dahin steht hier schon die Frage
  const titleOf = (c: ChatRow) => (c.title === 'Neuer Chat' && running.get(c.id)?.messages.at(-2)?.content) || c.title
  const title = current ? titleOf(current) : 'Neuer Chat'
  const q = chatQuery.trim().toLocaleLowerCase('de')
  const shownChats = q ? chats.filter((c) => titleOf(c).toLocaleLowerCase('de').includes(q)) : chats

  return (
    <div className="flex h-full min-h-0 flex-col">
      {notebookId === null && (
        <PageHeader title={title}>
          {fach && <span className="tag text-gray-700" title="Sucht zusätzlich mit dem Fachpaket (Gesetze und Beispielfragen)">Fach: {fach}</span>}
          {web?.on || current ? (
            <span className="text-sm text-gray-600">{web?.on ? WEB_SCOPE : `Sucht in: ${current!.file_ids === null ? scopeLabel : `${current!.file_ids.length} ausgewählten ${current!.file_ids.length === 1 ? 'Datei' : 'Dateien'}`}`}</span>
          ) : (
            <label className="flex min-w-0 items-center gap-2 text-sm whitespace-nowrap text-gray-600">
              Suchen in
              <select value={scope} disabled={busy} onChange={(e) => {
                setScope(e.target.value)
                setSelectedFiles(null)
              }} className={`${field} min-w-0 max-w-60 flex-1 text-ellipsis`}>
                <option value="">{moduleId === null ? 'allen Modulen' : `ganz „${moduleName}“`}</option>
                {folderOptions.map((f) => (
                  <option key={f.id} value={f.id}>
                    {f.label}
                  </option>
                ))}
              </select>
            </label>
          )}
          <button onClick={newChat} aria-label="Neuer Chat" title="Neuer Chat" className={iconButton}><Icon name="compose" /></button>
          <button onClick={() => setListHidden(!listHidden)} aria-label={listHidden ? 'Chatliste einblenden' : 'Chatliste ausblenden'}
            title={`Chatliste ${listHidden ? 'einblenden' : 'ausblenden'} (⌘\\)`} className={iconButton}><Icon name="sidebar" /></button>
        </PageHeader>
      )}
      <div className="relative flex min-h-0 flex-1 gap-6">
      {notebookId === null && !listHidden && <aside className={`flex w-72 shrink-0 flex-col ${narrow ? 'absolute inset-y-0 left-0 z-10 rounded-lg border border-gray-300 bg-gray-50 p-2 shadow-xl' : ''}`}>
        <label className="mb-2 flex items-center gap-2 rounded-sm px-2 py-1.5 text-gray-500 focus-within:bg-white focus-within:outline-2 focus-within:outline-blue-600">
            <Icon name="search" scale={1.5} />
            <input value={chatQuery} onChange={(e) => setChatQuery(e.target.value)} placeholder="Chats durchsuchen" aria-label="Chats durchsuchen"
              className="min-w-0 flex-1 bg-transparent text-sm text-gray-900 outline-none" />
        </label>
        <nav aria-label="Chats" className="min-h-0 flex-1 overflow-auto">
          {chats.length === 0 && <p className="px-3 text-sm text-gray-500">Noch keine Chats in „{moduleName}“.</p>}
          {chats.length > 0 && shownChats.length === 0 && <p className="px-3 text-sm text-gray-500">Kein Chat passt zu „{chatQuery.trim()}“.</p>}
          {shownChats.map((c, i) => {
            const at = c.last_at ?? c.created_at
            const group = whenGroup(at)
            const model = c.last_model ?? c.model
            const answering = Boolean(running.get(c.id)?.active)
            const moduleLabel = c.module_id === null ? 'Alle Module' : paths.get(c.module_id) ?? ''
            const area = c.file_ids !== null ? `${c.file_ids.length} ${c.file_ids.length === 1 ? 'Datei' : 'Dateien'}`
              : c.folder_id !== null ? `Ordner ${tree.folders.find((f) => f.id === c.folder_id)?.name ?? ''}`
              : c.module_id !== null ? 'Ganzes Modul' : 'Alle Module'
            return (
              <div key={c.id}>
                {(i === 0 || whenGroup(shownChats[i - 1].last_at ?? shownChats[i - 1].created_at) !== group) && (
                  <p className="smallcaps mx-3 mb-1 mt-3 text-gray-500 first:mt-0">{group}</p>
                )}
                <div className={`group relative mb-0.5 rounded-md ${c.id === chatId ? 'bg-white shadow-sm' : 'hover:bg-gray-100'}`}>
                  <button onClick={() => openChat(c.id).catch((e) => setError(e.message))} aria-current={c.id === chatId}
                    className="block w-full px-3 py-2.5 text-left">
                    <span className="flex items-center gap-2 text-[13px] text-gray-500">
                      <span className={`grid h-5 w-5 shrink-0 place-items-center rounded-sm font-mono text-[11px] font-semibold ${BADGES[(c.module_id ?? 0) % BADGES.length]}`}>
                        {initials(moduleLabel)}
                      </span>
                      <span className="min-w-0 truncate">{moduleLabel}</span>
                      {answering ? <span className="ml-auto shrink-0 text-blue-700">schreibt …</span>
                        : <span className="ml-auto shrink-0 tabular-nums group-hover:invisible">{ago(at)}</span>}
                    </span>
                    <span title={titleOf(c)} className="my-1 block truncate font-medium">{titleOf(c)}</span>
                    <span className="flex items-center gap-2 text-xs text-gray-500">
                      <span className="min-w-0 truncate">{area}</span>
                      {model && <span className="ml-auto flex shrink-0 items-center gap-1.5"><ModelDot cloud={isCloudModel(model)} />{formatModel(model)}</span>}
                    </span>
                  </button>
                  {!answering && <button onClick={() => removeChat(c)} aria-label={`Chat „${c.title}“ löschen`}
                    className="absolute right-1.5 top-1.5 grid size-7 place-items-center rounded-sm text-gray-500 opacity-0 hover:text-red-700 group-hover:opacity-100 focus:opacity-100">
                    <Icon name="close" scale={1.5} />
                  </button>}
                </div>
              </div>
            )
          })}
        </nav>
      </aside>}

      <section onMouseDown={() => setListOver(false)} className="flex min-w-0 flex-1 flex-col rounded-lg border border-gray-200 bg-white">
        {notebookId !== null && (
          <header className="flex flex-wrap items-center gap-3 border-b border-gray-200 px-5 py-3">
            <h2 className="sr-only">{title}</h2>
            <select aria-label="Notebook-Chat auswählen" value={chatId ?? ''}
              onChange={(e) => e.target.value ? openChat(Number(e.target.value)).catch((e) => setError(e.message)) : newChat()}
              className={`${field} min-w-0 flex-1 text-ellipsis text-sm font-medium`}>
              <option value="">Neuer Chat</option>
              {chats.map((c) => <option key={c.id} value={c.id}>{titleOf(c)}{running.get(c.id)?.active ? ' (schreibt …)' : ''}</option>)}
            </select>
            <button onClick={newChat} aria-label="Neuer Chat" title="Neuer Chat" className={iconButton}><Icon name="compose" /></button>
            {current && <button disabled={busy} onClick={() => removeChat(current).catch((e) => setError(e.message))} className="py-1 text-sm text-gray-600 underline">Chat löschen</button>}
            {web?.on && <span className="text-sm text-gray-500">{WEB_SCOPE}</span>}
          </header>
        )}

        {notebookId === null && chatId === null && (
          <div className="border-b border-gray-200 px-5 py-3 text-sm">
            <label className="flex items-center gap-2">
              <input type="checkbox" disabled={busy} checked={selectedFiles !== null} onChange={(e) => setSelectedFiles(e.target.checked ? [] : null)} />
              Nur ausgewählte Dateien verwenden
            </label>
            {selectedFiles !== null && (
              <fieldset disabled={busy} className="mt-2">
                <legend className="mb-1 text-gray-600">Wähle mindestens eine eingelesene Datei. Die Auswahl gilt für diesen Chat.</legend>
                <div className="max-h-40 space-y-1 overflow-auto">
                  {options.map((o) => {
                    const id = Number(o.value)
                    return (
                      <label key={id} className="flex items-start gap-2 py-1">
                        <input type="checkbox" className="mt-0.5" checked={selectedFiles.includes(id)} onChange={(e) => setSelectedFiles(e.target.checked ? [...selectedFiles, id] : selectedFiles.filter((i) => i !== id))} />
                        {fileNames.get(id)}
                      </label>
                    )
                  })}
                </div>
                {options.length === 0 && <p className="text-gray-500">Hier gibt es noch keine eingelesenen Dateien.</p>}
              </fieldset>
            )}
          </div>
        )}
        {notebookId === null && current && current.file_ids !== null && (
          <div className="border-b border-gray-200 px-5 py-3 text-sm text-gray-600">
            <details>
              <summary className="cursor-pointer py-0.5">Ausgewählte Dateien ansehen</summary>
              <ul className="mt-1 max-h-32 overflow-auto">
                {current.file_ids.map((id) => <li key={id}>{fileNames.get(id) ?? 'Gelöschte Datei'}{!availableFiles.has(id) && ' (hier nicht durchsuchbar)'}</li>)}
              </ul>
            </details>
            {!current.file_ids.some((id) => availableFiles.has(id)) && <p>Keine ausgewählte Datei ist hier mehr durchsuchbar. Bitte starte einen neuen Chat mit einer anderen Auswahl.</p>}
          </div>
        )}

        <div ref={scroller} onScroll={(e) => {
          const box = e.currentTarget
          atEnd.current = box.scrollHeight - box.scrollTop - box.clientHeight < 32
        }} className="min-h-0 flex-1 overflow-auto px-5 py-6">
          <div className="mx-auto max-w-3xl space-y-6">
          {messages.length === 0 && !(reopening && chatId !== null) && (
            <div className="mx-auto mt-12 max-w-md text-center text-gray-600">
              <Vivi mood="idle" className="mx-auto mb-3 h-32" />
              <p className="mb-2 text-lg">{name ? `Hallo ${name}! ` : ''}{web?.on ? 'Frag mich etwas, ich suche im Internet.' : 'Frag mich etwas zu deinen Unterlagen.'}</p>
              <p>Zum Beispiel: „Was ist Objektpermanenz?“ Jede Antwort nennt ihre Quellen. Ein Klick darauf öffnet {web?.on ? 'die Seite im Browser' : 'die Datei an dieser Stelle'}.</p>
            </div>
          )}
          {messages.map((m, i) =>
            m.role === 'user' ? (
              <div key={i} className="group ml-auto flex max-w-[80%] flex-col items-end">
                <div className="whitespace-pre-wrap rounded-lg bg-blue-600 px-4 py-2.5 text-white">{m.content}</div>
                {memoryOn && <RememberButton text={m.content} chatId={chatId} />}
              </div>
            ) : (
              <Answer
                key={i}
                message={m}
                onWebSearch={web && !web.on ? () => web.set(true) : undefined}
                onEverywhere={partial && !busy ? () => askEverywhere(messages[i - 1]?.content ?? '') : undefined}
                modelName={m.model ? formatModel(m.model) : undefined}
                canRate={canRate}
                onSource={openSource}
                onRetry={!busy && i === messages.length - 1 ? () => askVivi(messages[i - 1]?.content ?? '') : undefined}
                savingNote={savingNote}
                onSaveNote={m.id != null && m.aborted == null && !(busy && i === messages.length - 1)
                  ? () => saveNote(messages[i - 1]?.content ?? '', m) : undefined}
                onSaveCard={
                  busy && i === messages.length - 1
                    ? undefined
                    : () =>
                        setCardFrom({
                          front: messages[i - 1]?.content ?? '',
                          back: m.content.replace(/\s*\[\d+\]/g, '').trim(),
                          source: m.sources?.find((s) => m.content.includes(`[${s.n}]`)) ?? m.sources?.[0],
                        })
                }
              />
            ),
          )}
          {waiting !== null && (
            <div className="flex items-start gap-3 text-gray-600">
              <Vivi mood="think" className="h-16 shrink-0" />
              <p>
                <span className="animate-pulse">
                  {messages.at(-1)?.sources ? 'Vivi schreibt deine Antwort' : web?.on ? 'Vivi sucht im Internet' : 'Vivi sucht in deinen Unterlagen'} …
                </span>{' '}
                <span className="tabular-nums">{waiting} s</span>
                {waiting >= 20 && (
                  <span className="block text-sm">
                    {isCloud ? 'Lies ruhig schon in den Stellen oben.' : (
                      <>
                        Auf älteren Laptops kann die erste Antwort eine Minute dauern. Lies ruhig schon in den Stellen oben.
                        {!fastMode && ' Mit „Schnell“ am Eingabefeld geht es schneller.'}
                      </>
                    )}
                  </span>
                )}
              </p>
            </div>
          )}
          </div>
        </div>

        {/* Vorlesen: nur Anfang und Ende, nicht jedes Wort */}
        <p role="status" className="sr-only">
          {busy ? 'Vivi arbeitet an der Antwort.' : heard}
        </p>
        {memoryOn && <MemoryNotes refresh={messages.length + (busy ? 0 : 1)} />}
        {error && (
          <div role="alert" className="mx-5 mb-3 rounded-md border border-red-200 bg-red-50 px-4 py-3 text-red-800">
            {error}
          </div>
        )}
        <form
          data-tour="composer"
          className="px-5 pb-4 pt-2"
          onSubmit={(e) => {
            e.preventDefault()
            submit()
          }}
        >
          <div className={`mx-auto max-w-3xl rounded-2xl border bg-white focus-within:border-blue-600 ${web?.on ? 'border-blue-300' : 'border-gray-300'}`}>
            {attached.length > 0 && (
              <div className="flex flex-wrap gap-1.5 px-3 pt-2.5">
                {attached.map((id) => {
                  const f = fileById.get(id)
                  const state = !f ? 'gelöscht' : f.status === 'done' ? 'eingelesen' : f.status === 'error' ? 'Fehler' : f.status === 'unsupported' ? 'nicht lesbar' : 'wird eingelesen …'
                  return (
                    <span key={id} title={f ? `Liegt in ${paths.get(f.folder_id)}` : undefined} className="flex items-center gap-1.5 rounded-sm border border-gray-200 py-0.5 pl-2 pr-1 text-sm">
                      <Icon name="file" scale={1} />
                      {f?.name ?? 'Datei'}
                      <span className={f?.status === 'error' ? 'text-red-700' : 'text-gray-500'}>{state}</span>
                      <button type="button" onClick={() => detach(id)} aria-label={`${f?.name ?? 'Datei'} nicht mehr anhängen`} className="p-1 text-gray-500 hover:text-ink">
                        <Icon name="close" scale={1} />
                      </button>
                    </span>
                  )
                })}
              </div>
            )}
            <textarea
              value={input}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !e.shiftKey) {
                  e.preventDefault()
                  submit()
                }
              }}
              rows={2}
              aria-label="Frage"
              placeholder={web?.on ? 'Frag Vivi, sie sucht im Internet …' : 'Frag Vivi zu deinen Unterlagen …'}
              className="block max-h-48 w-full resize-none bg-transparent px-4 pb-1 pt-3 outline-none"
            />
            <div className="flex flex-wrap items-center gap-1.5 px-2 pb-2">
              <input ref={fileInput} type="file" multiple tabIndex={-1} className="sr-only" onChange={(e) => attach(e.target.files)} />
              <button type="button" disabled={busy} onClick={() => fileInput.current?.click()} aria-label="Dokument hinzufügen"
                title={notebookId !== null ? 'Dokument als Quelle hinzufügen' : moduleId !== null ? `Dokument zu „${moduleName}“ hinzufügen` : 'Dokument in den Eingang legen'}
                className={iconButton}>
                <Icon name="clip" />
              </button>
              {web && (
                <button type="button" aria-pressed={web.on} onClick={() => web.set(!web.on)} className={chip(web.on)}
                  title="Sucht bei Exa im Internet statt in deinen Unterlagen. Dafür geht deine Frage an Exa (USA); deine Dateien bleiben hier.">
                  <Icon name="globe" scale={1} />Internet
                </button>
              )}
              {!isCloud && (
                <button type="button" aria-pressed={fastMode} onClick={() => setFastMode(!fastMode)} className={chip(fastMode)}
                  title="3 statt 5 Stellen und knappe Antworten: auf älteren Laptops spürbar schneller">
                  <Icon name="bolt" scale={1} />Schnell
                </button>
              )}
              <button type="button" aria-pressed={shortAnswers.on || fast} disabled={fast} onClick={() => shortAnswers.set(!shortAnswers.on)}
                className={`${chip(shortAnswers.on || fast)} disabled:opacity-60`}
                title={fast ? '„Schnell“ antwortet immer kurz' : 'Kernaussage und höchstens vier weitere Sätze, bei gleich vielen Stellen'}>
                <Icon name="lines" scale={1} />Kurz
              </button>
              <div className="ml-auto flex items-center gap-1.5">
                <ModelPicker models={chatModels} loading={!modelsReady} active={activeModel} disabled={busy} onPick={pickModel} />
                <button type="button" onClick={toggleMic} disabled={mic === 'busy'} aria-pressed={mic === 'rec'}
                  aria-label={mic === 'rec' ? 'Aufnahme beenden' : 'Frage einsprechen'} title="Frage einsprechen (wird auf deinem Laptop abgeschrieben)"
                  className={`${iconButton} ${mic === 'rec' ? 'animate-pulse bg-red-50 text-red-800' : ''}`}>
                  <Icon name="mic" />
                </button>
                <button type={answer?.active ? 'button' : 'submit'} disabled={answer?.active ? answer.stopping : !canSend}
                  // detail > 1 = zweiter Klick eines Doppelklicks auf „Senden“: nicht gleich wieder stoppen
                  onClick={answer?.active ? (e) => { if (e.detail < 2) stopAnswer(answer.chatId).catch((err) => setError(err.message)) } : undefined}
                  aria-label={answer?.active ? 'Antwort stoppen' : 'Senden'} title={answer?.active ? 'Antwort stoppen' : reading ? 'Warte, bis die Datei eingelesen ist' : undefined}
                  className="grid h-9 w-9 shrink-0 place-items-center rounded-full bg-blue-600 text-white hover:bg-blue-700 disabled:bg-gray-200 disabled:text-gray-400">
                  <Icon name={answer?.active ? 'stop' : 'arrowUp'} />
                </button>
              </div>
            </div>
          </div>
          {(mic !== 'idle' || (isCloud && (activeModel?.coverage?.hint || activeModel?.anbieter_label))) && (
            <div role="status" className="mx-auto mt-1.5 flex max-w-3xl flex-wrap gap-x-3 px-2 text-xs text-gray-600">
              {mic === 'rec' && <span className="text-red-800">Vivi hört zu … Zum Beenden noch einmal aufs Mikrofon.</span>}
              {mic === 'busy' && <span className="animate-pulse">Vivi schreibt deine Frage ab …</span>}
              {isCloud && !web?.on && activeModel?.coverage?.hint ? (
                <span className="ml-auto rounded-sm border border-amber-300 bg-amber-50 px-2 py-0.5 text-amber-900">{activeModel.coverage.hint}</span>
              ) : isCloud && activeModel?.anbieter_label ? (
                <span className="ml-auto text-gray-500">{activeModel.anbieter_label}</span>
              ) : null}
            </div>
          )}
          {pending && (
            <div role="group" aria-label="Cloud-Modell freigeben" onKeyDown={(e) => { if (e.key === 'Escape') setPending(null) }} className="mt-2 rounded-md bg-blue-50 p-3 text-sm">
              {pending.kind === 'connect' ? (
                <div className="flex flex-wrap items-center gap-3">
                  <span>{provName(pending.model)} ist noch nicht verbunden.</span>
                  {openConnections && <button type="button" className={primary} onClick={openConnections}>Verbinden</button>}
                  <button autoFocus type="button" className={quiet} onClick={() => setPending(null)}>Abbrechen</button>
                </div>
              ) : (
                <>
                  <p className="font-medium">
                    {shareRoot !== null
                      ? `„${shareFolders.find((f) => f.id === shareRoot)?.name}“ für ${provName(pending.model)} freigeben?`
                      : `Welche Module darf ${provName(pending.model)} sehen?`}
                  </p>
                  {shareChoices.length > 0 && (
                    <div className="my-2 space-y-1">
                      {shareChoices.map((f) => (
                        <label key={f.id} className="flex items-center gap-2">
                          <input type="checkbox" checked={shareIds.includes(f.id)}
                            onChange={(e) => setShareIds(e.target.checked ? [...shareIds, f.id] : shareIds.filter((id) => id !== f.id))} />
                          {f.name}
                        </label>
                      ))}
                    </div>
                  )}
                  <p className="mb-2 text-gray-600">Sendet bei Fragen hier passende Ausschnitte (mit Dateinamen) und deine Frage.</p>
                  <div className="flex gap-2">
                    <button autoFocus type="button" className={quiet} onClick={() => setPending(null)}>Abbrechen</button>
                    <button type="button" disabled={shareRoot === null && shareIds.length === 0} onClick={confirmShare}
                      className={primary}>
                      Freigeben
                    </button>
                  </div>
                </>
              )}
            </div>
          )}
        </form>
      </section>
      </div>
      {cardFrom && (
        <CardEditor
          title="Als Karteikarte speichern"
          initial={cardFrom}
          onClose={() => setCardFrom(null)}
          onSave={(c) =>
            send('POST', '/cards', { ...c, module_id: moduleId, file_id: cardFrom.source?.file_id, page: cardFrom.source?.page }).then(() => {})
          }
        />
      )}
      {dialog}
    </div>
  )
}

const narrowWindow = {
  query: matchMedia('(max-width: 999px)'),
  subscribe: (f: () => void) => {
    narrowWindow.query.addEventListener('change', f)
    return () => narrowWindow.query.removeEventListener('change', f)
  },
}

/** Sekunden seit einem Zeitpunkt, jede Sekunde neu; null = nichts zu zählen. */
function useSeconds(since: number | null) {
  const [now, setNow] = useState(Date.now)
  useEffect(() => {
    if (since === null) return
    const tick = () => setNow(Date.now())
    tick()
    const timer = setInterval(tick, 1000)
    return () => clearInterval(timer)
  }, [since])
  return since === null ? null : Math.max(0, Math.round((now - since) / 1000))
}

const BADGES = ['bg-blue-50 text-blue-700', 'bg-green-50 text-green-700', 'bg-amber-50 text-amber-900', 'bg-gray-100 text-gray-700']
const initials = (name: string) => {
  const words = name.split(/\s+/).filter(Boolean)
  return (words.length > 1 ? words[0][0] + words[1][0] : name.slice(0, 2)).toUpperCase()
}
const sinceMs = (utc: string) => Date.now() - Date.parse(utc.replace(' ', 'T') + (utc.endsWith('Z') ? '' : 'Z')) // SQLite: UTC ohne Zone

function ago(utc: string) {
  const min = Math.round(sinceMs(utc) / 60000)
  if (min < 1) return 'jetzt'
  if (min < 60) return `${min} Min.`
  const h = Math.round(min / 60)
  if (h < 24) return `${h} Std.`
  const d = Math.round(h / 24)
  return d < 14 ? `${d} T.` : d < 60 ? `${Math.round(d / 7)} Wo.` : `${Math.round(d / 30)} Mon.`
}

function whenGroup(utc: string) {
  const at = new Date(Date.now() - sinceMs(utc))
  if (at.toDateString() === new Date().toDateString()) return 'Heute'
  return sinceMs(utc) < 7 * 86_400_000 ? 'Diese Woche' : 'Älter'
}

const ModelDot = ({ cloud }: { cloud: boolean }) => <span aria-hidden className={`h-2 w-2 shrink-0 rounded-[2px] ${cloud ? 'bg-amber-600' : 'bg-mint'}`} />

/** Modellwahl am Eingabefeld: aufklappendes Fenster mit Suche, Modelle mit eigenem Namen zuerst, dann je Cloud-Anbieter,
 *  zuletzt alle anderen lokalen. Der Fokus bleibt im Suchfeld, Pfeiltasten wandern durch die Liste, Enter wählt. */
function ModelPicker({ models, loading, active, disabled, onPick }: { models: ChatModel[]; loading: boolean; active?: ChatModel; disabled: boolean; onPick: (model: string) => void }) {
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const [at, setAt] = useState(0)
  const id = useId()
  const box = useRef<HTMLDivElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  useEffect(() => {
    if (!open) return
    const outside = (e: MouseEvent) => {
      if (!box.current?.contains(e.target as Node)) setOpen(false)
    }
    document.addEventListener('mousedown', outside)
    return () => document.removeEventListener('mousedown', outside)
  }, [open])
  useEffect(() => {
    if (open) document.getElementById(`${id}-${at}`)?.scrollIntoView({ block: 'nearest' })
  }, [open, at, id])

  const q = query.trim().toLocaleLowerCase('de')
  const matches = (m: ChatModel) => !q || `${m.label} ${m.model}`.toLocaleLowerCase('de').includes(q)
  const groups = new Map<string, ChatModel[]>([['Lokal', []]])
  for (const m of models.filter(matches)) {
    // Gruppe nach Modellfamilie („Claude Sonnet“ → „Claude“), so wie die Modelle im Chat heißen
    const key = m.anbieter ? m.label.split(' ')[0] : m.label !== m.model ? 'Lokal' : 'Weitere'
    groups.set(key, [...(groups.get(key) ?? []), m])
  }
  const rest = groups.get('Weitere')
  if (rest && groups.delete('Weitere')) groups.set('Weitere', rest)
  const shown = [...groups.values()].flat()

  function close() {
    setOpen(false)
    trigger.current?.focus()
  }
  function pick(m: ChatModel) {
    close()
    onPick(m.model)
  }
  function onKeyDown(e: React.KeyboardEvent) {
    const next = { ArrowDown: (at + 1) % shown.length, ArrowUp: (at - 1 + shown.length) % shown.length }[e.key]
    if (next !== undefined) setAt(next || 0)
    else if (e.key === 'Enter') { if (shown[at]) pick(shown[at]) }
    else if (e.key === 'Escape' || e.key === 'Tab') close()
    else return
    e.preventDefault()
  }
  const tag = (m: ChatModel) => !m.connected ? 'verbinden' : !m.allowed ? 'nicht freigegeben'
    : m.coverage?.partial ? `${m.coverage.shared} von ${m.coverage.total} ${m.coverage.unit}` : null

  return (
    <div ref={box} data-tour="model-picker" className="relative">
      <button ref={trigger} type="button" disabled={disabled || models.length === 0} aria-haspopup="listbox" aria-expanded={open} aria-label={`Modell: ${active?.label ?? 'keins'}`}
        onClick={() => {
          setOpen(!open)
          setQuery('')
          setAt(Math.max(0, shown.findIndex((m) => m.model === active?.model)))
        }}
        className={`flex h-9 items-center gap-1.5 rounded-full px-3 text-[13px] font-medium text-gray-700 hover:bg-gray-100 disabled:opacity-50 ${open ? 'bg-gray-100' : ''}`}>
        {active && <ModelDot cloud={Boolean(active.anbieter)} />}
        {loading && !active
          ? <span aria-hidden className="h-3 w-24 animate-pulse rounded-sm bg-gray-200" />
          : <span className="max-w-44 truncate">{active?.label ?? (models.length ? 'Modell wählen' : 'Kein Modell')}</span>}
        <Icon name="chevronDown" scale={1} />
      </button>
      {open && (
        <div className="absolute bottom-full right-0 z-20 mb-2 w-80 overflow-hidden rounded-lg border border-gray-200 bg-white shadow-xl">
          <label className="flex items-center gap-2 border-b border-gray-200 px-3 py-2.5 text-gray-500">
            <Icon name="search" scale={1.5} />
            <input autoFocus value={query} onChange={(e) => { setQuery(e.target.value); setAt(0) }} onKeyDown={onKeyDown} placeholder="Modell suchen …" aria-label="Modell suchen"
              role="combobox" aria-expanded aria-controls={id} aria-activedescendant={shown[at] && `${id}-${at}`}
              className="min-w-0 flex-1 bg-transparent text-sm text-gray-900 outline-none" />
          </label>
          <div role="listbox" id={id} aria-label="Modell" className="max-h-[min(30rem,65vh)] overflow-auto">
            {[...groups].filter(([, items]) => items.length > 0).map(([label, items]) => (
              <div key={label} role="group" aria-label={label} className="border-b border-dotted border-gray-200 p-1.5 last:border-0">
                <p aria-hidden className="smallcaps px-2 pb-1 pt-1.5 text-gray-500">{label}</p>
                {items.map((m) => {
                  const on = m.model === active?.model
                  const index = shown.indexOf(m)
                  return (
                    <button key={m.model} id={`${id}-${index}`} type="button" tabIndex={-1} role="option" aria-selected={on}
                      onClick={() => pick(m)} onMouseMove={() => setAt(index)}
                      className={`flex w-full items-center gap-2.5 rounded-sm px-2 py-2 text-left ${index === at ? 'bg-blue-50' : ''}`}>
                      <ModelDot cloud={Boolean(m.anbieter)} />
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-sm">{m.label}</span>
                        {!m.anbieter && m.label !== m.model && <span className="block truncate text-xs text-gray-500">{m.model}</span>}
                      </span>
                      {tag(m) && <span className="tag text-gray-500">{tag(m)}</span>}
                      <Icon name="check" scale={1.5} className={on ? 'text-blue-600' : 'invisible'} />
                    </button>
                  )
                })}
              </div>
            ))}
            {models.every((m) => !matches(m)) && <p className="px-3 py-3 text-sm text-gray-500">Kein Modell passt zu „{query.trim()}“.</p>}
          </div>
        </div>
      )}
    </div>
  )
}

/** „Merken“ an ihrer eigenen Nachricht: legt sie unverändert als Erinnerung an. */
function RememberButton({ text, chatId }: { text: string; chatId: number | null }) {
  const [state, setState] = useState<'idle' | 'saved' | 'error'>('idle')
  return (
    <button type="button" disabled={state === 'saved'}
      onClick={() => send('POST', '/memories', { text: text.slice(0, 300), chat_id: chatId }).then(() => setState('saved'), () => setState('error'))}
      className={`mt-1 py-1 text-xs text-gray-600 hover:text-blue-700 ${state === 'idle' ? 'opacity-0 focus:opacity-100 group-hover:opacity-100' : ''}`}>
      {state === 'saved' ? 'Gemerkt' : state === 'error' ? 'Ging nicht, nochmal?' : 'Merken'}
    </button>
  )
}

/** Hinweis, wenn Vivi sich selbst etwas gemerkt (oder vergessen) hat: bestätigen oder rückgängig machen (FEL-192).
 *  Gemerkt wird im Hintergrund etwas nach der Antwort; deshalb schaut der Hinweis eine Weile regelmäßig nach. */
function MemoryNotes({ refresh }: { refresh: number }) {
  const [notes, setNotes] = useState<Memory[]>([])
  useEffect(() => {
    let alive = true
    let rounds = 0
    const load = () => api<Memory[]>('/memories/neu').then((n) => { if (alive) setNotes(n) }).catch(() => {})
    load()
    const timer = setInterval(() => { if (++rounds > 30) clearInterval(timer); else load() }, 10_000) // ~5 min nach der letzten Antwort
    return () => { alive = false; clearInterval(timer) }
  }, [refresh])
  const done = (id: number, action: Promise<unknown>) => action.finally(() => setNotes((n) => n.filter((m) => m.id !== id)))
  if (!notes.length) return null
  return (
    <div role="status" className="mx-5 mb-2 space-y-1.5">
      {notes.map((m) => (
        <div key={m.id} className="flex flex-wrap items-center gap-2 rounded-md bg-blue-50 px-3 py-2 text-sm">
          <span className="flex-1">
            {m.status === 'vorschlag' ? 'Soll ich mir merken' : m.status === 'archiviert' ? 'Vivi hat vergessen' : 'Vivi hat sich gemerkt'}: „{m.text}“
          </span>
          {m.status === 'vorschlag' ? (
            <>
              <button className={primary} onClick={() => done(m.id, send('PATCH', `/memories/${m.id}`, { status: 'aktiv' }))}>Merken</button>
              <button className={quiet} onClick={() => done(m.id, send('DELETE', `/memories/${m.id}`))}>Nicht merken</button>
            </>
          ) : (
            <>
              <button className={primary} onClick={() => done(m.id, send('PATCH', `/memories/${m.id}`, { gesehen: true }))}>Passt</button>
              <button className={quiet} onClick={() => done(m.id, send('POST', `/memories/${m.id}/undo`))}>Rückgängig</button>
            </>
          )}
        </div>
      ))}
    </div>
  )
}

const WEB_SCOPE = 'Sucht im Internet, nicht in deinen Unterlagen.'
const iconButton = 'grid h-9 w-9 shrink-0 place-items-center rounded-full text-gray-600 hover:bg-mint hover:text-ink disabled:opacity-40'
const chip = (on: boolean) => `flex h-7 items-center gap-1.5 rounded-full border px-2.5 text-[13px] ${
  on ? 'border-blue-600 bg-blue-50 text-blue-700' : 'border-gray-200 text-gray-600 hover:border-gray-400'}`

function Answer({ message, modelName, canRate, onSource, onSaveCard, onSaveNote, savingNote, onWebSearch, onEverywhere, onRetry }: {
  message: Message; modelName?: string; canRate: boolean; onSource: (s: Source) => void; onSaveCard?: () => void; onSaveNote?: () => void; savingNote: boolean
  onRetry?: () => void // letzte Antwort abgebrochen: dieselbe Frage noch einmal
  onWebSearch?: () => void // „nichts gefunden“ in ihren Unterlagen: Internetsuche anbieten (nur mit Exa-Schlüssel)
  onEverywhere?: () => void // … nur ein Teil durchsucht: dieselbe Frage in allen Modulen
}) {
  const sources = message.sources ?? []
  const cited = sources.filter((s) => message.content.includes(`[${s.n}]`))
  const others = sources.filter((s) => !cited.includes(s))
  const nothing = message.content.startsWith('Dazu habe ich in deinen Unterlagen nichts gefunden.')
  const sourceButton = (s: Source) => (
    <li key={s.n}>
      <Peekable source={s} onClick={() => onSource(s)} className="flex w-full items-baseline gap-2 border-b border-dotted border-gray-400 py-1.5 text-left hover:text-blue-700">
        <span className="tag text-blue-700">{s.n}</span> {s.label}
      </Peekable>
    </li>
  )
  if (!message.content && message.aborted == null && sources.length)
    // Noch kein Wort vom Modell (auf älteren Laptops Minuten): die gefundenen Stellen schon zum Lesen anbieten
    return (
      <div className="max-w-[90%]">
        <p className="smallcaps border-b border-gray-900 pb-1.5 text-gray-600">Diese Stellen habe ich gefunden. Du kannst schon reinlesen:</p>
        <ul>
          {sources.map((s) => (
            <li key={s.n}>
              <button
                onClick={() => onSource(s)}
                className="block w-full border-b border-dotted border-gray-400 px-1 py-2.5 text-left hover:bg-gray-900/5"
              >
                <span className="flex items-baseline gap-2 text-sm font-medium">
                  <span className="tag text-blue-700">{s.n}</span> {s.label}
                </span>
                <span className="mt-1 line-clamp-2 text-sm text-gray-600">{s.text.replace(/\s+/g, ' ')}</span>
              </button>
            </li>
          ))}
        </ul>
      </div>
    )
  return (
    <div className="max-w-[90%]">
      {modelName && (
        <p className="mb-1.5">
          <span className="tag text-blue-700">{modelName}</span>
        </p>
      )}
      <div className="leading-relaxed">
        <Markdown
          text={message.content}
          cite={(n, key) => {
            const source = sources.find((s) => s.n === n)
            return source ? (
              <Peekable key={key} source={source} onClick={() => onSource(source)} className="tag mx-0.5 align-[1px] text-blue-700 hover:bg-mint hover:text-ink">
                {n}
              </Peekable>
            ) : null
          }}
        />
      </div>
      {onEverywhere && nothing && (
        <p className="mt-2 flex flex-wrap items-center gap-2 text-sm text-gray-600">
          Gesucht habe ich nur in einem Teil deiner Unterlagen.
          <button onClick={onEverywhere} className={button}>In allen Modulen suchen</button>
        </p>
      )}
      {onWebSearch && nothing && (
        <p className="mt-2 flex flex-wrap items-center gap-2 text-sm text-gray-600">
          Schalte gerne die Internetsuche an, dann sehe ich mich dort um.
          <button onClick={onWebSearch} className={button}>Internetsuche einschalten</button>
        </p>
      )}
      {message.aborted != null && (
        <p className="mt-2 flex flex-wrap items-center gap-2 text-sm">
          <span className={message.aborted ? 'text-red-700' : 'text-gray-600'}>Abgebrochen{message.aborted ? `: ${message.aborted}` : ', die Antwort ist unvollständig.'}</span>
          {onRetry && <button onClick={onRetry} className={button}>Noch einmal fragen</button>}
        </p>
      )}
      {message.memories && message.memories.length > 0 && (
        <details className="mt-3 text-sm text-gray-600">
          <summary className="cursor-pointer py-0.5">Benutzte Erinnerungen: {message.memories.length}</summary>
          <ul className="mt-1 list-disc pl-5">{message.memories.map((m) => <li key={m.id}>{m.text}</li>)}</ul>
        </details>
      )}
      {cited.length > 0 && (
        <>
          <p className="smallcaps mt-4 border-b border-gray-900 pb-1.5 text-gray-600">Quellen</p>
          <ul className="text-sm">{cited.map(sourceButton)}</ul>
        </>
      )}
      {onSaveCard && message.content && (
        <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-1">
          {canRate && message.aborted == null && <Rating />}
          <CopyButton text={[message.content, cited.length ? `Quellen:\n${cited.map((s) => `[${s.n}] ${s.label}`).join('\n')}` : ''].filter(Boolean).join('\n\n')} />
          {!nothing && <button onClick={onSaveCard} className={action}>
            Als Karteikarte speichern
          </button>}
          {onSaveNote && !nothing && <button disabled={savingNote} onClick={onSaveNote} className={`${action} disabled:opacity-50`}>
            Als Notiz speichern
          </button>}
        </div>
      )}
      {others.length > 0 && message.content && (
        <details className="mt-2 text-sm text-gray-600">
          <summary className="cursor-pointer py-0.5">{nothing ? 'Ähnliche Stellen' : cited.length ? 'Weitere gefundene Stellen' : 'Gefundene Stellen'}</summary>
          <ul className="mt-1 space-y-0.5 pl-3">{others.map(sourceButton)}</ul>
        </details>
      )}
    </div>
  )
}

/** Kopiert die Antwort samt Quellen. Nötig, weil das App-Fenster (pywebview) das Rechtsklick-Menü ganz ausblendet. */
function CopyButton({ text }: { text: string }) {
  const [copied, setCopied] = useState(false)
  async function copy() {
    await copyText(text)
    setCopied(true)
    setTimeout(() => setCopied(false), 2000)
  }
  return (
    <button onClick={copy} className={action}>
      {copied ? 'Kopiert' : 'Kopieren'}
    </button>
  )
}

// Kleine Aktionen unter einer Antwort (Kopieren, Als Karte/Notiz speichern)
const action = 'smallcaps py-1 text-gray-600 hover:text-blue-700'

const REASONS: [string, string][] = [
  ['falsch', 'Falsch'],
  ['unvollstaendig', 'Unvollständig'],
  ['falsche_quelle', 'Falsche Quelle'],
  ['zu_langsam', 'Zu langsam'],
  ['sprache', 'Sprache'],
]

/** 👍/👎 unter einer fertigen Antwort; geht nur als Kategorie in die Nutzungsdaten, ohne die Antwort selbst. */
function Rating() {
  const [state, setState] = useState<'open' | 'down' | 'done'>('open')
  const rate = (bewertung: 'up' | 'down', grund?: string) => {
    track('answer_rated', { bewertung, grund })
    setState('done')
  }
  if (state === 'done') return <span className="smallcaps text-gray-600">Danke!</span>
  if (state === 'down')
    return (
      <span className="flex flex-wrap items-center gap-1.5 text-sm">
        <span className="text-gray-600">Was war nicht gut?</span>
        {REASONS.map(([value, label]) => (
          <button key={value} onClick={() => rate('down', value)} className="tag px-2 py-1 text-gray-700 hover:bg-mint hover:text-ink">
            {label}
          </button>
        ))}
        <button onClick={() => rate('down')} className={action}>
          überspringen
        </button>
      </span>
    )
  return (
    <span className="flex items-center gap-1">
      <button onClick={() => rate('up')} aria-label="Gute Antwort" title="Gute Antwort" className="rounded-sm p-1.5 text-gray-600 hover:bg-mint hover:text-ink">
        <Icon name="thumbUp" />
      </button>
      <button onClick={() => setState('down')} aria-label="Keine gute Antwort" title="Keine gute Antwort" className="rounded-sm p-1.5 text-gray-600 hover:bg-mint hover:text-ink">
        <Icon name="thumbDown" />
      </button>
    </span>
  )
}

/** Knopf zu einer Quelle; Maus darüber oder Tastatur-Fokus zeigt eine Vorschau der Fundstelle. */
function Peekable({ source, children, ...button }: { source: Source; children: ReactNode } & React.ButtonHTMLAttributes<HTMLButtonElement>) {
  const [rect, setRect] = useState<DOMRect | null>(null)
  const show = (e: React.SyntheticEvent<HTMLButtonElement>) => setRect(e.currentTarget.getBoundingClientRect())
  return (
    <>
      <button {...button} onMouseEnter={show} onFocus={show} onMouseLeave={() => setRect(null)} onBlur={() => setRect(null)}>
        {children}
      </button>
      {rect && <Peek source={source} rect={rect} />}
    </>
  )
}

const PEEK_WIDTH = 352

/** Vorschau neben dem Beleg: unter ihm, wenn unten Platz ist, sonst darüber; immer ganz im Fenster. */
function Peek({ source, rect }: { source: Source; rect: DOMRect }) {
  const left = Math.min(Math.max(16, rect.left + rect.width / 2 - PEEK_WIDTH / 2), innerWidth - PEEK_WIDTH - 16)
  const place = rect.bottom + 220 < innerHeight ? { top: rect.bottom + 8 } : { bottom: innerHeight - rect.top + 8 }
  return (
    <span
      role="tooltip"
      style={{ left, width: PEEK_WIDTH, ...place }}
      className="pointer-events-none fixed z-40 block rounded-lg border border-gray-200 bg-white p-3 text-left align-baseline text-sm leading-snug font-normal text-gray-700 shadow-lg"
    >
      <span className="block font-medium text-blue-700">
        [{source.n}] {source.label}
      </span>
      <span className="mt-1 line-clamp-6">{source.text.replace(/\s+/g, ' ')}</span>
    </span>
  )
}
