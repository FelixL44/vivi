import { useCallback, useEffect, useRef, useState } from 'react'
import { api, byName, filesFromDrop, quoteOf, roughly, send, track, uploadAll, type CardSource, type FileItem, type Settings, type Status, type Tree, type Upload } from './api'
import { Cards } from './Cards'
import { unseen, useAnswering } from './answers'
import { Chat } from './Chat'
import { useDialog } from './Dialog'
import { Feedback, type Question } from './Feedback'
import { button, Files } from './Files'
import { Glossary } from './Glossary'
import { Inbox } from './Inbox'
import { Notes } from './Notes'
import { Notebooks } from './Notebooks'
import { Hint, Onboarding, TOUR_VERSION, type Stage } from './Onboarding'
import { Quiz } from './Quiz'
import { setSound } from './reward'
import { Search } from './Search'
import { SettingsPage, type SettingsSection } from './Settings'
import { Viewer } from './Viewer'
import { UpdateBanner } from './Updates'
import { Icon } from './Icon'

export type View = 'files' | 'chat' | 'learn' | 'settings' | 'search' | 'inbox' | 'notebooks'
const VIEWS: [View, string, string][] = [
  ['files', 'Dateien', 'Dateien'],
  ['chat', 'Chat', 'Chat'],
  ['learn', 'Lernen', 'Lernen: Karteikarten, Abfrage und Glossar'],
  ['settings', 'Einstellungen', 'Einstellungen'],
]
export type LearnTab = 'cards' | 'quiz' | 'glossary'
// Bereichsnamen der Nutzungsdaten (telemetry.AREA)
const AREAS: Record<View | LearnTab, string> = {
  files: 'dateien', chat: 'chat', learn: 'lernen', settings: 'einstellungen', search: 'suche', inbox: 'eingang', notebooks: 'notebooks',
  cards: 'karten', quiz: 'abfrage', glossary: 'glossar',
}  // prettier-ignore
const LEARN_TABS: [LearnTab, string][] = [
  ['cards', 'Karteikarten'],
  ['quiz', 'Frag mich ab'],
  ['glossary', 'Glossar'],
]

export default function App() {
  const [tree, setTree] = useState<Tree>({ inbox: null, folders: [], files: [] })
  const [status, setStatus] = useState<Status | null>(null)
  const [settings, setSettings] = useState<Settings | null>(null)
  const [view, setView] = useState<View>('files')
  const [settingsSection, setSettingsSection] = useState<SettingsSection>('allgemein')
  const [learnTab, setLearnTab] = useState<LearnTab>('cards')
  const [quizChoice, setQuizChoice] = useState(true) // Multiple Choice: auf älteren Laptops eine Minute schneller je Frage
  const [query, setQuery] = useState('')
  const [onboarding, setOnboarding] = useState<Stage | null>(null)
  const [moduleId, setModuleId] = useState<number | null>(null) // im Chat: null = alle Module
  const [chatFile, setChatFile] = useState<number | null>(null)
  const [viewing, setViewing] = useState<{ file: { id: number; name: string }; page?: number | null; quote?: string } | null>(null)
  const [writing, setWriting] = useState<{ file: { id: number; name: string }; slides: FileItem | null; slideFiles: FileItem[] } | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [dropTarget, setDropTarget] = useState(false)
  const [feedback, setFeedback] = useState<Question | null>(null) // Vivi fragt nach
  const [claudeReady, setClaudeReady] = useState(false)
  const [chatBusy, setChatBusy] = useState(false)
  const answering = useAnswering() || chatBusy // Chat-Antwort läuft, auch wenn gerade ein anderer Bereich offen ist
  const { ask, dialog } = useDialog()
  const lastCounts = useRef('')

  const load = useCallback(() => api<Tree>('/tree').then((t) => (setTree(t), t)), [])
  useEffect(() => {
    load().catch((e) => setError(e.message))
    api<Settings>('/settings')
      .then((s) => {
        setSettings(s)
        if (!s.onboarded) setOnboarding('hello') // erster Start: Vivi stellt sich vor
        else if (s.telemetry === null) setOnboarding('consent') // nach einem Update: einmal nach der Statistik fragen
        else if (s.updates_managed && s.auto_updates === null) setOnboarding('updates') // erste Mac-App nach ZIP: einmal fragen
        else if (s.tour_version < TOUR_VERSION) setOnboarding('news') // nach einem Update: einmal die neuen Schritte des Rundgangs
        else askFeedback('start')
      })
      .catch((e) => setError(e.message))
  }, [load])

  useEffect(() => {
    if (settings) setSound(settings.sound)
  }, [settings])

  // Ob Claude verbunden ist (für „Für Claude freigeben“); beim Öffnen von Dateien, damit eine neue Verbindung gleich zählt
  useEffect(() => {
    if (view === 'files') api<{ claude: { logged_in: boolean } }>('/connections').then((c) => setClaudeReady(c.claude.logged_in), () => {})
  }, [view])

  const theme = settings?.theme ?? 'light'
  useEffect(() => {
    const system = matchMedia('(prefers-color-scheme: dark)')
    const apply = () => (document.documentElement.dataset.theme = theme === 'system' ? (system.matches ? 'dark' : 'light') : theme)
    apply()
    system.addEventListener('change', apply)
    return () => system.removeEventListener('change', apply)
  }, [theme])

  // Status alle 2 s; sobald sich etwas ändert (Datei fertig, Fehler), den Baum neu laden
  useEffect(() => {
    const poll = () =>
      api<Status>('/status')
        .then((s) => {
          setStatus(s)
          const counts = JSON.stringify(s.counts)
          if (counts !== lastCounts.current) {
            lastCounts.current = counts
            load()
          }
        })
        .catch((e) => setStatus({ counts: {}, problem: e.message, offline: true }))
    poll()
    const timer = setInterval(poll, 2000)
    return () => clearInterval(timer)
  }, [load])

  // Welche Bereiche sie nutzt; der Rundgang zählt nicht mit
  useEffect(() => {
    if (!onboarding) track('view_opened', { bereich: AREAS[view === 'learn' ? learnTab : view] })
  }, [view, learnTab, onboarding])

  // Abstürze der Oberfläche nur als Code (die Meldungen können Inhalte enthalten)
  useEffect(() => {
    const crashed = () => track('error', { code: 'oberflaeche_absturz', ort: 'oberflaeche' })
    window.addEventListener('error', crashed)
    window.addEventListener('unhandledrejection', crashed)
    return () => {
      window.removeEventListener('error', crashed)
      window.removeEventListener('unhandledrejection', crashed)
    }
  }, [])

  // Modelle vorladen, sobald Chat oder Lernen offen ist: das erste Laden kostet sonst bis zu einer Minute
  useEffect(() => {
    if (view === 'chat' || view === 'learn') send('POST', '/warmup', { folder_id: moduleId, learn: view === 'learn' }).catch(() => {})
  }, [view, moduleId])

  const modules = tree.folders.filter((f) => f.parent_id === null && f.id !== tree.inbox).sort(byName)
  const fachOf = (id: number | null) => { const f = modules.find((m) => m.id === id)?.fach; return f ? settings?.faecher[f] ?? undefined : undefined }
  const inboxCount = tree.files.filter((f) => f.folder_id === tree.inbox).length
  const fileModule = modules.find((m) => m.id === moduleId) ?? modules[0]

  /** Ob Vivi jetzt nach Rückmeldung fragt, entscheidet das Backend (höchstens 1× pro Woche). */
  function askFeedback(trigger: 'start' | 'runde') {
    send<{ question: Question | null }>('POST', '/feedback/prompt', { trigger }).then((r) => r.question && setFeedback(r.question), () => {})
  }

  /** Bereich wechseln und dabei das sichtbare Modul mitnehmen: Dateien und Notebooks zeigen ohne Wahl das erste. */
  function show(next: View) {
    if (fileModule && (view === 'files' || view === 'notebooks')) setModuleId(fileModule.id)
    // Läuft (oder wartet ungesehen) eine Antwort, führt „Chat“ zu ihr zurück
    const answer = next === 'chat' && view !== 'chat' ? unseen((a) => a.notebookId === null) : undefined
    if (answer && (answer.moduleId === null || tree.folders.some((f) => f.id === answer.moduleId))) setModuleId(answer.moduleId)
    setChatFile(null)
    setView(next)
  }

  function openAll() {
    setChatFile(null)
    setModuleId(null)
    setView('chat')
  }

  async function run(action: () => Promise<unknown>) {
    setError(null)
    try {
      await action()
    } catch (e) {
      setError((e as Error).message)
      track('error', { code: 'aktion_fehlgeschlagen', ort: view === 'files' || view === 'inbox' ? 'dateien' : 'sonst' })
    }
    await load().catch(() => {})
  }

  // Schalter im Chat: sofort umlegen, bei einem Fehler den gespeicherten Stand zurückholen
  function saveSetting(change: Partial<Settings>) {
    setSettings((s) => s && { ...s, ...change })
    send<Settings>('PUT', '/settings', change).then(setSettings, (e) => {
      setError(e.message)
      api<Settings>('/settings').then(setSettings)
    })
  }

  const setFastMode = (on: boolean) => saveSetting({ fast_mode: on })
  const shortAnswers = { on: settings?.short_answers ?? false, set: (on: boolean) => saveSetting({ short_answers: on }) }
  const web = settings?.exa_api_key_set ? { on: settings.web_search, set: (on: boolean) => saveSetting({ web_search: on }) } : undefined

  function openNote(file: { id: number; name: string }) {
    setWriting({ file, slides: null, slideFiles: [] })
    load().catch((e) => setError(e.message))
  }

  async function upload(folderId: number | null, items: Upload[], ziel: 'modul' | 'eingang' | 'neues_modul' = 'modul') {
    if (!items.length) return
    const endungen = items.map((i) => i.path.split('.').at(-1)!.toLowerCase()) // nur die Endung, nie der Name
    track('files_added', { anzahl: items.length, endungen, mb: items.reduce((n, i) => n + i.file.size, 0) / 2 ** 20, ziel })
    setBusy(`Lade hoch … 0 von ${items.length}`)
    await run(() => uploadAll(folderId, items, (done) => setBusy(`Lade hoch … ${done} von ${items.length}`)))
    setBusy(null)
  }

  async function newModule() {
    const name = await ask({ title: 'Neues Modul', message: 'z. B. „Entwicklungspsychologie“', input: '', confirm: 'Anlegen' })
    if (name) await run(async () => setModuleId((await send<{ id: number }>('POST', '/folders', { name })).id))
  }

  /** Lose Dateien in den Eingang; ein Ordner darin wird flach abgelegt. */
  async function toInbox(items: Upload[]) {
    if (!items.length) return
    const inbox = await send<{ id: number }>('POST', '/inbox').catch((e: Error) => (setError(e.message), null))
    if (!inbox) return
    await upload(inbox.id, items.map((i) => ({ ...i, path: i.path.split('/').at(-1)! })), 'eingang')
    setView('inbox')
  }

  function dropOnModules(e: React.DragEvent) {
    e.preventDefault()
    setDropTarget(false)
    filesFromDrop(e.dataTransfer).then(async (dropped) => {
      const items = dropped.filter((i) => i.path.includes('/')) // Dateien in Ordnern: der Ordner wird das Modul
      await toInbox(dropped.filter((i) => !i.path.includes('/')))
      if (items.length) await upload(null, items, 'neues_modul')
      if (!items.length) return
      const name = items[0].path.split('/')[0]
      const created = (await load()).folders.find((f) => f.parent_id === null && f.name === name)
      if (created) {
        setModuleId(created.id)
        setView('files')
      }
    })
  }

  const name = settings?.user_name ?? ''
  // Mit Text der Fundstelle (Chat, Suche) markiert der Viewer die Stelle; Karten und Glossar kennen nur die Seite
  const openSource = (s: CardSource & { text?: string; url?: string }, herkunft: string, position?: number) => {
    if (s.url) { // Fundstelle aus der Internetsuche: im Browser (das App-Fenster öffnet externe Seiten im Standardbrowser)
      track('source_clicked', { herkunft: 'internet', position })
      window.open(s.url, '_blank', 'noopener,noreferrer')
      return
    }
    track('source_clicked', { herkunft, position })
    setViewing({ file: { id: s.file_id, name: s.file }, page: s.page, quote: s.text ? quoteOf(s.text) : undefined })
  }
  const counts = status?.counts ?? {}
  const working = (counts.pending ?? 0) + (counts.processing ?? 0)
  const transcribing = status?.transcribing
  const noModule = view === 'search' || view === 'inbox' || view === 'settings' // gehören zu keinem Modul
  const selected = noModule ? undefined : view === 'chat' || view === 'learn' ? moduleId : fileModule?.id
  // Zeile der Seitenleiste wie die Metadaten-Zeilen auf stripe.dev: gepunktete Trennlinie, aktiv = violetter Balken links
  const row = (active: boolean) =>
    `flex w-full items-center gap-2 border-b border-dotted border-gray-400 px-2 py-2 text-left text-sm ${active ? 'bg-blue-50 font-medium text-blue-800 shadow-[inset_2px_0_0_var(--color-blue-600)]' : 'hover:bg-gray-100'}`
  const moduleButton = (id: number | null, label: string) => (
    <button
      key={id ?? 'alle'}
      onClick={() => {
        setChatFile(null)
        setModuleId(id)
        if (noModule) setView('files')
      }}
      aria-current={id === selected}
      className={`${row(id === selected)} truncate`}
    >
      {label}
    </button>
  )

  return (
    <div className="flex h-screen bg-gray-50 text-gray-900">
      <aside className="flex w-64 shrink-0 flex-col border-r border-gray-300 bg-gray-50">
        {/* Georgia Pro, wo installiert (Microsoft-Schrift, darf nicht mitgeliefert werden); sonst das fast gleiche Georgia */}
        <p className="px-5 pt-4 pb-3 text-3xl font-bold" style={{ fontFamily: '"Georgia Pro", Georgia, serif' }}>
          <span className="text-[#7845CC]">Vivi</span>
          <span className="text-[#00F5D4]">.</span>
        </p>
        <nav aria-label="Bereiche" className="mb-4 flex gap-0.5 px-3">
          {VIEWS.map(([v, label, title]) => (
            <button
              key={v}
              data-tour={`nav-${v}`}
              onClick={() => show(v)}
              aria-current={v === view}
              aria-label={title}
              title={title}
              className={`rounded-sm px-2 py-1.5 ${v === 'settings' ? 'flex items-center' : 'smallcaps flex-1'} ${v === view ? 'bg-gray-900 text-white' : 'bg-gray-900/5 hover:bg-mint hover:text-ink'}`}
            >
              {v === 'settings' ? <Icon name="settings" scale={1} /> : label}
            </button>
          ))}
        </nav>
        <form
          role="search"
          data-tour="search"
          className="mb-4 px-3"
          onSubmit={(e) => {
            e.preventDefault()
            const q = String(new FormData(e.currentTarget).get('q') ?? '').trim()
            if (!q) return
            setQuery(q)
            show('search')
          }}
        >
          <input
            name="q"
            type="search"
            placeholder="In allen Unterlagen suchen"
            aria-label="In allen Unterlagen suchen"
            className="w-full rounded-sm border border-gray-300 bg-white px-3 py-1.5 text-sm focus:outline-2 focus:outline-blue-600"
          />
        </form>
        <div className="mx-3 mb-6 border-t border-dotted border-gray-400">
          <button
            onClick={() => show('inbox')}
            onDragOver={(e) => e.preventDefault()}
            onDrop={(e) => {
              e.preventDefault()
              filesFromDrop(e.dataTransfer).then(toInbox)
            }}
            aria-current={view === 'inbox'}
            className={row(view === 'inbox')}
          >
            <Icon name="inbox" /> Eingang
            {inboxCount > 0 && <span className="ml-auto rounded-sm bg-blue-600 px-1.5 py-0.5 font-mono text-[11px] leading-none text-white">{inboxCount}</span>}
          </button>
          <button onClick={() => show('notebooks')} aria-current={view === 'notebooks'} className={row(view === 'notebooks')}>
            <Icon name="notebook" /> Notebooks
          </button>
        </div>
        <div data-tour="modules" className="flex min-h-0 flex-1 flex-col">
          <h2 className="smallcaps mx-3 border-b border-gray-900 pb-1.5 text-gray-600">Module</h2>
          <nav
            aria-label="Module"
            onDragOver={(e) => {
              e.preventDefault()
              setDropTarget(true)
            }}
            onDragLeave={() => setDropTarget(false)}
            onDrop={dropOnModules}
            className={`mx-3 min-h-0 flex-1 overflow-auto ${dropTarget ? 'bg-blue-50 ring-2 ring-blue-400' : ''}`}
          >
            {(view === 'chat' || view === 'learn') && moduleButton(null, 'Alle Module')}
            {modules.map((m) => moduleButton(m.id, m.name))}
            <p className="px-2 py-3 text-xs text-gray-500">Tipp: Einen Ordner aus dem Finder hierher ziehen, dann wird er ein neues Modul. Einzelne Dateien landen im Eingang.</p>
          </nav>
          <button onClick={newModule} className="mx-3 mt-2 rounded-full border border-gray-900 px-3 py-1.5 text-sm font-medium hover:border-ink hover:bg-mint hover:text-ink">
            + Neues Modul
          </button>
        </div>
        {transcribing && (
          <div className="smallcaps px-5 pt-3 text-gray-600" role="status">
            <span className="block truncate" title={transcribing.name}>
              Schreibe {transcribing.name} ab{transcribing.groq ? ' (Groq)' : ''}
            </span>
            <span className="block">
              {Math.round(transcribing.anteil * 100)} % ·{' '}
              {transcribing.wartet_s
                ? `Groq-Limit, warte ${roughly(transcribing.wartet_s)}`
                : transcribing.rest_s === null
                  ? 'schätze die Dauer …'
                  : `noch etwa ${roughly(transcribing.rest_s)}`}
            </span>
            <span
              className="mt-1.5 block h-1.5 overflow-hidden rounded-full bg-gray-200"
              role="progressbar"
              aria-label="Transkription"
              aria-valuenow={Math.round(transcribing.anteil * 100)}
              aria-valuemin={0}
              aria-valuemax={100}
            >
              <span className="block h-full rounded-full bg-blue-600 transition-all" style={{ width: `${transcribing.anteil * 100}%` }} />
            </span>
          </div>
        )}
        {status?.pull?.running && <ModelDownload pull={status.pull} />}
        <p role="status" className="smallcaps px-5 py-3 text-gray-600">
          {working > (transcribing ? 1 : 0)
            ? `Lese Dateien ein … noch ${working - (transcribing ? 1 : 0)}`
            : transcribing
              ? ''
              : counts.error
                ? `${counts.error} ${counts.error === 1 ? 'Datei' : 'Dateien'} mit Fehler`
                : counts.done
                  ? 'Alle Dateien durchsuchbar ✓'
                  : ''}
        </p>
      </aside>

      <main tabIndex={-1} className={`flex min-w-0 flex-1 flex-col p-8 outline-none ${view === 'chat' || view === 'notebooks' ? 'overflow-hidden' : 'overflow-auto'}`}>
        {settings && !onboarding && <UpdateBanner settings={settings} busy={answering || !!writing || !!status?.transcribing} />}
        {settings?.remote_warning && (
          <div role="alert" className="mb-4 flex items-start gap-3 rounded-md border border-amber-300 bg-amber-50 px-4 py-3 text-amber-900">
            <Icon name="warning" className="mt-0.5" /> {settings.remote_warning}
          </div>
        )}
        {status?.problem && (
          <div role="alert" className="mb-4 flex flex-wrap items-center gap-3 rounded-md border border-amber-300 bg-amber-50 px-4 py-3 text-amber-900">
            <span className="min-w-60 flex-1">{status.problem}</span>
            {/* Einstellungen → Modelle prüft beim Öffnen und sagt, was zu tun ist */}
            {!status.offline && !(view === 'settings' && settingsSection === 'modelle') && (
              <button className={button} onClick={() => { setSettingsSection('modelle'); show('settings') }}>Prüfen</button>
            )}
          </div>
        )}
        {error && (
          <div role="alert" className="mb-4 flex items-start gap-3 rounded-md border border-red-200 bg-red-50 px-4 py-3 text-red-800">
            <span className="flex-1">{error}</span>
            <button onClick={() => setError(null)} aria-label="Meldung schließen" className="grid size-6 place-items-center">
              <Icon name="close" scale={1.5} />
            </button>
          </div>
        )}
        {notice && (
          <div role="status" className="mb-4 flex items-start gap-3 rounded-md bg-blue-50 px-4 py-3 text-blue-800">
            <span className="flex-1">{notice}</span>
            <button onClick={() => setNotice(null)} aria-label="Hinweis schließen" className="grid size-6 place-items-center">
              <Icon name="close" scale={1.5} />
            </button>
          </div>
        )}
        {busy && (
          <div role="status" className="mb-4 rounded-md bg-blue-50 px-4 py-3 text-blue-800">
            {busy}
          </div>
        )}

        <div className="min-h-0 flex-1">
          {view === 'notebooks' && (fileModule ? <Notebooks key={fileModule.id} tree={tree} module={fileModule} name={name}
            reloadTree={load} openFile={(file) => setViewing({ file })} openSource={(s) => openSource(s, 'chat', s.n)} openNote={openNote}
            fastMode={settings?.fast_mode ?? false} setFastMode={setFastMode} shortAnswers={shortAnswers} web={web} openAll={openAll} onBusy={setChatBusy} canRate={settings?.telemetry === true} memoryOn={settings?.memory ?? false} modelLabels={settings?.model_labels} />
            : <p className="mt-24 text-center text-gray-600">Lege zuerst links ein Modul an. Darin kannst du Notebooks für deine Themen erstellen.</p>)}
          {view === 'files' &&
            (fileModule ? (
              <Files
                key={fileModule.id}
                tree={tree}
                module={fileModule}
                run={run}
                upload={upload}
                notify={setNotice}
                openFile={(file: FileItem) => setViewing({ file })}
                chatWithFile={(file) => {
                  setModuleId(fileModule.id)
                  setChatFile(file.id)
                  setView('chat')
                }}
                openNotes={(file, slides, slideFiles) => setWriting({ file, slides, slideFiles })}
                claudeReady={claudeReady}
                groqReady={settings?.groq_api_key_set ?? false}
                moodle={!!settings?.moodle_connected && Object.values(settings.moodle_courses ?? {}).includes(fileModule.id)}
              />
            ) : (
              <div className="mx-auto mt-24 max-w-md text-center text-gray-600">
                <p className="mb-4 text-lg">Noch keine Module.</p>
                <p>Ein Modul ist ein Fach, z. B. „Entwicklungspsychologie“. Du kannst auch einen ganzen Ordner aus dem Finder auf die Modulliste links ziehen.</p>
                <button onClick={newModule} className="mt-6 rounded-full bg-blue-600 px-4 py-2 font-medium text-white hover:bg-blue-700">
                  Erstes Modul anlegen
                </button>
              </div>
            ))}
          {view === 'chat' && (
            <Chat
              key={moduleId ?? 'alle'}
              tree={tree}
              name={name}
              moduleId={moduleId}
              initialFileId={chatFile}
              fastMode={settings?.fast_mode ?? false}
              setFastMode={setFastMode}
              shortAnswers={shortAnswers}
              web={web}
              openSource={(s) => openSource(s, 'chat', s.n)}
              onNoteCreated={openNote}
              reloadTree={load}
              openConnections={() => { setSettingsSection('verbindungen'); setView('settings') }}
              openAll={openAll}
              memoryOn={settings?.memory ?? false}
              onBusy={setChatBusy}
              canRate={settings?.telemetry === true}
              modelLabels={settings?.model_labels}
              fach={fachOf(moduleId)}
            />
          )}
          {view === 'learn' && (
            <>
              <nav aria-label="Lernen" className="mx-auto mb-6 flex w-fit gap-0.5">
                {LEARN_TABS.map(([t, label]) => (
                  <button
                    key={t}
                    data-tour={`tab-${t}`}
                    onClick={() => setLearnTab(t)}
                    aria-current={t === learnTab}
                    className={`smallcaps rounded-sm px-4 py-2 ${t === learnTab ? 'bg-gray-900 text-white' : 'bg-gray-900/5 hover:bg-mint hover:text-ink'}`}
                  >
                    {label}
                  </button>
                ))}
              </nav>
              {learnTab === 'cards' && <Cards key={moduleId ?? 'alle'} name={name} tree={tree} moduleId={moduleId} openSource={(s) => openSource(s, 'karte')} onRoundDone={() => askFeedback('runde')} />}
              {learnTab === 'quiz' && (
                <Quiz
                  key={`${moduleId ?? 'alle'}-${quizChoice}`}
                  name={name}
                  moduleId={moduleId}
                  choice={quizChoice}
                  setChoice={setQuizChoice}
                  openSource={(s) => openSource(s, 'abfrage')}
                />
              )}
              {learnTab === 'glossary' && <Glossary key={moduleId ?? 'alle'} tree={tree} moduleId={moduleId} openSource={(s) => openSource(s, 'glossar')} />}
            </>
          )}
          {view === 'inbox' && <Inbox tree={tree} run={run} upload={toInbox} openFile={(file) => setViewing({ file })} />}
          {view === 'search' && <Search key={query} query={query} openSource={(s, position) => openSource(s, 'suche', position)} />}
          {view === 'settings' && settings && <SettingsPage section={settingsSection} setSection={setSettingsSection} tree={tree} settings={settings} busy={answering || !!writing || !!status?.transcribing} problem={status?.problem ?? null} onSaved={setSettings} reloadTree={load} onTour={() => setOnboarding('setup')} />}
        </div>
      </main>

      {onboarding && settings && (
        <Onboarding
          key={onboarding}
          stage={onboarding}
          settings={settings}
          onSaved={setSettings}
          go={(v, tab, section) => {
            setView(v)
            if (tab) setLearnTab(tab)
            if (section) setSettingsSection(section)
          }}
          onClose={() => setOnboarding(null)}
        />
      )}
      {settings?.hints_seen && !onboarding && !viewing && !writing && !answering && (
        <Hint key={`${view}-${settingsSection}-${view === 'files' && !!fileModule}`} view={view === 'files' && !fileModule ? 'inbox' : view} section={settingsSection} settings={settings} onSaved={setSettings} />
      )}
      {/* Nie beim Mitschreiben, in der Abfrage, während einer Antwort oder im Rundgang; wartet sonst, bis es passt */}
      {feedback && !writing && !onboarding && !answering && !(view === 'learn' && learnTab === 'quiz') && (
        <Feedback question={feedback} name={name} onClose={() => setFeedback(null)} />
      )}
      {viewing && <Viewer file={viewing.file} page={viewing.page} quote={viewing.quote} onClose={() => setViewing(null)} />}
      {writing && (
        <Notes
          {...writing}
          onClose={() => {
            setWriting(null)
            setNotice('Mitschrift gespeichert. Vivi liest sie jetzt ein; danach findet der Chat sie, und unter „Lernen“ kannst du Karteikarten daraus erstellen.')
            load()
          }}
        />
      )}
      {dialog}
    </div>
  )
}

/** Fehlende Modelle lädt Vivi von selbst, sobald Ollama läuft (onboarding.auto_pull, FEL-181). */
function ModelDownload({ pull }: { pull: NonNullable<Status['pull']> }) {
  const share = pull.total ? pull.completed / pull.total : 0
  return (
    <div className="smallcaps px-5 pt-3 text-gray-600" role="status">
      <span className="block truncate" title={pull.model ?? ''}>
        Lade {pull.model ?? 'Modell'}
      </span>
      <span className="block">{pull.total ? `${Math.round(share * 100)} % von ${(pull.total / 1e9).toFixed(1).replace('.', ',')} GB` : 'starte …'}</span>
      <span className="mt-1.5 block h-1.5 overflow-hidden rounded-full bg-gray-200" role="progressbar" aria-label="Modell laden"
        aria-valuenow={Math.round(share * 100)} aria-valuemin={0} aria-valuemax={100}>
        <span className="block h-full rounded-full bg-blue-600 transition-all" style={{ width: `${share * 100}%` }} />
      </span>
    </div>
  )
}
