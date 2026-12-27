import { useEffect, useState, type CSSProperties, type ReactNode } from 'react'
import { api, send, type Settings, type SetupStatus } from './api'
import type { LearnTab, View } from './App'
import type { SettingsSection } from './Settings'

export type Stage = 'hello' | 'consent' | 'updates' | 'speed' | 'setup' | 'tour' | 'news'
/** Stand des Rundgangs. Neue Schritte bekommen `since: TOUR_VERSION`; wer einen älteren gesehen hat, bekommt sie einmal als „Neu in Vivi“. */
export const TOUR_VERSION = 3
type Mood = 'idle' | 'talk' | 'happy' | 'idea' | 'think' | 'nod' | 'surprised' | 'angry' | 'sad'
type Props = {
  stage: Stage
  settings: Settings
  onSaved: (s: Settings) => void
  go: (view: View, tab?: LearnTab, section?: SettingsSection) => void
  onClose: () => void
}

const primary = 'rounded-full bg-blue-600 px-4 py-2 font-medium text-white hover:bg-blue-700 disabled:opacity-50'
const quiet = 'rounded-md px-3 py-2 text-gray-600 hover:bg-gray-100'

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
    if (!settings.onboarded || settings.tour_version < TOUR_VERSION) onSaved(await send<Settings>('PUT', '/settings', { onboarded: true, tour_version: TOUR_VERSION }))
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
  if (stage === 'news') return <Tour title="Neu in Vivi" steps={[...STEPS.filter((s) => (s.since ?? 1) > Math.max(settings.tour_version, 1)), ...(settings.telemetry && settings.tour_version < 3 ? [NEWS_STATS] : []), NEWS_END]} name={settings.user_name} go={go} done={finish} />
  return <Tour title="Vivi" steps={STEPS} name={settings.user_name} go={go} done={finish} />
}

function Modal({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div role="dialog" aria-modal="true" aria-label={label} className="fixed inset-0 z-50 flex items-center justify-center overflow-auto bg-black/40 p-4 pt-32">
      <div className="w-full max-w-md rounded-2xl bg-white p-8 shadow-xl">{children}</div>
    </div>
  )
}

function Hello({ settings, onSaved, next }: { settings: Settings; onSaved: (s: Settings) => void; next: () => void }) {
  const [name, setName] = useState(settings.user_name)
  const [error, setError] = useState<string | null>(null)

  return (
    <Modal label="Begrüßung">
      <Vivi mood="talk" className="mx-auto -mt-28 h-48" />
      <h2 className="mt-3 text-center text-3xl font-light tracking-[-0.04em]">Hallo! Ich bin Vivi.</h2>
      <p className="mt-3 text-center text-gray-700">
        Ich helfe dir, deine Unterlagen zu ordnen und mit ihnen zu lernen. Alles, was du mir gibst, bleibt auf deinem Laptop.
      </p>
      <form
        className="mt-6 space-y-3"
        onSubmit={async (e) => {
          e.preventDefault()
          try {
            onSaved(await send<Settings>('PUT', '/settings', { user_name: name.trim() }))
            next()
          } catch (err) {
            setError((err as Error).message)
          }
        }}
      >
        <label className="block space-y-1">
          <span className="font-medium">Wie soll ich dich nennen?</span>
          <input
            autoFocus
            maxLength={40}
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="Dein Vorname"
            className="w-full rounded-md border border-gray-300 px-3 py-2 focus:outline-2 focus:outline-blue-500"
          />
        </label>
        {error && <p className="text-red-700">{error}</p>}
        <button type="submit" disabled={!name.trim()} className={`${primary} w-full`}>
          Weiter
        </button>
      </form>
    </Modal>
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
  // Beide Knöpfe gleich gut sichtbar: Nein ist eine echte Wahl
  return (
    <Modal label="Nutzungsstatistik">
      <Vivi mood="idea" className="mx-auto -mt-28 h-48" />
      <h2 className="mt-3 text-center text-3xl font-light tracking-[-0.04em]">Darf ich anonym mitzählen?</h2>
      <p className="mt-3 text-gray-700">
        {name ? `${name}, ich` : 'Ich'} möchte besser werden. Dafür würde ich einmal am Tag eine anonyme Statistik verschicken, an PostHog
        (Server in der EU). Deine Unterlagen verlassen deinen Laptop nie.
      </p>
      <div className="mt-4">
        <StatsInfo />
      </div>
      <p className="mt-4 text-sm text-gray-600">Unter Einstellungen → Datenschutz kannst du das jederzeit ändern und sehen, was gezählt wurde.</p>
      {error && <p className="mt-3 text-red-700">{error}</p>}
      <div className="mt-6 grid grid-cols-2 gap-2">
        <button className="rounded-md border border-gray-300 px-4 py-2 font-medium hover:bg-gray-100" onClick={() => choose(false)}>
          Lieber nicht
        </button>
        <button className={primary} onClick={() => choose(true)}>
          Ja, gern
        </button>
      </div>
    </Modal>
  )
}

/** FEL-186: Auf dem i9 brauchte die erste Antwort 120 s, im Schnellmodus 26 s (15.12.2026). */
function AskSpeed({ onSaved, next }: { onSaved: (s: Settings) => void; next: () => void }) {
  const choose = (fast_mode: boolean) => send<Settings>('PUT', '/settings', { fast_mode }).then(onSaved).finally(next)
  const option = 'rounded-lg border border-gray-300 p-4 text-left hover:border-blue-600 hover:bg-blue-50'
  return (
    <Modal label="Gründlich oder schnell">
      <Vivi mood="idea" className="mx-auto -mt-28 h-48" />
      <h2 className="mt-3 text-center text-3xl font-light tracking-[-0.04em]">Gründlich oder schnell?</h2>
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
    </Modal>
  )
}

/** Nur in der Mac-App: Updates gibt es nur, wenn sie zustimmt (wie bei der Statistik, beide Knöpfe gleich sichtbar). */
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
    <Modal label="Updates">
      <Vivi mood="idea" className="mx-auto -mt-28 h-48" />
      <h2 className="mt-3 text-center text-3xl font-light tracking-[-0.04em]">Soll ich nach Updates schauen?</h2>
      <p className="mt-3 text-gray-700">
        Wenn es eine neue Version von mir gibt, sage ich dir Bescheid, und du entscheidest, wann ich mich aktualisiere. Dafür frage ich
        höchstens einmal am Tag bei felixlick.me nach der neuesten Versionsnummer. Dabei geht nichts von dir mit, keine Unterlagen und
        keine Kennung.
      </p>
      <p className="mt-4 text-sm text-gray-600">Unter Einstellungen → Updates kannst du das jederzeit ändern.</p>
      {error && <p className="mt-3 text-red-700">{error}</p>}
      <div className="mt-6 grid grid-cols-2 gap-2">
        <button className="rounded-md border border-gray-300 px-4 py-2 font-medium hover:bg-gray-100" onClick={() => choose(false)}>
          Lieber nicht
        </button>
        <button className={primary} onClick={() => choose(true)}>
          Ja, gern
        </button>
      </div>
    </Modal>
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
      <Modal label="Einrichtung">
        <Vivi mood="idea" className="mx-auto -mt-28 h-48" />
        <p className="mt-4 text-center text-gray-700">{error ?? 'Ich schaue kurz nach, ob alles bereit ist …'}</p>
      </Modal>
    )

  const missing = setup.models.filter((m) => !m.installed)
  const ready = setup.ollama && missing.length === 0
  const { pull: loading } = setup
  const say = ready
    ? `Alles bereit, ${name}! Soll ich dir kurz zeigen, was ich alles kann?`
    : !setup.ollama
      ? `Schön, dich kennenzulernen, ${name}! Damit ich denken kann, brauche ich das Programm Ollama. Lade es herunter, installiere es und öffne es einmal. Dann erscheint oben in der Menüleiste ein kleines Lama (unter Windows unten rechts). Ich merke von selbst, wenn es läuft.`
      : loading.running
        ? 'Ich lade gerade meine Modelle. Das dauert je nach Internet 10 bis 30 Minuten. Du musst nicht warten: Klick ruhig auf „Weiter“, ich lade im Hintergrund weiter.'
        : 'Super, Ollama läuft! Jetzt brauche ich noch meine Modelle. Die lade ich einmal aus dem Internet, danach arbeite ich ganz ohne.'

  return (
    <Modal label="Einrichtung">
      <Vivi mood={ready ? 'happy' : setup.ollama ? 'think' : 'surprised'} className="mx-auto -mt-28 h-48" />
      <h2 className="mt-3 text-center text-3xl font-light tracking-[-0.04em]">{ready ? 'Alles bereit!' : 'Kurz einrichten'}</h2>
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

      <div className="mt-6 flex flex-wrap items-center justify-end gap-2">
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
          <button autoFocus className={primary} onClick={next}>
            {ready ? 'Rundgang starten' : 'Weiter'}
          </button>
        )}
      </div>
    </Modal>
  )
}

function Check({ ok, busy, label, hint, progress }: { ok: boolean; busy?: boolean; label: string; hint?: string; progress?: number }) {
  return (
    <li className="flex items-start gap-3">
      <span aria-hidden className={`mt-0.5 w-5 text-center font-bold ${ok ? 'text-green-700' : 'text-gray-400'}`}>
        {ok ? '✓' : busy ? '↓' : '○'}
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

type Step = { view: View; tab?: LearnTab; section?: SettingsSection; target?: string; mood: Mood; since?: number; text: (name: string) => string }

// target = data-tour-Attribut des Elements, das hervorgehoben wird
const STEPS: Step[] = [
  {
    view: 'files',
    target: 'modules',
    mood: 'idea',
    text: () =>
      'Das hier sind deine Module, also deine Fächer. Mit „+ Neues Modul“ legst du eins an. Noch schneller: Zieh einen ganzen Ordner aus dem Finder auf diese Liste, dann wird er zum Modul.',
  },
  {
    view: 'files',
    target: 'nav-files',
    mood: 'talk',
    text: () =>
      'Unter „Dateien“ ordnest du alles in Ordner wie Vorlesungsfolien, Paper und Notizen. Zieh Dateien einfach hinein, auch Vorlesungsaufnahmen: die schreibe ich ab. Ich lese alles im Hintergrund, unten links siehst du, wie weit ich bin.',
  },
  {
    view: 'chat',
    target: 'nav-chat',
    mood: 'talk',
    text: () =>
      'Im Chat beantworte ich deine Fragen, und zwar nur aus deinen Unterlagen. Die kleinen Zahlen hinter meinen Sätzen sind die Belege: Ein Klick öffnet die Datei genau an der Stelle.',
  },
  {
    view: 'chat',
    target: 'composer',
    mood: 'idea',
    since: 2,
    text: () =>
      'Unten schreibst du deine Frage. Mit der Büroklammer hängst du eine Datei an, sie landet im passenden Ordner. Mit dem Mikrofon sprichst du die Frage ein, ich schreibe sie hier auf deinem Laptop ab. Dauert dir eine Antwort zu lange, schalte „Schnell“ ein. Magst du es knapper, schalte „Kurz“ ein.',
  },
  {
    view: 'chat',
    target: 'model-picker',
    mood: 'talk',
    since: 2,
    text: () =>
      'Hier wählst du, wer antwortet. Standard bin ich, mit einem Sprachmodell auf deinem Laptop. Hast du Claude, Gemini oder ChatGPT verbunden, kannst du sie hier wählen. Sie sehen nur Ausschnitte aus Ordnern, die du für sie freigegeben hast.',
  },
  {
    view: 'chat',
    target: 'search',
    mood: 'idea',
    text: () => 'Suchst du eine bestimmte Stelle? Tipp hier ein Wort ein. Ich finde es in allen Modulen, auch wenn es anders formuliert ist.',
  },
  {
    view: 'learn',
    tab: 'cards',
    target: 'tab-cards',
    mood: 'idea',
    text: () =>
      'Unter „Lernen“ wartet dein Karteikasten. Ich schlage dir Karten aus einer Datei vor, du kannst aber auch eigene schreiben oder Antworten aus dem Chat speichern. Was du noch nicht so gut kannst, kommt immer zuerst dran.',
  },
  {
    view: 'learn',
    tab: 'cards',
    target: 'tab-quiz',
    mood: 'nod',
    text: () =>
      'Bei „Frag mich ab“ stelle ich dir Fragen zu deinen Unterlagen. Du wählst eine von vier Antworten oder antwortest in eigenen Worten, und ich sage dir, ob es stimmt.',
  },
  {
    view: 'learn',
    tab: 'cards',
    target: 'tab-glossary',
    mood: 'idea',
    text: () => 'Im Glossar sammle ich die wichtigsten Fachbegriffe mit kurzer Erklärung und Quelle. Praktisch vor der Klausur.',
  },
  {
    view: 'settings',
    section: 'erinnerungen',
    target: 'settings-erinnerungen',
    mood: 'nod',
    since: 2,
    text: () =>
      'Ich merke mir, was du mir über dich erzählst, zum Beispiel wann deine Prüfung ist oder dass du Eselsbrücken magst. Sagst du „Merk dir …“, speichere ich es sofort. Hier siehst du alles, was ich mir gemerkt habe, und kannst es ändern oder löschen.',
  },
  {
    view: 'settings',
    section: 'verbindungen',
    target: 'settings-verbindungen',
    mood: 'idea',
    since: 2,
    text: () =>
      'Unter „Verbindungen“ kannst du mehr anschließen, wenn du magst: Claude, Gemini oder ChatGPT mit deinem eigenen Abo, Exa für die Internetsuche, Groq zum schnellen Abschreiben eigener Aufnahmen und dein Uni-Moodle. Jede Kachel führt dich Schritt für Schritt. Nötig ist nichts davon: Ohne Verbindung bleibt alles auf deinem Laptop.',
  },
  {
    view: 'settings',
    section: 'allgemein',
    target: 'answer-style',
    mood: 'idea',
    since: 3,
    text: () =>
      'Hier kannst du mir sagen, wie ich im Chat antworten soll, zum Beispiel „immer mit einer Eselsbrücke“. Willst du es nur kürzer, reicht im Chat der Schalter „Kurz“ unter dem Textfeld.',
  },
  {
    view: 'settings',
    section: 'allgemein',
    target: 'nav-settings',
    mood: 'talk',
    text: () =>
      'Unter dem Zahnrad findest du auch alles andere: hell oder dunkel, deinen Namen und welches Sprachmodell ich benutze. Dort kannst du diesen Rundgang noch einmal starten.',
  },
  {
    view: 'files',
    mood: 'happy',
    text: (name) => `Das war's, ${name}! Leg jetzt dein erstes Modul an und zieh deine Unterlagen hinein. Ich freu mich drauf.`,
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
  const [rect, setRect] = useState<DOMRect | null>(null)
  const step = steps[index]
  const last = index === steps.length - 1

  useEffect(() => {
    go(step.view, step.tab, step.section)
    const measure = () => setRect(step.target ? (document.querySelector(`[data-tour="${step.target}"]`)?.getBoundingClientRect() ?? null) : null)
    const timer = setTimeout(measure, 50) // erst messen, wenn die neue Ansicht steht
    window.addEventListener('resize', measure)
    return () => {
      clearTimeout(timer)
      window.removeEventListener('resize', measure)
    }
  }, [index]) // go ändert sich bei jedem Rendern von App, gemeint ist nur der Schritt

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && done()
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [done])

  return (
    <div role="dialog" aria-modal="true" aria-label="Rundgang mit Vivi" className="fixed inset-0 z-50">
      {rect ? (
        <div
          className="pointer-events-none absolute rounded-lg ring-4 ring-[#00F5D4] transition-all"
          style={{ left: rect.left - 6, top: rect.top - 6, width: rect.width + 12, height: rect.height + 12, boxShadow: '0 0 0 9999px rgb(0 0 0 / 0.45)' }}
        />
      ) : (
        <div className="absolute inset-0 bg-black/45" />
      )}
      <div className="absolute w-[22rem] max-w-[calc(100vw-2rem)] rounded-2xl bg-white p-5 shadow-xl transition-all" style={place(rect)}>
        <div className="flex items-center gap-3">
          <Vivi mood={step.mood} className="h-16 shrink-0" />
          <div>
            <p className="font-semibold">{title}</p>
            <p className="text-sm text-gray-500">
              {index + 1} von {steps.length}
            </p>
          </div>
        </div>
        <p className="mt-3 text-gray-700" aria-live="polite">
          {step.text(name)}
        </p>
        <div className="mt-4 flex items-center justify-end gap-2">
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
          <button autoFocus className={primary} onClick={() => (last ? done() : setIndex((i) => i + 1))}>
            {last ? "Los geht's" : 'Weiter'}
          </button>
        </div>
      </div>
    </div>
  )
}

const CARD = { width: 352, height: 340 } // ungefähr (längster Schritt); reicht, um die Karte im Fenster und neben dem Ziel zu halten

/** Rechts neben schmalen Zielen (Seitenleiste), sonst darunter oder darüber; ohne Ziel in der Mitte. */
function place(rect: DOMRect | null): CSSProperties {
  if (!rect) return { left: '50%', top: '50%', transform: 'translate(-50%, -50%)' }
  const x = (left: number) => Math.min(Math.max(16, left), innerWidth - CARD.width - 16)
  const y = (top: number) => Math.min(Math.max(16, top), innerHeight - CARD.height - 16)
  if (rect.right + 24 + CARD.width < innerWidth && rect.width < innerWidth / 3) return { left: rect.right + 24, top: y(rect.top) }
  if (rect.bottom + 16 + CARD.height < innerHeight) return { left: x(rect.left), top: rect.bottom + 16 }
  const above = rect.top - CARD.height - 16
  return { left: x(rect.left), top: y(above >= 16 ? above : rect.bottom + 16) } // passt beides nicht: unten verdeckt weniger als oben
}
