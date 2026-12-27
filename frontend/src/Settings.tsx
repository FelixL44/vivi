import { useEffect, useState, type ReactNode } from 'react'
import { api, copyText, descendants, effectiveShare, modelLabel, rawApiUrl, send, type Folder, type Memory, type Settings, type TrackedEvent, type Tree } from './api'
import { UpdateSettings } from './Updates'
import { useDialog } from './Dialog'
import { button, moodleResult, type MoodleResult } from './Files'
import { StatsInfo } from './Onboarding'
import { preview, SOUNDS } from './reward'

/** Einstellungen mit Seitenleiste (FEL-182, Prototyp prototypes/einstellungen-v3.html). */
export type SettingsSection = 'allgemein' | 'erinnerungen' | 'modelle' | 'verbindungen' | 'freigaben' | 'toene' | 'daten' | 'updates'
const SECTIONS: [SettingsSection, string][] = [
  ['allgemein', 'Allgemein'],
  ['erinnerungen', 'Erinnerungen'],
  ['modelle', 'Modelle'],
  ['verbindungen', 'Verbindungen'],
  ['freigaben', 'Freigaben'],
  ['toene', 'Töne'],
  ['daten', 'Datenschutz & Daten'],
  ['updates', 'Updates'],
]

type Problem = { title: string; help: string }
type CliState = { installed: boolean; logged_in: boolean }
type Connections = { claude: CliState; gemini: CliState; chatgpt: CliState; exa: boolean; groq: boolean; moodle: boolean }
type Props = {
  tree: Tree; settings: Settings; busy: boolean; onSaved: (s: Settings) => void; reloadTree: () => void; onTour: () => void
  section: SettingsSection; setSection: (s: SettingsSection) => void
}

const field = 'rounded-md border border-gray-300 bg-white px-3 py-1.5 focus:outline-2 focus:outline-blue-500'
const primary = 'rounded-full bg-blue-600 px-4 py-1.5 font-medium text-white hover:bg-blue-700 disabled:opacity-50'

export function SettingsPage({ tree, settings, busy, onSaved, reloadTree, onTour, section, setSection }: Props) {
  const { ask, dialog } = useDialog()
  const modules = tree.folders.filter((f) => f.parent_id === null && f.id !== tree.inbox)
  const visible = SECTIONS.filter(([id]) => (id !== 'updates' || settings.updates_managed) && (id !== 'freigaben' || modules.length > 0))
  const current = visible.some(([id]) => id === section) ? section : 'allgemein'

  return (
    <div className="flex gap-10 pb-12">
      <nav aria-label="Einstellungen" className="w-48 shrink-0">
        {visible.map(([id, label]) => (
          <button
            key={id}
            data-tour={`settings-${id}`}
            onClick={() => setSection(id)}
            aria-current={current === id ? 'page' : undefined}
            className={`block w-full border-b border-dotted border-gray-300 px-3 py-2 text-left ${current === id ? 'border-l-2 border-l-blue-600 bg-blue-50 font-medium text-blue-700' : 'hover:bg-gray-100'}`}
          >
            {label}
          </button>
        ))}
      </nav>
      <div className="min-w-0 max-w-3xl flex-1">
        <h2 className="mb-6 text-3xl font-light tracking-[-0.04em]">{SECTIONS.find(([id]) => id === current)![1]}</h2>
        {current === 'allgemein' && <General settings={settings} onSaved={onSaved} onTour={onTour} />}
        {current === 'erinnerungen' && <Memories settings={settings} onSaved={onSaved} modules={modules} ask={ask} />}
        {current === 'modelle' && <Models settings={settings} onSaved={onSaved} modules={modules} reloadTree={reloadTree} ask={ask} />}
        {current === 'verbindungen' && <ConnectionsPage tree={tree} reloadTree={reloadTree} settings={settings} onSaved={onSaved} toShares={() => setSection('freigaben')} />}
        {current === 'freigaben' && <Shares tree={tree} anbieter={settings.anbieter} ask={ask} reloadTree={reloadTree} />}
        {current === 'toene' && (
          <Group>
            <Row label="Ton bei richtigen Antworten">
              <select className={field} value={settings.sound} onChange={(e) => send<Settings>('PUT', '/settings', { sound: e.target.value }).then(onSaved)}>
                {SOUNDS.map(([sound, label]) => <option key={sound} value={sound}>{label}</option>)}
              </select>
              <button className={button} onClick={() => preview(settings.sound)}>Anhören</button>
            </Row>
          </Group>
        )}
        {current === 'daten' && <Privacy settings={settings} onSaved={onSaved} />}
        {current === 'updates' && <Group><div className="space-y-3 p-4"><UpdateSettings settings={settings} onSaved={onSaved} busy={busy} /></div></Group>}
      </div>
      {dialog}
    </div>
  )
}

function General({ settings, onSaved, onTour }: { settings: Settings; onSaved: (s: Settings) => void; onTour: () => void }) {
  const [name, setName] = useState(settings.user_name)
  const saveName = () => name.trim() && name.trim() !== settings.user_name && send<Settings>('PUT', '/settings', { user_name: name.trim() }).then(onSaved)
  return (
    <Group>
      <Row label="Name">
        <input className={field} maxLength={40} value={name} placeholder="Dein Name" onChange={(e) => setName(e.target.value)} onBlur={saveName}
          onKeyDown={(e) => e.key === 'Enter' && saveName()} />
      </Row>
      <Row label="Darstellung">
        <Seg value={settings.theme} options={[['system', 'System'], ['light', 'Hell'], ['dark', 'Dunkel']]}
          onChange={(theme) => send<Settings>('PUT', '/settings', { theme }).then(onSaved)} />
      </Row>
      <AnswerStyle settings={settings} onSaved={onSaved} />
      <Row label="Einrichtung und Rundgang">
        <button className={button} onClick={onTour}>Noch einmal zeigen</button>
      </Row>
      <Row label="Problem melden" hint="Systeminfos und Protokoll zum Weitergeben">
        <ProblemReport />
      </Row>
    </Group>
  )
}

/** FEL-244: ergänzt Vivis feste Regeln (Belege, „nichts gefunden“), ersetzt sie nicht. */
function AnswerStyle({ settings, onSaved }: { settings: Settings; onSaved: (s: Settings) => void }) {
  const [text, setText] = useState(settings.answer_style)
  const [error, setError] = useState<string | null>(null)
  const changed = text.trim() !== settings.answer_style
  const save = () => send<Settings>('PUT', '/settings', { answer_style: text.trim() })
    .then((s) => { onSaved(s); setText(s.answer_style); setError(null) }, (e) => setError(e.message))
  return (
    <div data-tour="answer-style" className="space-y-2 border-b border-dotted border-gray-300 px-4 py-3">
      <label htmlFor="answer-style">So soll Vivi antworten</label>
      <textarea id="answer-style" aria-describedby="answer-style-hint" className={`${field} block w-full`} rows={3} maxLength={300} value={text}
        placeholder="Zum Beispiel: Erklär es einfach und gib mir am Ende eine Eselsbrücke." onChange={(e) => setText(e.target.value)} />
      <div className="flex flex-wrap items-center gap-3">
        <p id="answer-style-hint" className="min-w-40 flex-1 text-sm text-gray-500">
          Gilt für alle Chats, auch mit Claude, Gemini und ChatGPT. Belege bleiben immer. {text.length} von 300 Zeichen
        </p>
        <button className={button} disabled={!changed} onClick={save}>{changed ? 'Speichern' : 'Gespeichert'}</button>
      </div>
      {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
    </div>
  )
}

/** FEL-126: Vivi stellt den Text zusammen, verschickt aber nichts; sie sieht ihn vorher und kann ihn kürzen. */
function ProblemReport() {
  const [text, setText] = useState<string | null>(null)
  const [copied, setCopied] = useState(false)
  const open = () => api<{ text: string }>('/report').then((r) => { setText(r.text); setCopied(false) })
  const save = () => {
    const link = document.createElement('a')
    link.href = URL.createObjectURL(new Blob([text ?? ''], { type: 'text/plain' }))
    link.download = `Vivi-Problem-${new Date().toISOString().slice(0, 10)}.txt`
    link.click()
    URL.revokeObjectURL(link.href)
  }
  return (
    <>
      <button className={button} onClick={open}>Bericht erstellen</button>
      {text !== null && (
        <div role="dialog" aria-modal="true" aria-label="Problem melden" className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4">
          <div className="flex max-h-[85vh] w-full max-w-2xl flex-col gap-3 rounded-lg bg-white p-6 shadow-xl">
            <p className="text-xl">Problem melden</p>
            <p className="text-sm text-gray-600">Enthält Datei- und Ordnernamen aus dem Protokoll. Lösch, was nicht raus soll, und schick den Text per Nachricht oder Mail.</p>
            <textarea aria-label="Bericht" className="min-h-72 flex-1 rounded-md border border-gray-300 p-3 font-mono text-xs" value={text} onChange={(e) => setText(e.target.value)} />
            <div className="flex flex-wrap gap-2">
              <button className={primary} onClick={() => copyText(text).then(() => setCopied(true))}>{copied ? 'Kopiert' : 'Kopieren'}</button>
              <button className={button} onClick={save}>Als Datei sichern</button>
              <button className={`${button} ml-auto`} onClick={() => setText(null)}>Schließen</button>
            </div>
          </div>
        </div>
      )}
    </>
  )
}

function Models({ settings, onSaved, modules, reloadTree, ask }: {
  settings: Settings; onSaved: (s: Settings) => void; modules: Folder[]; reloadTree: () => void; ask: ReturnType<typeof useDialog>['ask']
}) {
  const [form, setForm] = useState({ ...settings, openai_api_key: '' })
  const [models, setModels] = useState<string[] | string>([]) // string = warum es keine Liste gibt
  const [problems, setProblems] = useState<Problem[] | null>(null)
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null)
  const set = (changes: Partial<typeof form>) => setForm((f) => ({ ...f, ...changes }))
  const loadModels = () => api<string[]>('/models').then(setModels).catch((e) => setModels(e.message))
  useEffect(() => {
    loadModels()
  }, [])
  const modelList = Array.isArray(models) ? models : []
  const hasFaecher = Object.keys(settings.faecher ?? {}).length > 0

  async function save() {
    setMessage(null)
    const reindex = form.embed_model !== settings.embed_model
    if (reindex && (await ask({
      title: 'Suchmodell wechseln?',
      message: 'Danach werden alle Dateien neu eingelesen. Das läuft im Hintergrund, kann aber dauern. Bis dahin findet die Suche nur einen Teil.',
      confirm: 'Wechseln und neu einlesen',
    })) === null) return
    const { openai_api_key, ...rest } = form
    try {
      onSaved(await send<Settings>('PUT', '/settings', {
        provider: rest.provider,
        ollama_url: rest.ollama_url,
        ...(rest.provider === 'openai' ? { openai_url: rest.openai_url } : {}),
        chat_model: rest.chat_model,
        cards_model: rest.cards_model,
        embed_model: rest.embed_model,
        temperature: rest.temperature,
        num_ctx: rest.num_ctx,
        ...(openai_api_key ? { openai_api_key } : {}),
        confirm_reindex: reindex,
      }))
      set({ openai_api_key: '' })
      setMessage({ ok: true, text: 'Gespeichert.' })
      loadModels()
    } catch (e) {
      setMessage({ ok: false, text: (e as Error).message })
    }
  }

  const modelSelect = (value: string, onChange: (v: string) => void, label: string) =>
    modelList.length ? (
      <select aria-label={label} className={field} value={value} onChange={(e) => onChange(e.target.value)}>
        {!modelList.includes(value) && <option value={value}>{value || 'Bitte wählen …'}</option>}
        {modelList.map((m) => <option key={m} value={m}>{modelLabel(settings, m)}</option>)}
      </select>
    ) : (
      <input aria-label={label} className={field} value={value} onChange={(e) => onChange(e.target.value)} />
    )

  return (
    <>
      <Group>
        <Row label="Chat">{modelSelect(form.chat_model, (v) => set({ chat_model: v }), 'Chat-Modell')}</Row>
        <Row label="Karteikarten, Glossar, Abfragen">{modelSelect(form.cards_model, (v) => set({ cards_model: v }), 'Lernmodell')}</Row>
        <Row label="Schnellmodus" hint="3 statt 5 Quellen, kürzere Antworten">
          <Toggle label="Schnellmodus" on={settings.fast_mode} onChange={(fast_mode) => send<Settings>('PUT', '/settings', { fast_mode }).then(onSaved)} />
        </Row>
        <Row label="Status">
          {problems && <span className={problems.length ? 'text-amber-800' : 'text-green-700'}>{problems.length ? `${problems.length} Problem${problems.length > 1 ? 'e' : ''}` : 'Alles bereit'}</span>}
          <button className={button} onClick={async () => setProblems((await send<{ problems: Problem[] }>('POST', '/settings/check')).problems)}>Prüfen</button>
        </Row>
        {problems && problems.length > 0 && (
          <div role="status" className="space-y-2 border-t border-dotted border-gray-300 px-4 py-3">
            {problems.map((p) => <p key={p.title}><span className="font-medium">{p.title}</span><span className="block text-sm text-gray-600">{p.help}</span></p>)}
          </div>
        )}
      </Group>

      {modules.length > 0 && (
        <Group title="Pro Modul">
          {modules.map((m) => (
            <Row key={m.id} label={m.name}>
              <select
                aria-label={`Modell für ${m.name}`}
                className={field}
                value={m.chat_model ?? ''}
                onChange={(e) => send('PATCH', `/folders/${m.id}`, { chat_model: e.target.value || null }).then(reloadTree)}
              >
                <option value="">{m.fach && settings.faecher[m.fach] ? `${settings.faecher[m.fach]}-Modell` : 'wie oben'}</option>
                {m.chat_model && !modelList.includes(m.chat_model) && <option value={m.chat_model}>{modelLabel(settings, m.chat_model)} (fehlt)</option>}
                {modelList.map((model) => <option key={model} value={model}>{modelLabel(settings, model)}</option>)}
              </select>
              {hasFaecher && (
                <select aria-label={`Fach für ${m.name}`} className={field} value={m.fach ?? ''}
                  onChange={(e) => send('PATCH', `/folders/${m.id}`, { fach: e.target.value || null }).then(reloadTree)}>
                  <option value="">Kein Fach</option>
                  {Object.entries(settings.faecher).map(([id, name]) => <option key={id} value={id}>{name}</option>)}
                </select>
              )}
            </Row>
          ))}
        </Group>
      )}

      <Group>
        <details className="px-4 pb-2">
          <summary className="cursor-pointer py-3 text-gray-600">Erweitert</summary>
          <Row label="Modell-Server">
            <select className={field} value={form.provider} onChange={(e) => set({ provider: e.target.value as Settings['provider'] })}>
              <option value="ollama">Ollama</option>
              <option value="openai">OpenAI-kompatibel (lokal)</option>
            </select>
          </Row>
          <Row label="Ollama-Adresse"><input className={field} value={form.ollama_url} onChange={(e) => set({ ollama_url: e.target.value })} /></Row>
          {form.provider === 'openai' && (
            <>
              <Row label="Server-Adresse" hint="nur 127.0.0.1, localhost oder [::1]"><input className={field} value={form.openai_url} onChange={(e) => set({ openai_url: e.target.value })} /></Row>
              <Row label="API-Schlüssel">
                <input type="password" className={field} value={form.openai_api_key} placeholder={settings.openai_api_key_set ? 'gespeichert' : ''}
                  onChange={(e) => set({ openai_api_key: e.target.value })} />
              </Row>
            </>
          )}
          <Row label="Suchmodell" hint="Wechsel liest alles neu ein"><input className={field} value={form.embed_model} onChange={(e) => set({ embed_model: e.target.value })} /></Row>
          <Row label={`Kreativität ${form.temperature.toFixed(1).replace('.', ',')}`}>
            <input type="range" min={0} max={1} step={0.1} value={form.temperature} onChange={(e) => set({ temperature: Number(e.target.value) })} />
          </Row>
          <Row label="Kontextlänge">
            <select className={field} value={form.num_ctx} onChange={(e) => set({ num_ctx: Number(e.target.value) })}>
              {[4096, 8192, 16384, 32768].map((n) => <option key={n} value={n}>{n.toLocaleString('de-DE')} Tokens</option>)}
            </select>
          </Row>
        </details>
      </Group>

      <div className="flex items-center gap-3">
        <button onClick={save} className={primary}>Speichern</button>
        {message && <span role="status" className={message.ok ? 'text-green-700' : 'text-red-700'}>{message.text}</span>}
        {typeof models === 'string' && <span className="text-sm text-gray-600">{models}</span>}
      </div>
    </>
  )
}

/** Verbindungen wie Integrationsseiten: Raster nach Status, Details in einer Schublade (FEL-184). */
type Tile = { id: string; mark: string; color: string; name: string; meta: string; cat: 'ki' | 'suche' | 'audio' | 'uni'; soon?: boolean }
const TILES: Tile[] = [
  { id: 'claude', mark: 'Cl', color: '#c96442', name: 'Claude', meta: 'Anthropic · USA', cat: 'ki' },
  { id: 'exa', mark: 'Ex', color: '#1f1f1f', name: 'Internetsuche', meta: 'Exa · USA', cat: 'suche' },
  { id: 'moodle', mark: 'Mo', color: '#f98012', name: 'Moodle', meta: 'Deine Uni', cat: 'uni' },
  { id: 'groq', mark: 'Gq', color: '#f55036', name: 'Groq', meta: 'Aufnahmen · USA', cat: 'audio' },
  { id: 'mistral', mark: 'Mi', color: '#fa7a1e', name: 'Mistral', meta: 'EU', cat: 'ki', soon: true },
  { id: 'chatgpt', mark: 'Gp', color: '#10a37f', name: 'ChatGPT', meta: 'OpenAI · USA', cat: 'ki' },
  { id: 'gemini', mark: 'Ge', color: '#4b7bec', name: 'Gemini', meta: 'Google · USA', cat: 'ki' },
]
const CATS = [['alle', 'Alle'], ['ki', 'KI-Modelle'], ['suche', 'Suche'], ['audio', 'Aufnahmen'], ['uni', 'Uni']] as const

function ConnectionsPage({ tree, reloadTree, settings, onSaved, toShares }: {
  tree: Tree; reloadTree: () => void; settings: Settings; onSaved: (s: Settings) => void; toShares: () => void
}) {
  const [conns, setConns] = useState<Connections | null>(null)
  const [open, setOpen] = useState<string | null>(null)
  const [query, setQuery] = useState('')
  const [cat, setCat] = useState<string>('alle')
  const load = () => api<Connections>('/connections').then(setConns).catch(() => {})
  useEffect(() => {
    load()
  }, [settings.exa_api_key_set, settings.groq_api_key_set])

  const connected = (id: string) => (id in CLI_STEPS ? !!conns?.[id as keyof typeof CLI_STEPS].logged_in : id === 'exa' ? settings.exa_api_key_set : id === 'groq' ? settings.groq_api_key_set : id === 'moodle' ? settings.moodle_connected : false)
  const shown = TILES.filter((t) => (cat === 'alle' || t.cat === cat) && `${t.name} ${t.meta}`.toLowerCase().includes(query.toLowerCase()))
  const groups: [string, Tile[]][] = [
    ['Verbunden', shown.filter((t) => !t.soon && connected(t.id))],
    ['Verfügbar', shown.filter((t) => !t.soon && !connected(t.id))],
    ['Bald', shown.filter((t) => t.soon)],
  ]
  const tile = open ? TILES.find((t) => t.id === open)! : null

  return (
    <>
      <div className="mb-6 flex flex-wrap items-center gap-2">
        <input className={`${field} w-56`} placeholder="Suchen" value={query} onChange={(e) => setQuery(e.target.value)} />
        {CATS.map(([id, label]) => (
          <button key={id} onClick={() => setCat(id)}
            className={`rounded-full border px-3 py-1 text-sm ${cat === id ? 'border-gray-900 bg-gray-900 text-white' : 'border-gray-300 bg-white hover:bg-gray-100'}`}>
            {label}
          </button>
        ))}
      </div>
      {groups.filter(([, tiles]) => tiles.length).map(([title, tiles]) => (
        <section key={title} className="mb-6">
          <p className="smallcaps mb-2 text-gray-500">{title}</p>
          <div className="grid grid-cols-[repeat(auto-fill,minmax(200px,1fr))] gap-3">
            {tiles.map((t) => (
              <button key={t.id} disabled={t.soon} onClick={() => setOpen(t.id)}
                className="flex flex-col gap-3 rounded-md bg-white p-3.5 text-left shadow-sm hover:ring-1 hover:ring-blue-600 disabled:cursor-default disabled:opacity-55 disabled:hover:ring-0">
                <span className="flex items-center gap-2.5">
                  <Mark tile={t} />
                  <span><span className="block font-medium">{t.name}</span><span className="smallcaps text-gray-500">{t.meta}</span></span>
                </span>
                <span className={`smallcaps flex items-center gap-1.5 ${connected(t.id) ? 'text-green-700' : 'text-gray-500'}`}>
                  <span className={`h-1.5 w-1.5 rounded-full ${t.soon ? 'border border-current' : 'bg-current'}`} />
                  {t.soon ? 'Bald' : connected(t.id) ? 'Verbunden' : 'Verbinden'}
                </span>
              </button>
            ))}
          </div>
        </section>
      ))}

      {tile && (
        <>
          <div className="fixed inset-0 z-40 bg-black/15" onClick={() => setOpen(null)} />
          <aside role="dialog" aria-label={tile.name} className="fixed inset-y-0 right-0 z-50 w-[420px] overflow-auto bg-white p-6 shadow-xl">
            <div className="mb-5 flex items-center gap-3">
              <Mark tile={tile} />
              <div><p className="text-xl">{tile.name}</p><p className="smallcaps text-gray-500">{tile.meta}</p></div>
              <button className={`${button} ml-auto`} onClick={() => setOpen(null)}>Schließen</button>
            </div>
            {tile.id in CLI_STEPS && conns && <CliSteps id={tile.id as keyof typeof CLI_STEPS} state={conns[tile.id as keyof typeof CLI_STEPS]} reload={load} toShares={toShares} />}
            {tile.id === 'exa' && (
              <div className="space-y-3">
                <ApiKey name="exa_api_key" isSet={settings.exa_api_key_set} placeholder="Exa-Schlüssel" onSaved={onSaved} />
                <p className="text-sm text-gray-600">Schlüssel auf dashboard.exa.ai · etwa 0,7 Cent pro Suche · Schalter „Internetsuche“ im Chat</p>
                <p className="border-t border-dotted border-gray-300 pt-3 text-sm text-gray-600">Sendet: deine Frage, solange die Internetsuche an ist.</p>
              </div>
            )}
            {tile.id === 'moodle' && <MoodleSteps tree={tree} reloadTree={reloadTree} settings={settings} onSaved={onSaved} />}
            {tile.id === 'groq' && (
              <div className="space-y-3">
                <ApiKey name="groq_api_key" isSet={settings.groq_api_key_set} placeholder="gsk_…" onSaved={onSaved} />
                <p className="text-sm text-gray-600">Schlüssel auf console.groq.com, dort „Zero Data Retention“ einschalten · danach bei wartenden Aufnahmen „Mit Groq abschreiben“</p>
                <p className="border-t border-dotted border-gray-300 pt-3 text-sm text-gray-600">Sendet: nur Aufnahmen, die du einzeln dafür auswählst. Vorlesungen nie.</p>
              </div>
            )}
          </aside>
        </>
      )}
    </>
  )
}

function Mark({ tile }: { tile: Tile }) {
  return <span className="grid h-9 w-9 shrink-0 place-items-center rounded-lg text-sm font-bold text-white" style={{ background: tile.color }}>{tile.mark}</span>
}

type Course = { id: number; name: string; module_id: number | null }

/** Moodle wie die offizielle Moodle-App anmelden (Link hinter „Weiter“ kopieren), dann Kurse den Modulen zuordnen. */
function MoodleSteps({ tree, reloadTree, settings, onSaved }: { tree: Tree; reloadTree: () => void; settings: Settings; onSaved: (s: Settings) => void }) {
  const [url, setUrl] = useState(settings.moodle_url)
  const [link, setLink] = useState('')
  const [started, setStarted] = useState(false)
  const [courses, setCourses] = useState<Course[] | null>(null)
  const [message, setMessage] = useState<string | null>(null)
  const refresh = () => api<Settings>('/settings').then(onSaved)
  const fail = (e: unknown) => setMessage((e as Error).message)
  const modules = tree.folders.filter((f) => f.parent_id === null && f.id !== tree.inbox).sort((a, b) => a.name.localeCompare(b.name, 'de'))
  useEffect(() => {
    if (settings.moodle_connected) api<Course[]>('/moodle/courses').then(setCourses, fail)
  }, [settings.moodle_connected])

  async function start() {
    setMessage(null)
    try {
      const { launch } = await send<{ launch: string }>('POST', '/connections/moodle/start', { url })
      window.open(launch, '_blank', 'noopener,noreferrer')
      setStarted(true)
    } catch (e) { fail(e) }
  }
  async function finish() {
    try {
      await send('POST', '/connections/moodle/finish', { link: link.trim() })
      setLink('')
      setStarted(false)
      await refresh()
    } catch (e) { fail(e) }
  }
  async function assign(course: Course, value: string) {
    const body = value === 'neu' ? { new_name: course.name } : { module_id: value ? Number(value) : null }
    try {
      const { module_id } = await send<{ module_id: number | null }>('PUT', `/moodle/courses/${course.id}`, body)
      setCourses((cs) => cs!.map((c) => (c.id === course.id ? { ...c, module_id } : c)))
      if (value === 'neu') reloadTree()
      await refresh()
    } catch (e) { fail(e) }
  }
  async function syncAll() {
    setMessage('Vivi schaut in Moodle nach …')
    try {
      setMessage(moodleResult(await send<MoodleResult>('POST', '/moodle/sync', {})))
      reloadTree()
    } catch (e) { fail(e) }
  }

  if (!settings.moodle_connected)
    return (
      <div className="space-y-3">
        <ol className="list-decimal space-y-3 pl-5 text-sm">
          <li>
            Adresse deines Uni-Moodle:
            <div className="mt-1.5 flex gap-2">
              <input className={`${field} min-w-0 flex-1`} placeholder="moodle.univie.ac.at" value={url} onChange={(e) => setUrl(e.target.value)} />
              <button className={primary} disabled={!url.trim()} onClick={start}>Anmelden</button>
            </div>
          </li>
          <li className={started ? '' : 'text-gray-500'}>
            Im Browser wie gewohnt anmelden. Auf der Seite mit „Weiter“ (bzw. „Continue“) nicht klicken, sondern
            <b> Rechtsklick → Link kopieren</b> und hier einfügen:
            <div className="mt-1.5 flex gap-2">
              <input type="password" aria-label="Link hinter Weiter" className={`${field} min-w-0 flex-1`} placeholder="moodlemobile://token=…"
                value={link} disabled={!started} onChange={(e) => setLink(e.target.value)} />
              <button className={primary} disabled={!started || !link.trim()} onClick={finish}>Verbinden</button>
            </div>
          </li>
        </ol>
        {message && <p className="text-sm text-red-700">{message}</p>}
        <p className="border-t border-dotted border-gray-300 pt-3 text-sm text-gray-600">Sendet: nur die Anmeldung an dein Moodle. Vivi holt Dateien, schickt aber nichts dorthin.</p>
      </div>
    )

  return (
    <div className="space-y-4">
      <p className="text-sm">Verbunden mit <b>{settings.moodle_site || settings.moodle_url}</b></p>
      <div>
        <p className="smallcaps mb-2 text-gray-500">Kurse → Module</p>
        {!courses && !message && <p className="text-sm text-gray-500">Lädt …</p>}
        <ul className="space-y-2">
          {courses?.map((c) => (
            <li key={c.id} className="grid gap-1">
              <span className="text-sm">{c.name}</span>
              <select className={field} value={c.module_id ?? ''} onChange={(e) => assign(c, e.target.value)}>
                <option value="">Nicht abrufen</option>
                {modules.map((m) => <option key={m.id} value={m.id}>{m.name}</option>)}
                <option value="neu">Neues Modul „{c.name}“</option>
              </select>
            </li>
          ))}
        </ul>
      </div>
      <div className="flex gap-2">
        <button className={primary} disabled={!courses?.some((c) => c.module_id)} onClick={syncAll}>Alles Neue holen</button>
        <button className={button} onClick={() => send('DELETE', '/connections/moodle').then(refresh, fail)}>Trennen</button>
      </div>
      {message && <p role="status" className="text-sm text-gray-600">{message}</p>}
      <p className="border-t border-dotted border-gray-300 pt-3 text-sm text-gray-600">
        Holt nur Dateien, die Vivi noch nie geholt hat; was du löschst, kommt nicht wieder. Einzeln im Modul: „Neu aus Moodle“.
      </p>
    </div>
  )
}

// Cloud-Modelle über die CLI des Anbieters mit ihrem eigenen Abo (providers.CliProvider): installieren, anmelden, freigeben
const CLI_STEPS = {
  claude: { tool: 'Claude Code', install: 'curl -fsSL https://claude.ai/install.sh | bash', note: '', login: 'Mit deinem Claude-Abo anmelden' },
  gemini: { tool: 'die Gemini CLI', install: 'npm install -g @google/gemini-cli', note: 'Braucht Node.js (nodejs.org). ', login: 'Mit deinem Google-Konto anmelden' },
  chatgpt: { tool: 'die Codex CLI', install: 'curl -fsSL https://chatgpt.com/codex/install.sh | sh', note: '', login: 'Mit deinem ChatGPT-Abo anmelden' },
}

function CliSteps({ id, state, reload, toShares }: { id: keyof typeof CLI_STEPS; state: { installed: boolean; logged_in: boolean }; reload: () => void; toShares: () => void }) {
  const [error, setError] = useState<string | null>(null)
  const cli = CLI_STEPS[id]
  const step = !state.installed ? 0 : !state.logged_in ? 1 : 2
  const steps: [string, ReactNode][] = [
    [`${cli.tool[0].toUpperCase()}${cli.tool.slice(1)} installieren`, (
      <>
        <code className="my-1.5 block rounded bg-gray-100 px-2 py-1.5 text-xs">{cli.install}</code>
        <span className="text-sm text-gray-600">{cli.note}Im Programm „Terminal“ einfügen, dann Vivi neu öffnen.</span>
        <div className="mt-2 flex gap-2">
          <button className={button} onClick={() => copyText(cli.install)}>Kopieren</button>
          <button className={button} onClick={reload}>Erneut prüfen</button>
        </div>
      </>
    )],
    [cli.login, (
      <div className="mt-2 flex gap-2">
        <button className={primary} onClick={() => send('POST', `/connections/${id}/login`).catch((e) => setError(e.message))}>Anmelden</button>
        <button className={button} onClick={reload}>Erneut prüfen</button>
      </div>
    )],
    ['Ordner freigeben', <button className={`${button} mt-2`} onClick={toShares}>Zu den Freigaben</button>],
  ]
  return (
    <>
      <ol className="space-y-4">
        {steps.map(([title, body], i) => (
          <li key={title} className="grid grid-cols-[28px_1fr] gap-2.5">
            <span className={`grid h-6 w-6 place-items-center rounded-full border text-xs ${i < step ? 'border-green-700 bg-green-700 text-white' : i === step ? 'border-blue-600 bg-blue-600 text-white' : 'border-gray-300'}`}>
              {i < step ? '✓' : i + 1}
            </span>
            <div><p className="font-medium">{title}</p>{i === step && body}</div>
          </li>
        ))}
      </ol>
      {error && <p className="mt-3 text-sm text-red-700">{error}</p>}
      <p className="mt-5 border-t border-dotted border-gray-300 pt-3 text-sm text-gray-600">Sendet: Ausschnitte aus freigegebenen Ordnern und deine Frage.</p>
    </>
  )
}

/** Freigaben pro Anbieter (FEL-185): Modul an/aus, Unterordner erben oder weichen ab (folders.freigabe: null = wie darüber). */
function Shares({ tree, anbieter, ask, reloadTree }: {
  tree: Tree; anbieter: Record<string, string>; ask: ReturnType<typeof useDialog>['ask']; reloadTree: () => void
}) {
  const [prov, setProv] = useState(Object.keys(anbieter)[0])
  const [openIds, setOpenIds] = useState<number[]>([])
  const folders = tree.folders.filter((f) => f.id !== tree.inbox)
  const modules = folders.filter((f) => f.parent_id === null).sort((a, b) => a.name.localeCompare(b.name, 'de'))
  const shared = (f: Folder) => effectiveShare(folders, f).includes(prov)
  const name = (key: string) => anbieter[key].split(' (')[0]

  /** Ordner auf an/aus stellen; gleicht er danach seinem Elternordner, erbt er wieder (null). */
  const target = (f: Folder, on: boolean): string[] | null => {
    const parent = f.parent_id === null ? null : folders.find((x) => x.id === f.parent_id)
    const now = effectiveShare(folders, f)
    const next = on ? [...new Set([...now, prov])] : now.filter((k) => k !== prov)
    const inherited = parent ? effectiveShare(folders, parent) : []
    return parent && [...next].sort().join() === [...inherited].sort().join() ? null : next
  }
  async function confirm(f: Folder) {
    return (await ask({
      title: `„${f.name}“ für ${name(prov)} freigeben?`,
      message: `${name(prov)} bekommt bei Fragen passende Ausschnitte aus diesem Ordner, mit Dateinamen. Schon Gesendetes lässt sich nicht zurückholen.`,
      confirm: 'Freigeben',
    })) !== null
  }
  async function toggleModule(m: Folder) {
    const on = !descendants(folders, m.id).concat(m).some(shared)
    if (on && !(await confirm(m))) return
    const others = effectiveShare(folders, m).filter((k) => k !== prov)
    const moduleNext = on ? [...others, prov] : others
    await send('PATCH', `/folders/${m.id}`, { freigabe: moduleNext })
    // Abweichungen der Unterordner für diesen Anbieter aufheben: das ganze Modul folgt dem Schalter;
    // bleibt danach nichts Eigenes übrig (gleich wie das Modul), erbt der Ordner wieder
    for (const d of descendants(folders, m.id).filter((x) => x.freigabe !== null && x.freigabe.includes(prov) !== on)) {
      const rest = d.freigabe!.filter((k) => k !== prov)
      const next = on ? [...rest, prov] : rest
      await send('PATCH', `/folders/${d.id}`, { freigabe: [...next].sort().join() === [...moduleNext].sort().join() ? null : next })
    }
    reloadTree()
  }
  async function toggleFolder(f: Folder) {
    const on = !shared(f)
    if (on && !(await confirm(f))) return
    await send('PATCH', `/folders/${f.id}`, { freigabe: target(f, on) })
    reloadTree()
  }

  const all = folders.length
  const seen = folders.filter(shared).length
  return (
    <>
      <div className="mb-4 flex items-center gap-4">
        <Seg value={prov} options={Object.keys(anbieter).map((k) => [k, name(k)])} onChange={setProv} />
        <span className="text-gray-600">{seen ? `${name(prov)} sieht ${seen} von ${all} Ordnern` : `${name(prov)} sieht nichts`}</span>
      </div>
      <Group>
        {modules.map((m) => {
          const subs = descendants(folders, m.id)
          const n = subs.concat(m).filter(shared).length
          const state = n === 0 ? 'off' : n === subs.length + 1 ? 'on' : 'part'
          const open = openIds.includes(m.id)
          return (
            <div key={m.id} className="border-b border-dotted border-gray-300 last:border-0">
              <div className="flex items-center gap-2.5 px-4 py-2.5">
                <button aria-label={open ? 'Zuklappen' : 'Aufklappen'} disabled={!subs.length}
                  className={`w-5 text-gray-500 transition-transform disabled:opacity-0 ${open ? 'rotate-90' : ''}`}
                  onClick={() => setOpenIds(open ? openIds.filter((id) => id !== m.id) : [...openIds, m.id])}>▸</button>
                <span className="font-medium">{m.name}</span>
                {subs.length > 0 && <span className="smallcaps text-gray-500">{subs.filter(shared).length}/{subs.length}</span>}
                <span className="ml-auto"><Toggle label={`${m.name} freigeben`} on={state === 'on'} part={state === 'part'} onChange={() => toggleModule(m)} /></span>
              </div>
              {open && subs.map((f) => {
                const depth = folders.filter((x) => descendants(folders, x.id).some((d) => d.id === f.id)).length
                return (
                  <div key={f.id} className="flex items-center gap-2.5 border-t border-dotted border-gray-300 py-2.5 pr-4" style={{ paddingLeft: 16 + depth * 24 }}>
                    <span>{f.name}</span>
                    {f.freigabe !== null && (
                      <>
                        <span className="tag text-blue-700">abweichend</span>
                        <button className="text-xs text-gray-500 underline" onClick={() => send('PATCH', `/folders/${f.id}`, { freigabe: null }).then(reloadTree)}>wie darüber</button>
                      </>
                    )}
                    <span className="ml-auto"><Toggle label={`${f.name} freigeben`} on={shared(f)} onChange={() => toggleFolder(f)} /></span>
                  </div>
                )
              })}
            </div>
          )
        })}
      </Group>
      <p className="text-sm text-gray-600">Eingang bleibt immer lokal.</p>
    </>
  )
}

/** Geheimer Schlüssel: wird gespeichert, aber nie zurückgegeben (nur ob einer gesetzt ist). */
function ApiKey({ name, isSet, placeholder, onSaved }: { name: 'groq_api_key' | 'exa_api_key'; isSet: boolean; placeholder: string; onSaved: (s: Settings) => void }) {
  const [key, setKey] = useState('')
  const [message, setMessage] = useState('')
  const save = (value: string) =>
    send<Settings>('PUT', '/settings', { [name]: value }).then(
      (s) => {
        onSaved(s)
        setKey('')
        setMessage(value ? 'Gespeichert.' : 'Entfernt.')
      },
      (e) => setMessage((e as Error).message),
    )
  return (
    <div>
      <div className="flex gap-2">
        <input type="password" aria-label="Schlüssel" className={`${field} min-w-0 flex-1`} value={key}
          placeholder={isSet ? 'gespeichert (zum Ändern neu eingeben)' : placeholder} onChange={(e) => setKey(e.target.value)} />
        <button className={primary} disabled={!key.trim()} onClick={() => save(key.trim())}>Speichern</button>
        {isSet && <button className={button} onClick={() => save('')}>Entfernen</button>}
      </div>
      {message && <p role="status" className="mt-1 text-sm text-gray-600">{message}</p>}
    </div>
  )
}

function Privacy({ settings, onSaved }: { settings: Settings; onSaved: (s: Settings) => void }) {
  const [events, setEvents] = useState<TrackedEvent[] | null>(null)
  useEffect(() => {
    api<TrackedEvent[]>('/events?limit=50').then(setEvents, () => setEvents([]))
  }, [settings.telemetry])
  const time = (ts: number) => new Date(ts * 1000).toLocaleString('de-DE', { dateStyle: 'short', timeStyle: 'short' })
  return (
    <>
      <Group title="Statistik">
        <Row label="Anonyme Nutzungsstatistik" hint="einmal am Tag an PostHog (EU), nur Zahlen und feste Werte">
          <Toggle label="Anonyme Nutzungsstatistik" on={settings.telemetry === true} onChange={(telemetry) => send<Settings>('PUT', '/settings', { telemetry }).then(onSaved)} />
        </Row>
        <details className="px-4 pb-3">
          <summary className="cursor-pointer py-2 text-gray-600">Was wird gesendet?</summary>
          <StatsInfo />
          {events?.length ? (
            <ul className="mt-2 max-h-72 space-y-1 overflow-auto rounded-md bg-gray-50 p-3 font-mono text-xs">
              {events.map((e, i) => (
                <li key={i}>
                  <span className="text-gray-500">{time(e.ts)}</span> <span className="font-semibold">{e.name}</span> {JSON.stringify(e.props)}{' '}
                  <span className="text-gray-500">{e.sent ? '✓ gesendet' : '· wartet'}</span>
                </li>
              ))}
            </ul>
          ) : (
            <p className="mt-2 text-sm text-gray-600">{settings.telemetry ? 'Noch nichts gezählt.' : 'Aus: Vivi zählt nichts mit.'}</p>
          )}
        </details>
      </Group>
      <Group title="Deine Daten">
        <Row label="Ordner" hint="zum Sichern den ganzen Ordner kopieren">
          <code className="rounded bg-gray-100 px-2 py-1 text-sm">{settings.data_dir}</code>
        </Row>
      </Group>
    </>
  )
}

const KATEGORIEN: [Memory['kategorie'], string][] = [
  ['studium', 'Studium'], ['termin', 'Termine'], ['lernstil', 'Wie du lernst'], ['schwierigkeit', 'Was dir schwerfällt'], ['profil', 'Über dich'],
]

/** Erinnerungen (FEL-189): alles sichtbar, bearbeitbar, löschbar; Vivi gibt sie jedem Chat-Modell mit. */
function Memories({ settings, onSaved, modules, ask }: {
  settings: Settings; onSaved: (s: Settings) => void; modules: Folder[]; ask: ReturnType<typeof useDialog>['ask']
}) {
  const [items, setItems] = useState<Memory[]>([])
  const [text, setText] = useState('')
  const [editing, setEditing] = useState<{ id: number; text: string } | null>(null)
  const [error, setError] = useState<string | null>(null)
  const load = () => api<Memory[]>('/memories').then(setItems).catch((e) => setError(e.message))
  useEffect(() => {
    load()
  }, [])
  const put = (changes: Partial<Settings>) => send<Settings>('PUT', '/settings', changes).then(onSaved)
  const patch = (id: number, body: object) => send('PATCH', `/memories/${id}`, body).then(load).catch((e) => setError(e.message))
  const add = () => text.trim() && send('POST', '/memories', { text: text.trim() }).then(() => { setText(''); load() }).catch((e) => setError(e.message))
  const saveEdit = () => {
    if (editing && editing.text.trim()) patch(editing.id, { text: editing.text.trim() })
    setEditing(null)
  }
  async function forgetAll() {
    if ((await ask({ title: 'Alle Erinnerungen löschen?', message: 'Vivi vergisst alles, was sie sich über dich gemerkt hat. Das lässt sich nicht rückgängig machen.', confirm: 'Alle löschen', danger: true })) === null) return
    await send('DELETE', '/memories')
    load()
  }
  const proposals = items.filter((m) => m.status === 'vorschlag')

  return (
    <>
      <Group>
        <Row label="Erinnerungen benutzen" hint="Vivi gibt sie jedem Modell mit, lokal und in der Cloud">
          <Toggle label="Erinnerungen benutzen" on={settings.memory} onChange={(memory) => put({ memory })} />
        </Row>
        {settings.memory && <>
          <Row label="Selbst merken" hint="Liest dafür nur deine eigenen Nachrichten, immer auf diesem Rechner">
            <Seg value={settings.memory_auto} options={[['aus', 'Aus'], ['fragen', 'Erst fragen'], ['automatisch', 'Automatisch']]}
              onChange={(memory_auto) => put({ memory_auto })} />
          </Row>
          <Row label="Auch an Cloud-Modelle" hint="Claude, Gemini, ChatGPT; einzelne Erinnerungen kannst du auf „nur lokal“ stellen">
            <Toggle label="Erinnerungen auch an Cloud-Modelle" on={settings.memory_cloud} onChange={(memory_cloud) => put({ memory_cloud })} />
          </Row>
        </>}
      </Group>

      <div className="mb-5 flex gap-2">
        <input className={`${field} flex-1`} maxLength={300} value={text} placeholder="Zum Beispiel: Ich schreibe am 3. Februar Statistik."
          aria-label="Neue Erinnerung" onChange={(e) => setText(e.target.value)} onKeyDown={(e) => e.key === 'Enter' && add()} />
        <button className={primary} disabled={!text.trim()} onClick={add}>Merken</button>
      </div>
      {error && <p className="mb-3 text-sm text-red-700">{error}</p>}

      {proposals.length > 0 && (
        <Group title="Vorschläge">
          {proposals.map((m) => (
            <Row key={m.id} label={m.text}>
              <button className={primary} onClick={() => patch(m.id, { status: 'aktiv' })}>Merken</button>
              <button className={button} onClick={() => send('DELETE', `/memories/${m.id}`).then(load)}>Verwerfen</button>
            </Row>
          ))}
        </Group>
      )}

      {items.length === 0 && <p className="mb-5 text-gray-600">Noch keine Erinnerungen. Schreib im Chat „Merk dir …“ oder trag oben etwas ein.</p>}
      {KATEGORIEN.map(([kat, title]) => {
        const list = items.filter((m) => m.kategorie === kat && m.status === 'aktiv')
        return list.length > 0 && (
          <Group key={kat} title={title}>
            {list.map((m) => (
              <div key={m.id} className="flex flex-wrap items-center gap-3 border-b border-dotted border-gray-300 px-4 py-2.5 last:border-0">
                {editing?.id === m.id ? (
                  <input autoFocus className={`${field} min-w-60 flex-1`} maxLength={300} value={editing.text} aria-label="Erinnerung bearbeiten"
                    onChange={(e) => setEditing({ id: m.id, text: e.target.value })} onBlur={saveEdit}
                    onKeyDown={(e) => { if (e.key === 'Enter') saveEdit(); if (e.key === 'Escape') setEditing(null) }} />
                ) : (
                  <button className="min-w-60 flex-1 text-left" title="Klicken zum Bearbeiten" onClick={() => setEditing({ id: m.id, text: m.text })}>
                    {m.text}
                    {m.quelle === 'chat' && <span className="ml-2 text-xs text-gray-500">selbst gemerkt</span>}
                  </button>
                )}
                <select className="rounded-md border border-gray-300 bg-white px-2 py-1 text-sm" aria-label="Gilt für" value={m.module_id ?? ''}
                  onChange={(e) => patch(m.id, e.target.value ? { module_id: Number(e.target.value) } : { clear_module: true })}>
                  <option value="">Überall</option>
                  {modules.map((f) => <option key={f.id} value={f.id}>{f.name}</option>)}
                </select>
                <label className="flex items-center gap-1.5 text-sm text-gray-600" title="Geht nie an Claude, Gemini oder ChatGPT">
                  <input type="checkbox" checked={m.nur_lokal} onChange={(e) => patch(m.id, { nur_lokal: e.target.checked })} />nur lokal
                </label>
                <label className="flex items-center gap-1.5 text-sm text-gray-600" title="Immer mitgeben, auch wenn es sehr viele Erinnerungen sind">
                  <input type="checkbox" checked={m.angepinnt} onChange={(e) => patch(m.id, { angepinnt: e.target.checked })} />immer
                </label>
                <button className="px-1 text-gray-400 hover:text-red-700" aria-label={`„${m.text}“ löschen`}
                  onClick={() => send('DELETE', `/memories/${m.id}`).then(load)}>✕</button>
              </div>
            ))}
          </Group>
        )
      })}

      {items.length > 0 && (
        <div className="flex gap-2">
          <a className={button} href={rawApiUrl('/memories/export')} download="vivi-erinnerungen.json">Exportieren</a>
          <button className={button} onClick={forgetAll}>Alle löschen</button>
        </div>
      )}
    </>
  )
}

function Group({ title, children }: { title?: string; children: ReactNode }) {
  return (
    <section className="mb-5 rounded-md bg-white shadow-sm">
      {title && <p className="smallcaps px-4 pt-3 text-gray-500">{title}</p>}
      {children}
    </section>
  )
}

function Row({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return (
    <div className="flex flex-wrap items-center gap-3 border-b border-dotted border-gray-300 px-4 py-3 last:border-0">
      <div className="min-w-40 flex-1">
        <span>{label}</span>
        {hint && <span className="block text-sm text-gray-500">{hint}</span>}
      </div>
      {children}
    </div>
  )
}

function Toggle({ label, on, part = false, onChange }: { label: string; on: boolean; part?: boolean; onChange: (on: boolean) => void }) {
  return (
    <button role="switch" aria-checked={part ? 'mixed' : on} aria-label={label} onClick={() => onChange(!on)}
      className={`relative h-[22px] w-[38px] shrink-0 rounded-full transition-colors ${on ? 'bg-blue-600' : part ? 'bg-blue-300' : 'bg-gray-300'}`}>
      <span className={`absolute top-[3px] h-4 w-4 rounded-full bg-white transition-all ${on ? 'left-[19px]' : part ? 'left-[11px]' : 'left-[3px]'}`} />
    </button>
  )
}

function Seg<T extends string>({ value, options, onChange }: { value: T; options: [T, string][]; onChange: (v: T) => void }) {
  return (
    <div className="inline-flex rounded bg-gray-200 p-0.5">
      {options.map(([id, label]) => (
        <button key={id} onClick={() => onChange(id)} aria-pressed={value === id}
          className={`rounded-sm px-3 py-1 text-sm ${value === id ? 'bg-gray-900 text-white' : 'hover:bg-gray-100'}`}>
          {label}
        </button>
      ))}
    </div>
  )
}
