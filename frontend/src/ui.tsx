import type { ReactNode } from 'react'

/** Gemeinsame Bausteine: Seitenkopf, Knöpfe, Felder und zwei Umschalter. Der Fokusrahmen steht in index.css. */

/** Hauptaktion, höchstens eine je Bereich. */
export const primary = 'rounded-full bg-blue-600 px-4 py-1.5 font-medium text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-50'
export const danger = 'rounded-full bg-red-700 px-4 py-1.5 font-medium text-white hover:bg-red-800'
/** Jede andere Aktion. */
export const button =
  'rounded-sm bg-gray-900/5 px-3 py-1.5 hover:bg-mint hover:text-ink disabled:cursor-not-allowed disabled:opacity-40 disabled:hover:bg-gray-900/5 disabled:hover:text-inherit'
/** Abbrechen, Später: neben einer Hauptaktion. */
export const quiet = 'rounded-sm px-3 py-1.5 text-gray-700 hover:bg-gray-100 disabled:opacity-50'
export const field = 'rounded-md border border-gray-400 bg-white px-3 py-1.5'
/** Zeile einer Seitenleiste: gepunktete Trennlinie, aktiv = violetter Balken links. */
export const navRow = (active: boolean) =>
  `flex w-full items-center gap-2 border-b border-dotted border-gray-400 px-3 py-2 text-left text-sm ${active ? 'bg-blue-50 font-medium text-blue-800 shadow-[inset_2px_0_0_var(--color-blue-600)]' : 'hover:bg-gray-100'}`
/** Reiter: wechselt die Ansicht (Bereiche, Lernen). */
export const tab = (active: boolean) => `smallcaps rounded-sm py-2 ${active ? 'bg-gray-900 text-white' : 'bg-gray-900/5 hover:bg-mint hover:text-ink'}`

/** Breite aller Seiten außer Chat, Notebooks und Einstellungen. */
export const page = 'max-w-4xl'

/** Kopf jeder Seite: Der Titel steht überall an derselben Stelle, die Aktionen rechts daneben oder darunter. */
export function PageHeader({ title, note, children }: { title: string; note?: ReactNode; children?: ReactNode }) {
  return (
    <header className="mb-6">
      <div className="flex min-h-9 flex-wrap items-center gap-x-4 gap-y-3">
        <h1 title={title} tabIndex={-1} className="min-w-0 flex-1 basis-80 truncate text-3xl font-light tracking-[-0.04em]">{title}</h1>
        {children && <div className="flex min-w-0 flex-wrap items-center gap-2">{children}</div>}
      </div>
      {note && <div className="mt-2 max-w-[75ch] whitespace-pre-wrap text-gray-600">{note}</div>}
    </header>
  )
}

/** Eins auswählen: ein Wert oder Filter, die Ansicht bleibt. */
export function Choice<T extends string>({ label, value, options, onChange }: { label: string; value: T | null; options: readonly (readonly [T, string])[]; onChange: (v: T) => void }) {
  return (
    <div role="group" aria-label={label} className="inline-flex flex-wrap rounded-md bg-gray-200 p-0.5">
      {options.map(([id, text]) => (
        <button key={id} type="button" onClick={() => onChange(id)} aria-pressed={value === id}
          className={`rounded-sm px-3 py-1 text-sm ${value === id ? 'bg-white text-blue-700 ring-1 ring-blue-600' : 'text-gray-700 hover:bg-gray-100'}`}>
          {text}
        </button>
      ))}
    </div>
  )
}
