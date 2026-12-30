import { useEffect, useState } from 'react'
import { send, type Settings } from './api'
import { button } from './Files'

/** Updates der Mac-App (backend/studirag/updates.py). Nur sichtbar, wenn Vivi über die App gestartet wurde. */
type Release = { version: string; notes: string }
type Check = { current: string; available: Release | null; managed: boolean }

const primary = 'rounded-full bg-blue-600 px-4 py-2 font-medium text-white hover:bg-blue-700 disabled:opacity-50'

function useInstall() {
  const [installing, setInstalling] = useState(false)
  const [error, setError] = useState<string | null>(null)
  async function install(release: Release) {
    setError(null)
    setInstalling(true)
    try {
      await send('POST', `/updates/install/${release.version}`) // danach beendet sich Vivi, der Starter öffnet die neue Version
    } catch (e) {
      setInstalling(false)
      setError((e as Error).message)
    }
  }
  const overlay = installing && (
    <div role="status" aria-live="polite" className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4">
      <div className="max-w-md rounded-lg bg-white p-6 shadow-xl">
        <p className="font-semibold">Vivi wird aktualisiert</p>
        <p className="mt-2 text-gray-700">Ich lade die neue Version und richte sie ein. Das kann ein paar Minuten dauern, danach öffne ich mich von selbst neu.</p>
      </div>
    </div>
  )
  return { install, installing, error, overlay }
}

/** Hinweis oben in der App: beim Öffnen höchstens einmal am Tag nachsehen (nur mit ihrer Zustimmung). */
export function UpdateBanner({ settings, busy }: { settings: Settings; busy: boolean }) {
  const [release, setRelease] = useState<Release | null>(null)
  const [later, setLater] = useState(false)
  const { install, error, overlay } = useInstall()

  useEffect(() => {
    let alive = true
    if (settings.updates_managed && settings.auto_updates && settings.onboarded) {
      send<Check>('POST', '/updates/check?automatic=true')
        .then((r) => alive && setRelease(r.available))
        .catch(() => {}) // ohne Netz: still beim nächsten Mal
    }
    return () => {
      alive = false
    }
  }, [settings.updates_managed, settings.auto_updates, settings.onboarded])

  if (settings.update_failed && !later)
    return (
      <div role="status" className="mb-4 flex items-start justify-between gap-3 rounded-md border border-gray-300 bg-white px-4 py-3">
        <span>Die neue Version ließ sich nicht starten. Du arbeitest wieder mit der bisherigen, deine Daten sind wie vorher.</span>
        <button className={button} onClick={() => setLater(true)}>OK</button>
      </div>
    )
  if (!release || later) return null
  return (
    <div role="status" className="mb-4 rounded-md border border-gray-300 bg-white px-4 py-3">
      <p>
        <span className="font-semibold">Vivi {release.version} ist da.</span> {release.notes}
      </p>
      {error && <p className="mt-2 text-red-700">{error}</p>}
      <div className="mt-3 flex flex-wrap items-center gap-2">
        <button className={primary} disabled={busy} onClick={() => install(release)}>
          Jetzt aktualisieren
        </button>
        <button className={button} onClick={() => setLater(true)}>
          Später
        </button>
        {busy && <span className="text-sm text-gray-600">Geht, sobald Vivi gerade nichts schreibt oder abschreibt.</span>}
      </div>
      {overlay}
    </div>
  )
}

/** Einstellungen → Updates */
export function UpdateSettings({ settings, save, busy }: { settings: Settings; save: (changes: Partial<Settings>) => void; busy: boolean }) {
  const [release, setRelease] = useState<Release | null>(null)
  const [message, setMessage] = useState<string | null>(null)
  const [checking, setChecking] = useState(false)
  const { install, error, overlay } = useInstall()

  async function check() {
    setChecking(true)
    setMessage(null)
    try {
      const r = await send<Check>('POST', '/updates/check')
      setRelease(r.available)
      if (!r.available) setMessage('Du hast die neueste Version.')
    } catch (e) {
      setMessage((e as Error).message)
    } finally {
      setChecking(false)
    }
  }

  return (
    <>
      <p>Du nutzt Vivi {settings.app_version}.</p>
      <label className="flex items-start gap-3">
        <input
          type="checkbox"
          checked={settings.auto_updates === true}
          onChange={(e) => save({ auto_updates: e.target.checked })}
          className="mt-1 h-4 w-4"
        />
        <span>
          <span className="font-medium">Beim Öffnen nach Updates suchen</span>
          <span className="block text-gray-600">Höchstens einmal am Tag fragt Vivi bei felixlick.me nach der neuesten Versionsnummer. Dabei geht nichts von dir mit.</span>
        </span>
      </label>
      <div className="flex flex-wrap items-center gap-2">
        <button className={button} disabled={checking} onClick={check}>
          {checking ? 'Suche …' : 'Jetzt nach Updates suchen'}
        </button>
        {message && <span className="text-gray-600">{message}</span>}
      </div>
      {release && (
        <div className="space-y-2">
          <p>
            <span className="font-semibold">Vivi {release.version} ist da.</span> {release.notes}
          </p>
          <button className={primary} disabled={busy} onClick={() => install(release)}>
            Jetzt aktualisieren
          </button>
        </div>
      )}
      {error && <p className="text-red-700">{error}</p>}
      {overlay}
    </>
  )
}
