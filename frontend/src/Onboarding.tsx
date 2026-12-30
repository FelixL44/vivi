import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type ReactNode } from 'react'
import { api, send, type Settings, type SetupStatus } from './api'
import type { LearnTab, View } from './App'
import { Modal } from './Dialog'
import { Icon } from './Icon'
import type { SettingsSection } from './Settings'
import { button, field, primary, quiet } from './ui'

export type Stage = 'hello' | 'consent' | 'updates' | 'speed' | 'setup' | 'tour' | 'news'
/** Stand des Rundgangs. Neue Schritte bekommen `since: TOUR_VERSION`; wer einen älteren gesehen hat, bekommt sie einmal als „Neu in Vivi“. */
export const TOUR_VERSION = 4
type Mood = 'idle' | 'talk' | 'happy' | 'idea' | 'think' | 'nod' | 'surprised' | 'angry' | 'sad'
type Props = {
  stage: Stage
  settings: Settings
  onSaved: (s: Settings) => void
  go: (view: View, tab?: LearnTab, section?: SettingsSection) => void
  onClose: () => void
}


/** Vivi als Pixel-Figur (public/vivi, 64 px): animiertes GIF, bei „Bewegung reduzieren“ das erste Bild als Standbild.
 *  Höhe nur in ganzen Vielfachen (h-16, h-32, h-48), sonst werden die Pixel ungleich breit. */
export function Vivi({ mood, className = 'h-16' }: { mood: Mood; className?: string }) {
  return (
    <picture>
      <source media="(prefers-reduced-motion: reduce)" srcSet={`/vivi/${mood}.png`} />
      <img src={`/vivi/${mood}.gif`} alt="" draggable={false} className={`w-auto select-none [image-rendering:pixelated] ${className}`} />
    </picture>
  )
}

/** Beim ersten Start: Name, Einrichtung (Ollama, Modelle), Rundgang. Aus den Einstellungen ab „setup“ wiederholbar. */
export function Onboarding({ stage: first, settings, onSaved, go, onClose }: Props) {
  const [stage, setStage] = useState(first)

  async function finish() {
    // „Neu in Vivi“ hat seine Schritte gerade gezeigt; nach dem Rundgang kommen die übrigen als Tipps beim ersten Öffnen
    const tips = stage === 'news' ? {} : { hints_seen: [] }
    onSaved(await send<Settings>('PUT', '/settings', { onboarded: true, tour_version: TOUR_VERSION, ...tips }))
    go('files')
    onClose()
  }

  // Allein (schon eingerichtet, aber noch nicht gefragt): danach schließen statt weiter zur Einrichtung
  const alone = first === 'consent' || first === 'updates'
  // Langsame Rechner (Intel-Mac, Windows): vor der Einrichtung einmal „gründlich oder schnell“ (FEL-186)
  const toSetup = () => setStage(settings.slow_machine ? 'speed' : 'setup')
  const afterConsent = () => (settings.updates_managed && settings.auto_updates === null ? setStage('updates') : alone ? onClose() : toSetup())
  if (stage === 'hello') return <Hello settings={settings} onSaved={onSaved} next={() => setStage('consent')} />
  if (stage === 'consent') return <Consent name={settings.user_name} onSaved={onSaved} next={afterConsent} />
  if (stage === 'updates') return <AskUpdates onSaved={onSaved} next={alone ? onClose : toSetup} />
  if (stage === 'speed') return <AskSpeed onSaved={onSaved} next={() => setStage('setup')} />
  if (stage === 'setup') return <Setup name={settings.user_name} next={() => setStage('tour')} skip={finish} />
  // tour_version 0 = vor dieser Zählung eingerichtet, kannte also Rundgang 1
  if (stage === 'news') return <Tour title="Neu in Vivi" steps={[...HINTS.filter((s) => (s.since ?? 1) > Math.max(settings.tour_version, 1)), ...(settings.telemetry && settings.tour_version < 3 ? [NEWS_STATS] : []), NEWS_END]} name={settings.user_name} go={go} done={finish} />
  return <Tour title="Vivi" steps={STEPS} name={settings.user_name} go={go} done={finish} />
}

/** Karte der Einrichtung: Vivi steht auf der Oberkante, die Knopfzeile bleibt auch im kleinsten Fenster sichtbar. */
function Card({ label, mood, footer, wide, children }: { label: string; mood: Mood; footer?: ReactNode; wide?: boolean; children: ReactNode }) {
  return (
    <Modal label={label} className={`w-full bg-transparent ${wide ? 'max-w-xl' : 'max-w-md'}`}>
      <div className="flex max-h-[calc(100dvh-3rem)] flex-col">
        <Vivi mood={mood} className="mx-auto h-16 shrink-0 tall:h-32" />
        <div className="flex min-h-0 flex-col rounded-2xl border border-gray-300 bg-white shadow-xl">
          <div tabIndex={-1} data-autofocus className="min-h-0 overflow-auto px-8 pt-5 pb-5 outline-none">{children}</div>
          {footer && <div className="shrink-0 border-t border-gray-200 px-8 py-4">{footer}</div>}
        </div>
      </div>
    </Modal>
  )
}
const title = 'text-center text-3xl font-light tracking-[-0.04em]'

/** Zustimmen oder nicht: zwei gleiche Knöpfe, Nein ist eine echte Wahl. */
function YesNo({ choose }: { choose: (yes: boolean) => void }) {
  return (
    <div className="grid grid-cols-2 gap-3">
      <button className={`${button} py-2 font-medium`} onClick={() => choose(false)}>Lieber nicht</button>
      <button className={`${button} py-2 font-medium`} onClick={() => choose(true)}>Ja, gern</button>
    </div>
  )
}

function Hello({ settings, onSaved, next }: { settings: Settings; onSaved: (s: Settings) => void; next: () => void }) {
  const [name, setName] = useState(settings.user_name)
  const [error, setError] = useState<string | null>(null)

  async function save() {
    try {
      onSaved(await send<Settings>('PUT', '/settings', { user_name: name.trim() }))
      next()
    } catch (err) {
      setError((err as Error).message)
    }
  }

  return (
    <Card label="Begrüßung" mood="talk" footer={<button form="hello" disabled={!name.trim()} className={`${primary} w-full`}>Weiter</button>}>
      <h2 className={title}>Hallo! Ich bin Vivi.</h2>
      <p className="mt-3 text-center text-gray-700">
        Ich helfe dir, deine Unterlagen zu ordnen und mit ihnen zu lernen. Alles, was du mir gibst, bleibt auf deinem Laptop.
      </p>
      <form
        id="hello"
        className="mt-5"
        onSubmit={(e) => {
          e.preventDefault()
          save()
        }}
      >
        <label className="block space-y-1">
          <span className="font-medium">Wie soll ich dich nennen?</span>
          <input
            data-autofocus
            maxLength={40}
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="Dein Vorname"
            className={`${field} w-full`}
          />
        </label>
        {error && <p role="alert" className="mt-3 text-red-700">{error}</p>}
      </form>
    </Card>
  )
}

/** Was die anonyme Nutzungsstatistik enthält und was nie; dieselbe Liste im Onboarding und unter Einstellungen. */
export function StatsInfo() {
  return (
    <div className="grid gap-4 text-sm sm:grid-cols-2">
      <div>
        <p className="mb-1 font-medium">Was ich schicke</p>
        <ul className="list-disc space-y-1 pl-5 text-gray-700">
          <li>welche Bereiche und Funktionen du wie oft nutzt</li>
          <li>welche Dienste verbunden sind, zum Beispiel Claude oder Moodle, nie dein Konto</li>
          <li>Wartezeiten und Fehler, nur als Zahl oder Code</li>
          <li>Daumen hoch/runter zu Antworten und deine Antworten auf meine Rückfragen</li>
          <li>Laptop: System, Arbeitsspeicher, welche Modelle</li>
        </ul>
      </div>
      <div>
        <p className="mb-1 font-medium">Was ich nie schicke</p>
        <ul className="list-disc space-y-1 pl-5 text-gray-700">
          <li>deine Unterlagen und Mitschriften</li>
          <li>Datei- und Ordnernamen</li>
          <li>deine Fragen und meine Antworten</li>
          <li>deinen Namen</li>
        </ul>
      </div>
    </div>
  )
}

function Consent({ name, onSaved, next }: { name: string; onSaved: (s: Settings) => void; next: () => void }) {
  const [error, setError] = useState<string | null>(null)
  async function choose(telemetry: boolean) {
    try {
      onSaved(await send<Settings>('PUT', '/settings', { telemetry }))
      next()
    } catch (e) {
      setError((e as Error).message)
    }
  }
  return (
    <Card label="Nutzungsstatistik" mood="idea" wide footer={<YesNo choose={choose} />}>
      <h2 className={title}>Darf ich anonym mitzählen?</h2>
      <p className="mt-3 text-gray-700">
        {name ? `${name}, ich` : 'Ich'} möchte besser werden. Dafür würde ich einmal am Tag eine anonyme Statistik verschicken, an PostHog
        (Server in der EU). Deine Unterlagen verlassen deinen Laptop nie.
      </p>
      <div className="mt-4">
        <StatsInfo />
      </div>
      <p className="mt-4 text-sm text-gray-600">Unter Einstellungen → Datenschutz kannst du das jederzeit ändern und sehen, was gezählt wurde.</p>
      {error && <p role="alert" className="mt-3 text-red-700">{error}</p>}
    </Card>
  )
}

/** FEL-186: Auf dem i9 brauchte die erste Antwort 120 s, im Schnellmodus 26 s (15.12.2026). */
function AskSpeed({ onSaved, next }: { onSaved: (s: Settings) => void; next: () => void }) {
  const choose = (fast_mode: boolean) => send<Settings>('PUT', '/settings', { fast_mode }).then(onSaved).finally(next)
  const option = 'rounded-lg border border-gray-300 p-4 text-left hover:border-blue-600 hover:bg-blue-50'
  return (
    <Card label="Gründlich oder schnell" mood="idea">
      <h2 className={title}>Gründlich oder schnell?</h2>
      <div className="mt-5 grid gap-2">
        <button className={option} onClick={() => choose(false)}>
          <span className="block font-medium">Gründlich</span>
          <span className="text-sm text-gray-600">Ausführliche Antworten, etwa 2 Minuten</span>
        </button>
        <button className={option} onClick={() => choose(true)}>
          <span className="block font-medium">Schnell</span>
          <span className="text-sm text-gray-600">Kürzere Antworten, unter einer Minute</span>
        </button>
      </div>
      <p className="mt-4 text-sm text-gray-600">Änderbar unter Einstellungen → Modelle.</p>
    </Card>
  )
}

/** Nur in der Mac-App: Updates gibt es nur, wenn sie zustimmt (wie bei der Statistik). */
function AskUpdates({ onSaved, next }: { onSaved: (s: Settings) => void; next: () => void }) {
  const [error, setError] = useState<string | null>(null)
  async function choose(auto_updates: boolean) {
    try {
      onSaved(await send<Settings>('PUT', '/settings', { auto_updates }))
      next()
    } catch (e) {
      setError((e as Error).message)
    }
  }
  return (
    <Card label="Updates" mood="idea" footer={<YesNo choose={choose} />}>
      <h2 className={title}>Soll ich nach Updates schauen?</h2>
      <p className="mt-3 text-gray-700">
        Wenn es eine neue Version von mir gibt, sage ich dir Bescheid, und du entscheidest, wann ich mich aktualisiere. Dafür frage ich
        höchstens einmal am Tag bei felixlick.me nach der neuesten Versionsnummer. Dabei geht nichts von dir mit, keine Unterlagen und
        keine Kennung.
      </p>
      <p className="mt-4 text-sm text-gray-600">Unter Einstellungen → Updates kannst du das jederzeit ändern.</p>
      {error && <p role="alert" className="mt-3 text-red-700">{error}</p>}
    </Card>
  )
}

function Setup({ name, next, skip }: { name: string; next: () => void; skip: () => void }) {
  const [setup, setSetup] = useState<SetupStatus | null>(null)
  const [error, setError] = useState<string | null>(null)

  // Alle 2 s nachsehen: So merkt Vivi von selbst, wenn Ollama läuft oder ein Modell fertig ist
  const poll = () => api<SetupStatus>('/setup').then(setSetup, (e) => setError(e.message))
  useEffect(() => {
    poll()
    const timer = setInterval(poll, 2000)
    return () => clearInterval(timer)
  }, [])

  async function pull() {
    setError(null)
    try {
      await send('POST', '/setup/pull')
      await poll()
    } catch (e) {
      setError((e as Error).message)
    }
  }

  if (!setup)
    return (
      <Card label="Einrichtung" mood="idea">
        <p role="status" className="text-center text-gray-700">{error ?? 'Ich schaue kurz nach, ob alles bereit ist …'}</p>
      </Card>
    )

  const missing = setup.models.filter((m) => !m.installed)
  const ready = setup.ollama && missing.length === 0
  const { pull: loading } = setup
  const say = ready
    ? `Soll ich dir kurz zeigen, wo du was findest, ${name}?`
    : !setup.ollama
      ? `Schön, dich kennenzulernen, ${name}! Damit ich denken kann, brauche ich das Programm Ollama. Lade es herunter, installiere es und öffne es einmal. Dann erscheint oben in der Menüleiste ein kleines Lama (unter Windows unten rechts). Ich merke von selbst, wenn es läuft.`
      : loading.running
        ? 'Ich lade gerade meine Modelle. Das dauert je nach Internet 10 bis 30 Minuten. Du musst nicht warten: Klick ruhig auf „Weiter“, ich lade im Hintergrund weiter.'
        : 'Super, Ollama läuft! Jetzt brauche ich noch meine Modelle. Die lade ich einmal aus dem Internet, danach arbeite ich ganz ohne.'

  const footer = (
    <div className="flex flex-wrap items-center justify-end gap-2">
      <button className={`${quiet} mr-auto`} onClick={skip}>
        {ready ? 'Nein danke' : 'Später'}
      </button>
      {!setup.ollama && (
        <a href="https://ollama.com/download" target="_blank" rel="noreferrer" className={primary}>
          Ollama herunterladen
        </a>
      )}
      {setup.ollama && missing.length > 0 && !loading.running && (
        <button className={primary} onClick={pull}>
          {loading.error ? 'Noch einmal versuchen' : 'Modelle laden'}
        </button>
      )}
      {(ready || loading.running) && (
        <button data-autofocus className={primary} onClick={next}>
          {ready ? 'Rundgang starten' : 'Weiter'}
        </button>
      )}
    </div>
  )

  return (
    <Card label="Einrichtung" mood={ready ? 'happy' : setup.ollama ? 'think' : 'surprised'} footer={footer}>
      <h2 className={title}>{ready ? 'Alles bereit!' : 'Kurz einrichten'}</h2>
      <p className="mt-3 text-gray-700">{say}</p>

      <ul className="mt-5 space-y-3">
        <Check ok={setup.ollama} label="Ollama" hint="das Programm, in dem ich laufe" />
        {setup.models.map((m) => {
          const active = loading.model === m.name
          return (
            <Check
              key={m.name}
              ok={m.installed}
              busy={active}
              label={`${m.role} (${m.name})`}
              hint={m.size ? `ca. ${m.size}` : undefined}
              progress={active && loading.total ? loading.completed / loading.total : undefined}
            />
          )
        })}
      </ul>
      {(loading.error || error) && (
        <p role="alert" className="mt-4 rounded-md border border-red-200 bg-red-50 px-3 py-2 text-red-800">
          {loading.error || error}
        </p>
      )}
    </Card>
  )
}

function Check({ ok, busy, label, hint, progress }: { ok: boolean; busy?: boolean; label: string; hint?: string; progress?: number }) {
  return (
    <li className="flex items-start gap-3">
      <span aria-hidden className={`grid h-6 w-5 shrink-0 place-items-center ${ok ? 'text-green-700' : 'text-gray-500'}`}>
        {ok ? <Icon name="check" /> : <span className={`size-2.5 border border-current ${busy ? 'animate-pulse bg-blue-600' : ''}`} />}
      </span>
      <div className="min-w-0 flex-1">
        <p>
          <span className="font-medium">{label}</span>
          {hint && <span className="text-sm text-gray-500"> · {hint}</span>}
          <span className="sr-only">{ok ? ' – fertig' : ' – fehlt noch'}</span>
        </p>
        {progress !== undefined && (
          <div className="mt-1.5 h-2 overflow-hidden rounded-full bg-gray-200" role="progressbar" aria-valuenow={Math.round(progress * 100)} aria-valuemin={0} aria-valuemax={100}>
            <div className="h-full rounded-full bg-blue-600 transition-all" style={{ width: `${progress * 100}%` }} />
          </div>
        )}
      </div>
    </li>
  )
}

type Step = { view: View; tab?: LearnTab; section?: SettingsSection; target?: string; mood: Mood; text: (name: string) => string }

// target = data-tour-Attribut des Elements, das hervorgehoben wird. Höchstens fünf Schritte: Alles Weitere gehört nach HINTS.
const STEPS: Step[] = [
  {
    view: 'files',
    target: 'modules',
    mood: 'idea',
    text: () =>
      'Das hier sind deine Module, also deine Fächer. Mit „Neues Modul“ legst du eins an. Noch schneller: Zieh einen ganzen Ordner auf diese Liste, dann wird er zum Modul.',
  },
  {
    view: 'chat',
    target: 'nav-chat',
    mood: 'talk',
    text: () =>
      'Im Chat beantworte ich deine Fragen, und zwar nur aus deinen Unterlagen. Die kleinen Zahlen hinter meinen Sätzen sind die Quellen: Ein Klick öffnet die Datei genau an der Stelle.',
  },
  {
    view: 'learn',
    tab: 'cards',
    target: 'nav-learn',
    mood: 'nod',
    text: () =>
      'Unter „Lernen“ findest du Karteikarten, Fragen zu deinen Unterlagen und ein Glossar. Karten und Begriffe suche ich dir auf Wunsch aus einer Datei heraus. Was du noch nicht so gut kannst, kommt zuerst dran.',
  },
  {
    view: 'settings',
    section: 'allgemein',
    target: 'nav-settings',
    mood: 'talk',
    text: () =>
      'In den Einstellungen änderst du, wie ich aussehe, antworte und was ich mir merke. Dort kannst du auch Claude oder dein Uni-Moodle verbinden. Nötig ist das nicht: Ohne Verbindung bleibt alles auf deinem Laptop.',
  },
  {
    view: 'files',
    mood: 'happy',
    text: (name) => `Das war's, ${name}! Leg jetzt dein erstes Modul an und zieh deine Unterlagen hinein. Ich freu mich drauf.`,
  },
]

/** Tipps, die erst kommen, wenn sie die Funktion zum ersten Mal öffnet. Mit `since` stehen sie nach einem Update auch in „Neu in Vivi“.
 *  Neue `id` auch in settings.HINTS eintragen. */
const HINTS: (Step & { id: string; target: string; since?: number })[] = [
  {
    id: 'dateien',
    view: 'files',
    target: 'add-files',
    mood: 'talk',
    text: () =>
      'Zieh Dateien einfach in einen der Ordner, auch Vorlesungsaufnahmen: Die schreibe ich ab. Ich lese alles im Hintergrund, unten links siehst du, wie weit ich bin.',
  },
  {
    id: 'eingabe',
    view: 'chat',
    target: 'composer',
    mood: 'idea',
    since: 2,
    text: () =>
      'Mit der Büroklammer hängst du eine Datei an, mit dem Mikrofon sprichst du deine Frage ein. Dauert dir eine Antwort zu lange, schalte „Schnell“ ein. Magst du es knapper, schalte „Kurz“ ein.',
  },
  {
    id: 'modell',
    view: 'chat',
    target: 'model-picker',
    mood: 'talk',
    since: 2,
    text: () =>
      'Hier wählst du, wer antwortet. Standard bin ich, mit einem Sprachmodell auf deinem Laptop. Hast du Claude, Gemini oder ChatGPT verbunden, kannst du sie hier wählen. Sie sehen nur Ausschnitte aus Ordnern, die du für sie freigegeben hast.',
  },
  {
    id: 'suche',
    view: 'search',
    target: 'search',
    mood: 'idea',
    text: () => 'Ich suche in allen Modulen und finde eine Stelle auch, wenn sie anders formuliert ist. Ein Klick öffnet die Datei genau dort.',
  },
  {
    id: 'erinnerungen',
    view: 'settings',
    section: 'erinnerungen',
    target: 'settings-erinnerungen',
    mood: 'nod',
    since: 2,
    text: () =>
      'Ich merke mir, was du mir über dich erzählst, zum Beispiel wann deine Prüfung ist oder dass du Eselsbrücken magst. Sagst du „Merk dir …“, speichere ich es sofort. Hier siehst du alles, was ich mir gemerkt habe, und kannst es ändern oder löschen.',
  },
  {
    id: 'verbindungen',
    view: 'settings',
    section: 'verbindungen',
    target: 'settings-verbindungen',
    mood: 'idea',
    since: 2,
    text: () =>
      'Hier kannst du mehr anschließen, wenn du magst: Claude, Gemini oder ChatGPT mit deinem eigenen Abo, Exa für die Internetsuche, Groq zum schnellen Abschreiben eigener Aufnahmen und dein Uni-Moodle. Jede Kachel führt dich Schritt für Schritt.',
  },
  {
    id: 'antworten',
    view: 'settings',
    section: 'allgemein',
    target: 'answer-style',
    mood: 'idea',
    since: 3,
    text: () =>
      'Hier kannst du mir sagen, wie ich im Chat antworten soll, zum Beispiel „immer mit einer Eselsbrücke“. Willst du es nur kürzer, reicht im Chat der Schalter „Kurz“ unter dem Textfeld.',
  },
  {
    id: 'melden',
    view: 'chat',
    target: 'report',
    mood: 'talk',
    since: 4,
    text: () =>
      'Wenn etwas nicht klappt oder dir etwas fehlt, schreib es hier auf. Verschickt wird es erst, wenn du auf „Senden“ klickst, und nie etwas aus deinen Unterlagen.',
  },
]

// Nur wer der Statistik vor Rundgang 3 zugestimmt hat; settings.report_services zählt erst danach
const NEWS_STATS: Step = {
  view: 'settings',
  section: 'daten',
  target: 'settings-daten',
  mood: 'talk',
  text: () =>
    'Du hast die anonyme Statistik eingeschaltet. Sie zählt jetzt auch neuere Funktionen und welche Dienste verbunden sind, zum Beispiel Claude oder Moodle. Weiterhin nie deine Fragen, Dateien oder Namen. Hier siehst du alles und kannst sie ausschalten.',
}

// Schluss von „Neu in Vivi“ (nach einem Update)
const NEWS_END: Step = {
  view: 'chat',
  mood: 'happy',
  text: (name) => `Das war alles Neue${name ? `, ${name}` : ''}! Den ganzen Rundgang kannst du jederzeit unter Einstellungen → Allgemein noch einmal starten.`,
}

function Tour({ title, steps, name, go, done }: { title: string; steps: Step[]; name: string; go: Props['go']; done: () => void }) {
  const [index, setIndex] = useState(0)
  const step = steps[index]
  const last = index === steps.length - 1
  useEffect(() => go(step.view, step.tab, step.section), [index]) // go ändert sich bei jedem Rendern von App, gemeint ist nur der Schritt

  return (
    <Modal label="Rundgang mit Vivi" onClose={done} className="h-full max-h-none w-full max-w-none bg-transparent backdrop:bg-transparent">
      <Spot key={index} step={step} title={title} count={`${index + 1} von ${steps.length}`} name={name} dim>
        {!last && (
          <button className={`${quiet} mr-auto text-sm`} onClick={done}>
            Beenden
          </button>
        )}
        {index > 0 && !last && (
          <button className={quiet} onClick={() => setIndex((i) => i - 1)}>
            Zurück
          </button>
        )}
        <button data-autofocus className={primary} onClick={() => (last ? done() : setIndex((i) => i + 1))}>
          {last ? "Los geht's" : 'Weiter'}
        </button>
      </Spot>
    </Modal>
  )
}

/** Tipp beim ersten Öffnen einer Funktion: einer je Besuch, nichts wird gesperrt. Gesehen ist er mit „Verstanden“ oder beim Weitergehen. */
export function Hint({ view, section, settings, onSaved }: { view: View; section: SettingsSection; settings: Settings; onSaved: (s: Settings) => void }) {
  const [hint] = useState(() => settings.hints_seen && HINTS.find((h) => h.view === view && (!h.section || h.section === section) && !settings.hints_seen!.includes(h.id)))
  const [open, setOpen] = useState(true)
  const seen = useRef(false)
  function done() {
    setOpen(false)
    if (!hint || seen.current) return
    seen.current = true
    send<Settings>('PUT', '/settings', { hints_seen: [...settings.hints_seen!, hint.id] }).then(onSaved, () => {})
  }
  const leave = useRef(done)
  useEffect(() => {
    leave.current = done
  })
  useEffect(() => {
    const opened = Date.now()
    return () => {
      if (Date.now() - opened > 1500) leave.current() // nur durchgeklickt: beim nächsten Mal wieder
    }
  }, [])
  if (!hint || !open) return null
  return (
    <div role="status" className="pointer-events-none fixed inset-0 z-20">
      <Spot step={hint} title="Tipp" name={settings.user_name}>
        <button className={primary} onClick={done}>Verstanden</button>
      </Spot>
    </div>
  )
}

/** Rahmen um das Ziel und daneben Vivis Karte. */
function Spot({ step, title, count, name, dim = false, children }: { step: Step; title: string; count?: string; name: string; dim?: boolean; children: ReactNode }) {
  const [rect, setRect] = useState<DOMRect | null>(null)
  const [style, setStyle] = useState<CSSProperties>({ visibility: 'hidden' })
  const card = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => {
    const measure = () => {
      const target = step.target ? document.querySelector(`[data-tour="${step.target}"]`) : null
      target?.scrollIntoView({ block: 'nearest' })
      const found = target?.getBoundingClientRect() ?? null
      setRect(found)
      setStyle(place(found, card.current!.offsetWidth, card.current!.offsetHeight))
    }
    const timer = setTimeout(measure, 50) // erst messen, wenn die neue Ansicht steht
    const again = setTimeout(measure, 600) // … und noch einmal, wenn sie geladen hat
    window.addEventListener('resize', measure)
    return () => {
      clearTimeout(timer)
      clearTimeout(again)
      window.removeEventListener('resize', measure)
    }
  }, [step.target])
  const visible = style.visibility !== 'hidden'
  useEffect(() => {
    if (visible) card.current?.querySelector<HTMLElement>('[data-autofocus]')?.focus() // unsichtbar nimmt der Knopf keinen Fokus an
  }, [visible])
  if (!dim && !rect && visible) return null // Tipp ohne sein Ziel sagt nichts

  const shade = '0 0 0 9999px rgb(0 0 0 / 0.45)'
  return (
    <>
      {rect ? (
        <div className="pointer-events-none absolute rounded-lg" style={{
          left: rect.left - 6, top: rect.top - 6, width: rect.width + 12, height: rect.height + 12,
          boxShadow: ['0 0 0 4px var(--color-mint)', dim && shade].filter(Boolean).join(', '),
        }} />
      ) : dim && <div className="absolute inset-0 bg-black/45" />}
      <div ref={card} className="pointer-events-auto absolute w-[22rem] max-w-[calc(100vw-2rem)] rounded-2xl border border-gray-300 bg-white p-5 shadow-xl" style={style}>
        <div className="flex items-center gap-3">
          <Vivi mood={step.mood} className="h-16 shrink-0" />
          <div>
            <p className="font-semibold">{title}</p>
            {count && <p className="text-sm text-gray-600">{count}</p>}
          </div>
        </div>
        <p className="mt-3 text-gray-700" aria-live="polite">
          {step.text(name)}
        </p>
        <div className="mt-4 flex items-center justify-end gap-2">{children}</div>
      </div>
    </>
  )
}

/** Neben das Ziel, wo Platz ist: rechts, links, darunter, darüber. Reicht er nirgends, dorthin, wo am wenigsten verdeckt wird. */
function place(rect: DOMRect | null, width: number, height: number): CSSProperties {
  if (!rect) return { left: (innerWidth - width) / 2, top: (innerHeight - height) / 2 }
  const gap = 20
  const x = Math.min(Math.max(16, rect.left), innerWidth - width - 16)
  const y = Math.min(Math.max(16, rect.top), innerHeight - height - 16)
  if (rect.right + gap + width <= innerWidth - 16) return { left: rect.right + gap, top: y }
  if (rect.left - gap - width >= 16) return { left: rect.left - gap - width, top: y }
  const below = innerHeight - rect.bottom
  if (below >= height + gap + 16) return { left: x, top: rect.bottom + gap }
  if (rect.top >= height + gap + 16) return { left: x, top: rect.top - gap - height }
  return { left: innerWidth - width - 16, top: below >= rect.top ? innerHeight - height - 16 : 16 }
}
