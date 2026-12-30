import { useState } from 'react'
import { send } from './api'
import type { LearnTab, View } from './App'
import { Modal } from './Dialog'
import { Icon } from './Icon'
import { Vivi } from './Onboarding'
import { Choice, field, navRow, primary, quiet } from './ui'

type Kind = 'fehler' | 'idee'
const KINDS: [Kind, string][] = [
  ['fehler', 'Fehler'],
  ['idee', 'Idee'],
]
// nur der Bereich, nie Modul oder Datei (feedback.Report.page nimmt nichts anderes an)
const PAGES: Record<Exclude<View, 'learn'> | LearnTab, string> = {
  files: 'Dateien', chat: 'Chat', settings: 'Einstellungen', search: 'Suche', inbox: 'Eingang', notebooks: 'Notebooks',
  cards: 'Karteikarten', quiz: 'Frag mich ab', glossary: 'Glossar',
}  // prettier-ignore

/** „Fehler oder Idee melden“ unten in der Seitenleiste. Beim Schließen bleibt der Text stehen, bis er gesendet ist. */
export function Report({ view, learnTab, name }: { view: View; learnTab: LearnTab; name: string }) {
  const [open, setOpen] = useState(false)
  const [kind, setKind] = useState<Kind>('fehler')
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [sent, setSent] = useState<boolean | null>(null) // null = noch nicht abgeschickt, false = gespeichert, geht später raus
  const page = PAGES[view === 'learn' ? learnTab : view]

  async function submit() {
    if (busy) return
    setBusy(true)
    setError(null)
    try {
      setSent((await send<{ sent: boolean }>('POST', '/feedback/report', { kind, text, page })).sent)
      setText('')
    } catch (e) {
      setError((e as Error).message)
    }
    setBusy(false)
  }

  return (
    <>
      <div className="mx-3 border-t border-dotted border-gray-400 pb-2 *:border-b-0">
        <button data-tour="report" onClick={() => { setSent(null); setOpen(true) }} className={navRow(false)}>
          <span className="grid w-5 place-items-center"><Icon name="report" /></span> Fehler oder Idee melden
        </button>
      </div>
      {open && (
        <Modal label="Fehler oder Idee melden" onClose={() => setOpen(false)}>
          {sent === null ? (
            <form
              onSubmit={(e) => {
                e.preventDefault()
                submit()
              }}
              className="w-[30rem] max-w-full space-y-4 p-6"
            >
              <div className="flex items-center gap-4">
                <Vivi mood={kind === 'fehler' ? 'surprised' : 'idea'} className="h-16 shrink-0" />
                <h2 className="text-lg font-semibold">{kind === 'fehler' ? 'Was klappt nicht?' : 'Was wünschst du dir?'}</h2>
              </div>
              <Choice label="Art der Meldung" value={kind} options={KINDS} onChange={setKind} />
              <textarea
                data-autofocus
                value={text}
                onChange={(e) => setText(e.target.value)}
                rows={5}
                maxLength={2000}
                aria-label={kind === 'fehler' ? 'Was klappt nicht?' : 'Was wünschst du dir?'}
                placeholder={kind === 'fehler' ? 'Was wolltest du tun, und was ist stattdessen passiert?' : 'Was würde dir beim Lernen helfen?'}
                className={`${field} w-full resize-none`}
              />
              <p className="text-sm text-gray-600">
                Dein Text geht an den Entwickler von Vivi, zusammen mit {name ? `deinem Namen („${name}“), ` : ''}dem Bereich „{page}“
                {kind === 'fehler' ? ', der Version von Vivi und den Eckdaten deines Laptops (System, Prozessor, Arbeitsspeicher)' : ' und der Version von Vivi'}.
                Gespeichert wird das bei Linear (USA). Schreib bitte nichts aus deinen Unterlagen hinein.
              </p>
              {error && <p role="alert" className="text-sm text-red-800">{error}</p>}
              <div className="flex justify-end gap-2">
                <button type="button" onClick={() => setOpen(false)} className={quiet}>
                  Abbrechen
                </button>
                <button type="submit" disabled={!text.trim() || busy} className={primary}>
                  {busy ? 'Sende …' : 'Senden'}
                </button>
              </div>
            </form>
          ) : (
            <div className="w-[26rem] max-w-full space-y-4 p-6">
              <div role="status" className="flex items-center gap-4">
                <Vivi mood={sent ? 'happy' : 'nod'} className="h-16 shrink-0" />
                <div>
                  <h2 className="text-lg font-semibold">Danke{name ? `, ${name}` : ''}!</h2>
                  <p className="text-gray-600">
                    {sent ? 'Deine Meldung ist angekommen.' : 'Deine Meldung ist gespeichert, aber noch nicht angekommen. Vivi schickt sie beim nächsten Öffnen noch einmal.'}
                  </p>
                </div>
              </div>
              <div className="flex justify-end">
                <button autoFocus onClick={() => setOpen(false)} className={primary}>
                  Schließen
                </button>
              </div>
            </div>
          )}
        </Modal>
      )}
    </>
  )
}
