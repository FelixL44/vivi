import type { Sound } from './reward'

export type Folder = { id: number; parent_id: number | null; name: string; chat_model: string | null; fach: string | null
  freigabe: string[] | null } // Cloud-Anbieter, die Ausschnitte bekommen dürfen; null = wie Elternordner (Modul: nur lokal)
export type FileStatus = 'pending' | 'processing' | 'done' | 'error' | 'unsupported'
export type FileItem = { id: number; folder_id: number; name: string; size: number; status: FileStatus; error: string | null; transcribe_with?: 'groq' | null }
export type Tree = { inbox: number | null; folders: Folder[]; files: FileItem[] } // inbox: Ordner „Eingang“, kein Modul
export type Kind = 'folder' | 'file'
export type Upload = { file: File; path: string }
export type Transcribing = { file_id: number; name: string; anteil: number; rest_s: number | null; groq?: boolean; wartet_s?: number | null }
export type Status = { counts: Partial<Record<FileStatus, number>>; problem: string | null; offline?: boolean; transcribing?: Transcribing | null; pull?: SetupStatus['pull'] }

/** Vorlesungsaufnahmen (wie storage.MEDIA); ihre „Seite“ ist Minute + 1 */
export const isMedia = (name: string) => /\.(mp3|m4a|wav|aac|ogg|opus|flac|mp4|m4v|mov|webm|mkv)$/i.test(name)
export const isVideo = (name: string) => /\.(mp4|m4v|mov|webm|mkv)$/i.test(name)
/** 750 → „12:30“, 4500 → „1:15:00“ (wie search.label) */
export const clock = (seconds: number) => {
  const h = Math.floor(seconds / 3600)
  const m = Math.floor((seconds % 3600) / 60)
  const s = String(Math.floor(seconds % 60)).padStart(2, '0')
  return h ? `${h}:${String(m).padStart(2, '0')}:${s}` : `${m}:${s}`
}
/** Restzeit grob: „1 min“, „40 min“, „1 h 20 min“ */
export const roughly = (seconds: number) => {
  const minutes = Math.max(1, Math.round(seconds / 60))
  return minutes < 60 ? `${minutes} min` : `${Math.floor(minutes / 60)} h ${minutes % 60} min`
}
export type Settings = {
  provider: 'ollama' | 'openai'
  ollama_url: string
  openai_url: string
  openai_api_key_set: boolean
  groq_api_key_set: boolean
  exa_api_key_set: boolean
  moodle_connected: boolean
  moodle_url: string
  moodle_site: string
  moodle_courses: Record<string, number> // Moodle-Kurs-ID → Modul-ID
  chat_model: string
  cards_model: string
  embed_model: string
  temperature: number
  num_ctx: number
  fast_mode: boolean
  short_answers: boolean // kurze Antworten, gleich viele Quellen; gilt auch für Cloud-Modelle
  answer_style: string // „So soll Vivi antworten“, höchstens 300 Zeichen; leer = Vivis normaler Stil
  web_search: boolean // Chat sucht im Internet (Exa) statt in ihren Unterlagen
  theme: 'system' | 'light' | 'dark'
  sound: Sound
  user_name: string
  onboarded: boolean
  tour_version: number // zuletzt gesehener Rundgang, siehe TOUR_VERSION in Onboarding.tsx
  hints_seen: string[] | null // Tipps beim ersten Öffnen; null = vor dieser Einrichtung schon alles im Rundgang gesehen
  telemetry: boolean | null // anonyme Nutzungsstatistik; null = noch nicht gefragt
  auto_updates: boolean | null // Mac-App: beim Öffnen nach Updates suchen; null = noch nicht gefragt
  memory: boolean // Erinnerungen über sie benutzen (FEL-189)
  memory_auto: 'aus' | 'fragen' | 'automatisch' // automatisch merken: aus, erst nach ihrem OK, oder gleich (mit Rückgängig)
  memory_cloud: boolean // Erinnerungen auch an Cloud-Modelle
  app_version: string
  updates_managed: boolean // über die Mac-App gestartet: nur dann gibt es Updates
  update_failed: boolean // neue Version startete nicht, der Starter hat zurückgewechselt
  slow_machine: boolean // Intel-Mac/Windows: Einrichtung fragt „gründlich oder schnell“
  remote_warning: string | null
  data_dir: string
  model_labels: Record<string, string> // Ollama-Name → Anzeigename („Jura-Modell“)
  anbieter: Record<string, string> // Cloud-Anbieter für die Ordnerfreigabe: {anthropic: 'Claude (Anthropic, USA)'}
  faecher: Record<string, string> // installierte Fachpakete: {jura: 'Jura'}
  fach_modelle: Record<string, string | null> // installiertes Fachmodell je Fach (sonst null → Standard)
}
/** Erinnerung über sie (memory.py). vorschlag = automatisch gefunden, wartet auf ihr OK. */
export type Memory = {
  id: number; text: string; kategorie: 'profil' | 'studium' | 'lernstil' | 'termin' | 'schwierigkeit'; module_id: number | null
  quelle: 'manuell' | 'chat'; nur_lokal: boolean; angepinnt: boolean; status: 'aktiv' | 'vorschlag' | 'ersetzt' | 'archiviert'; gesehen: boolean
}
export type UsedMemory = { id: number; text: string }
export type TrackedEvent = { ts: number; name: string; props: Record<string, unknown>; sent: boolean }
export type Source = { n: number; file_id: number; file: string; module: string; folder: string; page: number | null; label: string; text: string
  url?: string } // Internetsuche: nur n, label, text, url
/** Schalter in der Eingabeleiste. */
export type Switch = { on: boolean; set: (on: boolean) => void }
/** Schalter „Internetsuche“ im Chat; fehlt, solange kein Exa-Schlüssel gespeichert ist. */
export type WebSearch = Switch
export type ChatCoverage = { shared: number; total: number; unit: string; partial: boolean; hint: string | null }
export type ChatModel = {
  model: string
  label: string
  anbieter: string | null
  anbieter_label: string | null
  default: boolean
  coverage: ChatCoverage | null
  connected: boolean // Cloud: CLI angemeldet (lokal immer true)
  allowed: boolean // Cloud: verbunden und im Bereich etwas freigegeben
}
/** Wirksame Freigabe eines Ordners: die nächste ausdrückliche Einstellung nach oben (wie Store.shared_file_ids). */
export function effectiveShare(folders: Folder[], f: Folder): string[] {
  const byId = new Map(folders.map((x) => [x.id, x]))
  for (let x: Folder | undefined = f; x; x = x.parent_id === null ? undefined : byId.get(x.parent_id)) if (x.freigabe !== null) return x.freigabe
  return []
}
/** Alle Unterordner (beliebig tief), oberste zuerst. */
export function descendants(folders: Folder[], id: number): Folder[] {
  const kids = folders.filter((f) => f.parent_id === id).sort((a, b) => a.name.localeCompare(b.name, 'de'))
  return kids.flatMap((k) => [k, ...descendants(folders, k.id)])
}
export type Message = { id?: number | null; role: 'user' | 'assistant'; content: string; sources?: Source[] | null; model?: string | null
  aborted?: string | null // unvollständig: '' = gestoppt oder Vivi geschlossen, sonst die Fehlermeldung
  memories?: UsedMemory[] | null }
export type ChatRow = { id: number; module_id: number | null; folder_id: number | null; file_ids: number[] | null; notebook_id: number | null; model: string | null; title: string; created_at: string
  last_at?: string; last_model?: string | null } // nur in der Liste: letzte Nachricht (UTC), Modell der letzten Antwort
export type Notebook = {
  id: number; module_id: number; name: string; description: string; archived: boolean; created_at: string
  source_count?: number; note_count?: number
}
export type NotebookFile = FileItem & { role: 'source' | 'note'; included: boolean; in_module: boolean; source_url: string | null; sha256: string | null }
export type NotebookDetail = Notebook & { files: NotebookFile[] }
export type CardSource = { file_id: number; file: string; page: number | null; label: string }
export type Card = {
  id: number
  module_id: number
  front: string
  back: string
  status: 'active' | 'draft'
  level: number
  source: CardSource | null
}
export type SearchHit = CardSource & { module: string; folder: string; heading: string; text: string; score: number }
export type Term = { id: number; module_id: number; term: string; definition: string; source: CardSource | null }
export type QuizQuestion = {
  question: string
  expected: string
  source: CardSource
  options?: string[] // nur bei Multiple Choice, schon gemischt
  correct?: number
  explanation?: string
}
export type Grade = { verdict: 'richtig' | 'teilweise' | 'falsch'; feedback: string }
export type SetupStatus = {
  ollama: boolean
  models: { name: string; role: string; size: string | null; installed: boolean }[]
  pull: { running: boolean; model: string | null; completed: number; total: number; error: string | null }
}
export type Job = {
  id: string
  kind: 'cards' | 'glossary' | 'summary'
  file_id: number | null
  file: string
  module_id: number
  status: 'waiting' | 'running' | 'done' | 'error' | 'interrupted'
  error: string | null
  created: number // übrig nach dem Aussortieren (doppelt, leer, chinesisch)
  count: number // gewünscht
  attempt: number
  next_batch: number
  total: number
  note_id: number | null
  note_name: string | null
}
export type ChatEvent =
  | { type: 'sources'; sources: Source[]; model?: string | null }
  | { type: 'token'; text: string }
  | { type: 'restart' } // Antwort war unbrauchbar (fremde Schrift), Vivi fängt neu an
  | { type: 'done'; message_id: number | null; model?: string | null }
  | { type: 'error'; detail: string }
  | { type: 'stopped'; message_id: number | null } // „Stopp“; null = noch kein Wort da, nichts gespeichert
  | { type: 'memories'; items: UsedMemory[] } // Erinnerungen, die diese Antwort bekommt
  | { type: 'memory_saved'; id: number; text: string } // „Merk dir …“

// Der Header beweist dem Backend, dass die Anfrage von der App kommt (CSRF-Schutz)
const HEADERS = { 'X-Studirag': '1' }

const launch = typeof window === 'undefined' ? null : new URLSearchParams(location.hash.slice(1)).get('felix')
if (launch) history.replaceState(null, '', location.pathname + location.search)
let apiRoot = (typeof window !== 'undefined' && sessionStorage.getItem('felix-api')) || '/api'
const sessionReady = launch ? fetch('/api/session', {
  method: 'POST', headers: { ...HEADERS, 'X-Felix-Launch': launch }, // Einmal-Code aus der Start-URL
}).then(async response => {
  if (!response.ok) throw await errorOf(response)
  apiRoot = '/api/' + (await response.json()).scope
  sessionStorage.setItem('felix-api', apiRoot)
}) : Promise.resolve()

async function errorOf(res: Response) {
  const data = await res.json().catch(() => null)
  return Object.assign(new Error(typeof data?.detail === 'string' ? data.detail : `Fehler ${res.status}`), { status: res.status })
}

/** Ohne Verbindung meldet der Browser nur „Failed to fetch“ bzw. „Load failed“. */
const request = (path: string, init: RequestInit) =>
  fetch(apiRoot + path, init).catch(() => { throw new Error('Vivi antwortet nicht mehr. Schließ die App und öffne sie neu.') })

export async function api<T = unknown>(path: string, init: RequestInit = {}): Promise<T> {
  const headers: Record<string, string> = { ...HEADERS }
  if (typeof init.body === 'string') headers['Content-Type'] = 'application/json'
  await sessionReady
  const res = await request(path, { ...init, headers })
  if (!res.ok) throw await errorOf(res)
  return (await res.json()) as T
}

export const send = <T = unknown>(method: string, path: string, body?: object) =>
  api<T>(path, { method, body: body && JSON.stringify(body) })

/** Anonyme Nutzungsdaten: nur Zahlen und Werte aus festen Listen. Das Backend verwirft alles andere
 *  (telemetry.EVENTS); Fehler beim Zählen stören nie. */
export function track(name: string, props: Record<string, string | number | boolean | string[] | undefined> = {}) {
  send('POST', '/events', { name, props }).catch(() => {})
}

export const rawUrl = (id: number, download = false) => `${apiRoot}/files/${id}/raw${download ? '?download=1' : ''}`
/** Text einer Datei. Eine Fehlerantwort wird zum Fehler, sonst stünde sie als Inhalt da. */
export async function fileText(id: number) {
  const res = await request(`/files/${id}/raw`, {})
  if (!res.ok) throw await errorOf(res)
  return res.text()
}
export const rawApiUrl = (path: string) => `${apiRoot}${path}` // Downloads per Link (Cookie reicht, kein Header nötig)

export function chatNoteText(title: string, question: string, message: Message): string {
  const sources = message.sources ?? []
  const cited = sources.filter((s) => message.content.includes(`[${s.n}]`))
  const references = cited.length ? cited : sources
  return [
    `# ${title}`,
    '**KI-generiert von Vivi. Bitte anhand der Quellen prüfen.**',
    `## Frage\n\n${question}`,
    `## Antwort\n\n${message.content}`,
    references.length
      ? `## ${cited.length ? 'Quellen' : 'Gefundene Stellen (nicht in der Antwort zitiert)'}\n\n` +
        references.map((s) => `- [${s.n}] ${s.label} — ${s.url ?? [s.module, s.folder].filter(Boolean).join(' / ')}`).join('\n')
      : '',
  ].filter(Boolean).join('\n\n') + '\n'
}

/** Antwort im Chat als Strom von Ereignissen (eine JSON-Zeile je Ereignis). */
export async function streamChat(chatId: number, content: string, onEvent: (e: ChatEvent) => void, model?: string, signal?: AbortSignal) {
  await sessionReady
  const res = await request(`/chats/${chatId}/messages`, {
    method: 'POST',
    headers: { ...HEADERS, 'Content-Type': 'application/json' },
    body: JSON.stringify(model ? { content, model } : { content }),
    signal,
  })
  if (!res.ok || !res.body) throw await errorOf(res)
  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader()
  let buffer = ''
  for (;;) {
    const { value, done } = await reader.read()
    if (done) break
    buffer += value
    const lines = buffer.split('\n')
    buffer = lines.pop() ?? ''
    for (const line of lines) if (line.trim()) onEvent(JSON.parse(line))
  }
}

/** folderId null: oberster Ordner der Pfade wird ein neues Modul. */
export async function uploadAll(folderId: number | null, items: Upload[], onProgress: (done: number) => void, notebookId?: number) {
  // In kleinen Paketen: hält Anfragen klein und zeigt Fortschritt
  for (let i = 0; i < items.length; i += 10) {
    const form = new FormData()
    if (folderId !== null) form.append('folder_id', String(folderId))
    for (const u of items.slice(i, i + 10)) {
      form.append('files', u.file)
      form.append('paths', u.path)
    }
    await api(notebookId === undefined ? '/files' : `/notebooks/${notebookId}/files`, { method: 'POST', body: form })
    onProgress(Math.min(i + 10, items.length))
  }
}

/** Liest Dateien und ganze Ordner aus einem Drop. Muss synchron im Drop-Handler aufgerufen werden. */
export async function filesFromDrop(dt: DataTransfer): Promise<Upload[]> {
  const entries = Array.from(dt.items, (i) => i.webkitGetAsEntry()).filter((e) => e !== null)
  const out: Upload[] = []
  async function walk(entry: FileSystemEntry, prefix: string) {
    if (entry.isFile) {
      const file = await new Promise<File>((res, rej) => (entry as FileSystemFileEntry).file(res, rej))
      out.push({ file, path: prefix + entry.name })
    } else if (entry.isDirectory) {
      const reader = (entry as FileSystemDirectoryEntry).createReader()
      // readEntries liefert nur ~100 Einträge pro Aufruf, also bis zur leeren Antwort wiederholen
      for (;;) {
        const batch = await new Promise<FileSystemEntry[]>((res, rej) => reader.readEntries(res, rej))
        if (!batch.length) break
        for (const e of batch) await walk(e, prefix + entry.name + '/')
      }
    }
  }
  for (const e of entries) await walk(e, '')
  return out
}

export const filesFromInput = (list: FileList): Upload[] =>
  Array.from(list, (file) => ({ file, path: file.webkitRelativePath || file.name }))

/** Anzeigename eines Modells („Jura-Modell“), sonst sein technischer Name. */
export const modelLabel = (s: Settings, model: string) => s.model_labels[model.replace(/:latest$/, '')] ?? model

export const byName = (a: { name: string }, b: { name: string }) =>
  a.name.localeCompare(b.name, 'de', { numeric: true })

export function formatSize(bytes: number) {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 ** 2) return `${Math.round(bytes / 1024)} KB`
  return `${(bytes / 1024 ** 2).toFixed(1).replace('.', ',')} MB`
}

export const unescape = (line: string) => line.replace(/\\([_*#[\]])/g, '$1') // Docling-Markdown: „\\_“ → „_“

/** Ein Stück wörtlicher Text aus einer Fundstelle, das der Viewer markiert: die ersten 8 Wörter der längsten Zeile, meist
 *  Fließtext statt Kopfzeile oder Bildunterschrift (ohne Tabellenzeilen und den Überlappungs-Anfang „…“ der vorigen Fundstelle).
 *  Zusammengeklebte Wörter („imErwachsenenalter“, aus Literaturlisten) findet pdf.js nicht, solche Zeilen nur zur Not. */
export function quoteOf(text: string) {
  // Aufzählungszeichen und Nummern vorn weg, auch doppelte („9. 23 . Our …“: Docling setzt eine eigene Nummer davor)
  const lines = text.split('\n').map((l) => unescape(l).replace(/^\s*(?:(?:[-*•]|\d+\s?[.)])\s+)+/, '').replaceAll('**', '').trim())
  const glued = (l: string) => /[a-zäöüß][A-ZÄÖÜ]/.test(l)
  const [best] = lines
    .filter((l) => !l.startsWith('…') && !l.includes('|') && l.split(/\s+/).length >= 6)
    .sort((a, b) => Number(glued(a)) - Number(glued(b)) || b.length - a.length)
  return best?.split(/\s+/).slice(0, 8).join(' ')
}

/** „Modul / Ordner / Unterordner“ für jede Ordner-ID. */
export function folderPaths(folders: Folder[]) {
  const byId = new Map(folders.map((f) => [f.id, f]))
  const path = (f: Folder): string => (f.parent_id ? `${path(byId.get(f.parent_id)!)} / ${f.name}` : f.name)
  return new Map(folders.map((f) => [f.id, path(f)]))
}

/** In die Zwischenablage; ältere WebKit-Fenster (pywebview) ohne Zwischenablage-API über ein verstecktes Textfeld. */
export async function copyText(text: string) {
  try {
    await navigator.clipboard.writeText(text)
  } catch {
    const area = document.createElement('textarea')
    area.value = text
    document.body.append(area)
    area.select()
    document.execCommand('copy')
    area.remove()
  }
}
