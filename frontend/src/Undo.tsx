import { useEffect, useRef, useState } from 'react'
import { send } from './api'

type Deleted = { undo: number; text: string; after: (id: number) => unknown; focus: boolean }

/** „Gelöscht · Rückgängig“ für Karten, Begriffe und Erinnerungen. Gelöscht ist sofort, die Leiste holt nur zurück. */
export function useUndo() {
  const [last, setLast] = useState<Deleted | null>(null)
  /** Löscht `path` und zeigt die Leiste. `after` lädt neu, nach dem Zurückholen mit der ID des Eintrags.
   *  `focus: false` beim Üben, damit 1/2 und die Leertaste bei der Karte bleiben. */
  async function remove(path: string, text: string, after: (id?: number) => unknown, focus = true) {
    const { undo } = await send<{ undo: number }>('DELETE', path)
    setLast({ undo, text, after, focus })
    await after()
  }
  const bar = (
    <div role="status" className="pointer-events-none fixed right-0 bottom-6 left-64 z-20 flex justify-center px-6">
      {last && <Bar key={last.undo} {...last} onClose={() => setLast((l) => (l?.undo === last.undo ? null : l))} />}
    </div>
  )
  return { remove, bar }
}

function Bar({ undo, text, after, focus, onClose }: Deleted & { onClose: () => void }) {
  const [error, setError] = useState<string | null>(null)
  const [paused, setPaused] = useState(false)
  const button = useRef<HTMLButtonElement>(null)
  useEffect(() => {
    if (focus) button.current?.focus() // der gelöschte Eintrag hatte den Fokus; sonst fängt die Tastatur oben neu an
  }, [])
  useEffect(() => {
    if (paused) return
    const timer = setTimeout(onClose, 10_000)
    return () => clearTimeout(timer)
  }, [paused])

  async function restore() {
    try {
      const { id } = await send<{ id: number }>('POST', `/undo/${undo}`)
      await after(id)
      document.querySelector('main')?.focus()
      onClose()
    } catch (e) {
      setError((e as Error).message)
    }
  }

  return (
    <div
      className="pointer-events-auto flex max-w-lg items-center gap-4 rounded-md bg-gray-900 py-2 pr-2 pl-4 text-sm text-white shadow-lg"
      onMouseEnter={() => setPaused(true)}
      onMouseLeave={() => setPaused(false)}
      onFocus={(e) => setPaused(e.target.matches(':focus-visible'))}
      onBlur={() => setPaused(false)}
    >
      <span className="min-w-0 truncate">{error ?? text}</span>
      {!error && (
        <button ref={button} onClick={restore} className="shrink-0 rounded-sm bg-white px-3 py-1.5 font-medium text-gray-900 hover:bg-mint hover:text-ink">
          Rückgängig
        </button>
      )}
    </div>
  )
}
