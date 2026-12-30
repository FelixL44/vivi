import katex from 'katex'
import type { ReactNode } from 'react'
import { unescape } from './api'

/** Wie ein Verweis mit Nummer dargestellt wird; null = als Text lassen. */
type Hook = (n: number, key: number) => ReactNode | null
/** cite: Beleg [n] im Chat; slide: „(Folie n)“ in der Mitschrift, springt in den Folien daneben; quote: Zeile mit dieser Fundstelle markieren;
 *  breaks: Zeilen ohne Leerzeile dazwischen ohne Abstand zeigen (Dateien mit fester Zeilenlänge). */
type Links = { cite?: Hook; slide?: Hook; quote?: string; breaks?: boolean }
type Block = { kind: 'p' | 'h' | 'ul' | 'ol'; lines: string[]; start?: number; follows?: boolean } // follows: direkt unter einer Textzeile; start: erste Nummer bzw. Ebene der Überschrift

const HEADING = ['', 'mt-5 mb-2 text-xl font-semibold first:mt-0', 'mt-4 mb-1 text-lg font-semibold first:mt-0'] // # und ##; tiefer: fett

// Abgesetzte Formeln \[ … \] oder $$ … $$, auch über mehrere Zeilen
const DISPLAY_MATH = /\\\[([\s\S]+?)\\\]|\$\$([\s\S]+?)\$\$/g
// **fett**, Formeln, [n] und „(Interpretation: …)“; Formeln im Satz \( … \) oder $ … $ wie bei Pandoc (kein Leerzeichen
// innen am Rand, keine Ziffer danach), damit „1 $ oder 20 $“ Text bleibt
const TOKENS = /(\(Interpretation:[^()]*\)|\*\*[^*]+\*\*|\\\[[\s\S]+?\\\]|\$\$[\s\S]+?\$\$|\\\(.+?\\\)|\$[^\s$](?:[^$]*?[^\s$])?\$(?!\d)|\[\d+\]|\(Folie \d+\))/g

/** Absätze, Aufzählungen, Überschriften, **fett** und Formeln ohne Markdown-Bibliothek; klappt auch mitten im Schreiben. */
export function Markdown({ text, ...links }: { text: string } & Links) {
  const nodes: ReactNode[] = []
  const add = (part: string) => blocks(part).forEach((b) => nodes.push(block(b, nodes.length, links)))
  let rest = 0
  for (const m of text.matchAll(DISPLAY_MATH)) {
    add(text.slice(rest, m.index))
    nodes.push(<Formula key={nodes.length} tex={m[1] ?? m[2]} display />)
    rest = m.index + m[0].length
  }
  add(text.slice(rest))
  return <>{nodes}</>
}

/** Kurzer Text (Karteikarte, Glossar, Abfrage): **fett** und Formeln; Zeilenumbrüche hält whitespace-pre-wrap außen. */
export const Rich = ({ text }: { text: string }) => <>{inline(text)}</>

function blocks(text: string): Block[] {
  const found: Block[] = []
  let textAbove = false
  for (const line of text.split('\n')) {
    const item = line.match(/^\s*(?:[-*•]|(\d+)[.)])\s+(.*)/)
    const heading = line.match(/^(#{1,4})\s+(.*)/)
    const last = found.at(-1)
    if (item) {
      const kind = item[1] ? 'ol' : 'ul'
      if (last?.kind === kind) last.lines.push(item[2])
      else found.push({ kind, lines: [item[2]], start: item[1] ? Number(item[1]) : undefined })
    } else if (heading) found.push({ kind: 'h', lines: [heading[2]], start: heading[1].length })
    else if (line.trim()) found.push({ kind: 'p', lines: [line], follows: textAbove })
    textAbove = !item && !heading && !!line.trim()
  }
  return found
}

/** Eine Zeile; enthält sie die Fundstelle (quoteOf: ohne Escapes und **), ist sie markiert und der Viewer scrollt hin. */
function line(text: string, links: Links): ReactNode {
  const content = inline(text, links)
  if (!links.quote || !unescape(text).replaceAll('**', '').includes(links.quote)) return content
  return <mark data-mark className="rounded bg-amber-300/60 text-inherit">{content}</mark>
}

function block(b: Block, key: number, links: Links): ReactNode {
  if (b.kind === 'ul' || b.kind === 'ol') {
    const items = b.lines.map((l, j) => <li key={j}>{line(l, links)}</li>)
    return b.kind === 'ul' ? (
      <ul key={key} className="my-2 list-disc space-y-1 pl-6">
        {items}
      </ul>
    ) : (
      <ol key={key} start={b.start} className="my-2 list-decimal space-y-1 pl-6">
        {items}
      </ol>
    )
  }
  return (
    <p key={key} className={b.kind === 'h' ? (HEADING[b.start!] ?? 'mt-4 mb-1 font-semibold first:mt-0') : b.follows && links.breaks ? '-mt-2 mb-2' : 'my-2 first:mt-0 last:mb-0'}>
      {line(b.lines[0], links)}
    </p>
  )
}

function inline(text: string, links: Links = {}): ReactNode[] {
  return text.split(TOKENS).map((part, i) => {
    // Eigene Deutung des Modells (nicht aus den Quellen): sichtbar abgesetzt, damit Belegtes und Gefolgertes nicht verschwimmen
    const own = part.match(/^\(Interpretation:\s*([^()]*)\)$/)
    if (own)
      return (
        <span key={i} className="text-gray-600 italic">
          (<span className="smallcaps not-italic">Interpretation</span> {inline(own[1], links)})
        </span>
      )
    const bold = part.match(/^\*\*(.+)\*\*$/s)
    if (bold) return <strong key={i}>{bold[1]}</strong>
    const display = part.match(/^(?:\\\[([\s\S]+)\\\]|\$\$([\s\S]+)\$\$)$/)
    if (display) return <Formula key={i} tex={display[1] ?? display[2]} display />
    const math = part.match(/^(?:\\\((.+)\\\)|\$(.+)\$)$/s)
    if (math) return <Formula key={i} tex={math[1] ?? math[2]} />
    const n = part.match(/^\[(\d+)\]$/)
    const slide = part.match(/^\(Folie (\d+)\)$/)
    return (n && links.cite?.(Number(n[1]), i)) ?? (slide && links.slide?.(Number(slide[1]), i)) ?? part
  })
}

/** LaTeX-Formel als MathML: zeichnet der Browser selbst, ohne Schriftdateien. Kaputte Formeln bleiben als roter Text sichtbar;
 *  ohne trust (Standard) erlaubt KaTeX keine Links oder Bilder aus Modellantworten. */
function Formula({ tex, display = false }: { tex: string; display?: boolean }) {
  const html = katex.renderToString(tex, { output: 'mathml', displayMode: display, throwOnError: false })
  return <span className={display ? 'my-3 block overflow-x-auto' : undefined} dangerouslySetInnerHTML={{ __html: html }} />
}
