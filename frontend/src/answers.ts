import { useSyncExternalStore } from 'react'
import { send, streamChat, type Message } from './api.ts'

/** Antwort im Chat, die läuft oder noch niemand gesehen hat. Liegt außerhalb der Ansicht: So läuft sie weiter,
 *  wenn man den Chat verlässt, und ist bei der Rückkehr wieder da. */
export type Answering = {
  chatId: number
  moduleId: number | null
  notebookId: number | null
  model?: string
  messages: Message[] // ganzer Chat samt laufender Antwort
  since: number | null // wartet seit … auf das erste Wort
  active: boolean
  stopping?: boolean
  cancel: () => void // Verbindung trennen; nur solange noch gesucht wird, danach endet der Strom selbst mit „stopped“
  unsaved?: { question: string; error: string | null } // vor dem ersten Wort zu Ende: nichts gespeichert, Frage zurück ins Eingabefeld
}

let all: ReadonlyMap<number, Answering> = new Map()
const listeners = new Set<() => void>()
const subscribe = (listener: () => void) => {
  listeners.add(listener)
  return () => { listeners.delete(listener) }
}

function put(chatId: number, answer: Answering | null) {
  const next = new Map(all)
  if (answer) next.set(chatId, answer)
  else next.delete(chatId)
  all = next
  listeners.forEach((l) => l())
}

function change(chatId: number, patch: (a: Answering) => Partial<Answering>) {
  const answer = all.get(chatId)
  if (answer) put(chatId, { ...answer, ...patch(answer) })
}

export const answers = () => all
export const useAnswers = () => useSyncExternalStore(subscribe, answers)
/** Läuft irgendwo eine Antwort? Rendert nur bei Beginn und Ende neu, nicht bei jedem Wort. */
export const useAnswering = () => useSyncExternalStore(subscribe, () => [...all.values()].some((a) => a.active))

/** Ende gesehen: ab jetzt gilt wieder, was gespeichert ist. */
export const forget = (chatId: number) => put(chatId, null)

/** Zuletzt gefragt und noch nicht gesehen, wo es passt (Modul bzw. Notebook). */
export const unseen = (fits: (a: Answering) => boolean) => [...all.values()].filter(fits).at(-1)

export async function startAnswer(chat: Pick<Answering, 'chatId' | 'moduleId' | 'notebookId' | 'model'>, previous: Message[], question: string) {
  const { chatId } = chat
  let replied = false // irgendein Wort angekommen: dann ist die Frage gespeichert
  let ended = false
  const connection = new AbortController()
  const last = (patch: (m: Message) => Partial<Message>) =>
    change(chatId, ({ messages }) => ({ messages: [...messages.slice(0, -1), { ...messages.at(-1)!, ...patch(messages.at(-1)!) }] }))
  const end = (reason: string | null, id?: number | null) => {
    ended = true
    if (replied) last(() => ({ id, aborted: reason ?? '' }))
    else change(chatId, ({ messages }) => ({ messages: messages.slice(0, -2), unsaved: { question, error: reason } }))
  }
  forget(chatId) // ans Ende der Reihenfolge
  put(chatId, { ...chat, messages: [...previous, { role: 'user', content: question }, { role: 'assistant', content: '' }], since: Date.now(), active: true, cancel: () => connection.abort() })
  try {
    await streamChat(chatId, question, (e) => {
      if (e.type === 'sources') last((m) => ({ sources: e.sources, model: e.model ?? m.model }))
      if (e.type === 'memories') last(() => ({ memories: e.items }))
      if (e.type === 'token') {
        replied = true
        change(chatId, () => ({ since: null }))
        last((m) => ({ content: m.content + e.text }))
      }
      if (e.type === 'restart') {
        change(chatId, () => ({ since: Date.now() }))
        last(() => ({ content: '' }))
      }
      if (e.type === 'stopped') end(null, e.message_id)
      if (e.type === 'error') end(e.detail)
      if (e.type === 'done') {
        ended = true
        last((m) => ({ id: e.message_id, model: e.model ?? m.model }))
      }
    }, chat.model, connection.signal)
    if (!ended) end('Die Verbindung zu Vivi ist abgerissen.')
  } catch (e) {
    if (!ended) end(connection.signal.aborted ? null : (e as Error).message)
  } finally {
    change(chatId, () => ({ since: null, active: false, stopping: false }))
  }
}

/** Beendet auch die Anfrage ans Modell. Die Antwort endet dann über ihren eigenen Strom („stopped“). */
export async function stopAnswer(chatId: number) {
  change(chatId, () => ({ stopping: true }))
  try {
    // ok = false: Die Frage ist noch nicht beim Backend angekommen, gleich noch einmal
    while (all.get(chatId)?.stopping && !(await send<{ ok: boolean }>('POST', `/chats/${chatId}/stop`)).ok) await new Promise((r) => setTimeout(r, 300))
    // Während der Suche wartet das Backend auf das Suchmodell und merkt den Stopp erst danach: hier gleich Schluss machen
    const answer = all.get(chatId)
    if (answer?.stopping && answer.since && !answer.messages.at(-1)?.sources) answer.cancel()
  } catch (e) {
    change(chatId, () => ({ stopping: false }))
    throw e
  }
}
