import { useState } from 'react'
import { track } from './api'
import { Modal } from './Dialog'
import { Vivi } from './Onboarding'
import { Choice, field, primary, quiet } from './ui'

export type Question = 'geholfen' | 'genervt' | 'enttaeuscht'
const TEXT: Record<Question, string> = {
  geholfen: 'Was hat dir diese Woche am meisten geholfen?',
  genervt: 'Was hat genervt?',
  enttaeuscht: 'Wie enttäuscht wärst du, wenn es Vivi nicht mehr gäbe?',
}
const ANSWERS: [string, string][] = [
  ['sehr', 'Sehr enttäuscht'],
  ['etwas', 'Etwas enttäuscht'],
  ['gar_nicht', 'Gar nicht'],
]

/** Vivi fragt nach (höchstens 1× pro Woche, entscheidet das Backend). Freitext ist die einzige Ausnahme von der
 *  Inhaltsregel der Nutzungsdaten, deshalb der Hinweis direkt darunter. */
export function Feedback({ question, name, onClose }: { question: Question; name: string; onClose: () => void }) {
  const [answer, setAnswer] = useState<string | null>(null)
  const [text, setText] = useState('')
  const ready = question === 'enttaeuscht' ? answer !== null : text.trim() !== ''

  return (
    <Modal label="Vivi fragt nach" onClose={onClose}>
      <form
        onSubmit={(e) => {
          e.preventDefault()
          track('feedback', { frage: question, antwort: answer ?? undefined, text: text.trim() || undefined })
          onClose()
        }}
        className="w-[30rem] max-w-full space-y-4 p-6"
      >
        <div className="flex items-start gap-4">
          <Vivi mood={question === 'genervt' ? 'angry' : question === 'enttaeuscht' ? 'sad' : 'happy'} className="h-16 shrink-0" />
          <h2 className="pt-2 text-lg font-semibold">
            {name ? `${name}, ` : ''}
            {name ? TEXT[question].charAt(0).toLowerCase() + TEXT[question].slice(1) : TEXT[question]}
          </h2>
        </div>
        {question === 'enttaeuscht' && (
          <Choice label="Deine Antwort" value={answer} options={ANSWERS} onChange={setAnswer} />
        )}
        <textarea
          value={text}
          onChange={(e) => setText(e.target.value)}
          rows={3}
          maxLength={1000}
          aria-label={question === 'enttaeuscht' ? 'Magst du sagen, warum? (freiwillig)' : 'Deine Antwort'}
          placeholder={question === 'enttaeuscht' ? 'Magst du sagen, warum? (freiwillig)' : 'Ein Satz reicht'}
          className={`${field} w-full resize-none`}
        />
        <p className="text-sm text-gray-500">
          Was du hier schreibst, wird genau so mit der anonymen Nutzungsstatistik verschickt. Bitte keine Namen und nichts aus deinen
          Unterlagen.
        </p>
        <div className="flex justify-end gap-2">
          <button type="button" onClick={onClose} className={quiet}>
            Jetzt nicht
          </button>
          <button type="submit" disabled={!ready} className={primary}>
            Schicken
          </button>
        </div>
      </form>
    </Modal>
  )
}
