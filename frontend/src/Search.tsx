import { useEffect, useState, type ReactNode } from 'react'
import { send, type CardSource, type SearchHit } from './api'
import { page, PageHeader } from './ui'

type Props = { query: string; openSource: (s: CardSource, position: number) => void }

export function Search({ query, openSource }: Props) {
  const [hits, setHits] = useState<SearchHit[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    send<SearchHit[]>('POST', '/search', { query, k: 20 }).then(setHits, (e) => setError(e.message))
  }, [query])

  // Wörter ab 3 Zeichen hervorheben; Treffer über die Bedeutung (ohne das Wort) zeigen einfach den Anfang
  const terms = query.split(/\s+/).filter((t) => t.length >= 3)
  const pattern = terms.length ? new RegExp(`(${terms.map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|')})`, 'gi') : null

  return (
    <div className={page}>
      <PageHeader title={`Suche: „${query}“`} />
      {error && (
        <p role="alert" className="rounded-md border border-red-200 bg-red-50 px-4 py-3 text-red-800">
          {error}
        </p>
      )}
      {!hits && !error && (
        <p role="status" className="text-gray-600">
          Suche …
        </p>
      )}
      {hits?.length === 0 && <p className="text-gray-600">In deinen Unterlagen wurde nichts dazu gefunden.</p>}
      {hits && hits.length > 0 && (
        <ul className="space-y-3">
          {hits.map((h, i) => (
            <li key={i} className="rounded-lg border border-gray-200 bg-white p-4">
              <button className="font-medium text-blue-700 hover:underline" onClick={() => openSource(h, i + 1)}>
                {h.label}
              </button>
              <p className="text-sm text-gray-500">{[h.module, h.folder].filter(Boolean).join(' › ')}</p>
              <p className="mt-2 max-w-[75ch] text-gray-700">{highlight(snippet(h.text, pattern), pattern)}</p>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

/** Etwa 300 Zeichen rund um die erste Fundstelle. */
function snippet(text: string, pattern: RegExp | null) {
  const at = pattern ? text.search(pattern) : -1
  const start = Math.max(0, at - 120)
  const cut = text.slice(start, start + 300)
  return `${start > 0 ? '… ' : ''}${cut}${start + 300 < text.length ? ' …' : ''}`
}

function highlight(text: string, pattern: RegExp | null): ReactNode[] {
  if (!pattern) return [text]
  // split mit Klammergruppe: ungerade Stellen sind die Fundstellen
  return text.split(pattern).map((part, i) =>
    i % 2 ? (
      <mark key={i} className="rounded bg-amber-300/60 text-inherit">
        {part}
      </mark>
    ) : (
      part
    ),
  )
}
