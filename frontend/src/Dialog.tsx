import { useLayoutEffect, useRef, useState, type ReactNode } from 'react'

// Eigener Dialog statt window.prompt/confirm: die funktionieren im App-Fenster (WebKit) nicht zuverlässig
type Ask = {
  title: string
  message?: string
  input?: string
  options?: { value: string; label: string }[]
  confirm?: string
  danger?: boolean
}

export function useDialog() {
  const [state, setState] = useState<(Ask & { resolve: (v: string | null) => void }) | null>(null)
  const ask = (a: Ask) => new Promise<string | null>((resolve) => setState({ ...a, resolve }))
  const close = (value: string | null) => {
    state?.resolve(value)
    setState(null)
  }
  // React kann aufeinanderfolgende Dialoge bündeln; jeder Schritt braucht seinen eigenen Eingabewert.
  return { ask, dialog: state && <DialogView key={state.title} {...state} onClose={close} /> }
}

function DialogView({ title, message, input, options, confirm = 'OK', danger, onClose }: Ask & { onClose: (v: string | null) => void }) {
  const [value, setValue] = useState(input ?? options?.[0]?.value ?? '')
  const field = 'w-full rounded-md border border-gray-300 px-3 py-2 focus:outline-2 focus:outline-blue-500'

  return (
    <Modal label={title} onClose={() => onClose(null)}>
      <form
        onSubmit={(e) => {
          e.preventDefault()
          if (input === undefined || value.trim()) onClose(value)
        }}
        className="w-[26rem] max-w-full space-y-4 p-6"
      >
        <h2 className="text-lg font-semibold">{title}</h2>
        {message && <p className="text-gray-600">{message}</p>}
        {input !== undefined && (
          <input data-autofocus aria-label={title} value={value} onChange={(e) => setValue(e.target.value)} className={field} />
        )}
        {options && (
          <select data-autofocus aria-label={title} value={value} onChange={(e) => setValue(e.target.value)} className={field}>
            {options.map((o) => (
              <option key={o.value} value={o.value}>
                {o.label}
              </option>
            ))}
          </select>
        )}
        <div className="flex justify-end gap-2 pt-2">
          <button type="button" onClick={() => onClose(null)} className="rounded-md px-4 py-2 hover:bg-gray-100">
            Abbrechen
          </button>
          <button
            type="submit"
            data-autofocus={input === undefined && !options ? true : undefined}
            className={`rounded-full px-4 py-2 font-medium text-white ${danger ? 'bg-red-600 hover:bg-red-700' : 'bg-blue-600 hover:bg-blue-700'}`}
          >
            {confirm}
          </button>
        </div>
      </form>
    </Modal>
  )
}

/** Fokus auf das innerste `data-autofocus`; `autoFocus` von React greift, bevor der Dialog offen ist. */
function show(dialog: HTMLDialogElement) {
  dialog.showModal()
  ;[...dialog.querySelectorAll<HTMLElement>('[data-autofocus]')].at(-1)?.focus()
}

/** Jedes Fenster über der App: nativer Dialog, also bleibt der Fokus darin und kehrt beim Schließen zurück. Ohne `onClose` schließt Esc nicht.
 *  `outside`: ein Klick daneben schließt auch (nur, wo dabei nichts Getipptes verloren geht). */
export function Modal({ label, onClose, outside, className = 'rounded-xl bg-white shadow-xl', children }: {
  label: string; onClose?: () => void; outside?: boolean; className?: string; children: ReactNode
}) {
  const ref = useRef<HTMLDialogElement>(null)
  useLayoutEffect(() => { // nicht useEffect: beim Abbau ist der Dialog dort schon weg und gibt den Fokus nicht zurück
    const dialog = ref.current!
    show(dialog)
    return () => dialog.close()
  }, [])
  return (
    <dialog
      ref={ref}
      aria-label={label}
      className={`m-auto p-0 text-gray-900 backdrop:bg-black/40 ${className}`}
      onClick={(e) => outside && e.target === e.currentTarget && onClose?.()}
      onCancel={(e) => {
        if (e.target !== e.currentTarget) return // eine Dateiauswahl darin wurde abgebrochen
        e.preventDefault()
        onClose?.()
      }}
      onClose={(e) => {
        // Chromium schließt beim zweiten Esc trotz preventDefault selbst: wieder öffnen und fragen wie beim ersten
        if (e.currentTarget.open || !e.currentTarget.isConnected) return
        show(e.currentTarget)
        onClose?.()
      }}
    >
      {children}
    </dialog>
  )
}
