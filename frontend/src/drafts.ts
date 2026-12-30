import { useSyncExternalStore } from 'react'

/** Angefangene Fragen und der offene Chat je Modul bzw. Notebook. Liegt wie answers.ts außerhalb der Ansicht:
 *  Ein Blick in eine Datei kostet sonst beides. Nach dem Beenden weg. */
const drafts = new Map<string, string>()
const opened = new Map<string, number | null>()
const listeners = new Set<() => void>()
const subscribe = (listener: () => void) => {
  listeners.add(listener)
  return () => { listeners.delete(listener) }
}

const place = (moduleId: number | null, notebookId: number | null) => `${moduleId}/${notebookId}`
/** Jeder Chat hat seinen Entwurf, der noch nicht angelegte „Neue Chat“ einen je Modul bzw. Notebook. */
export const draftKey = (chatId: number | null, moduleId: number | null, notebookId: number | null) =>
  chatId === null ? `neu ${place(moduleId, notebookId)}` : String(chatId)

export const draft = (key: string) => drafts.get(key) ?? ''
export const useDraft = (key: string) => useSyncExternalStore(subscribe, () => draft(key))
export function setDraft(key: string, next: string | ((old: string) => string)) {
  drafts.set(key, typeof next === 'string' ? next : next(draft(key)))
  listeners.forEach((l) => l())
}

export const openedChat = (moduleId: number | null, notebookId: number | null) => opened.get(place(moduleId, notebookId)) ?? null
export const setOpenedChat = (moduleId: number | null, notebookId: number | null, chatId: number | null) => { opened.set(place(moduleId, notebookId), chatId) }
/** Wartet dort ein offener Chat oder eine angefangene Frage? */
export const leftOff = (moduleId: number | null, notebookId: number | null) => {
  const chatId = openedChat(moduleId, notebookId)
  return chatId !== null || draft(draftKey(null, moduleId, notebookId)).trim() !== ''
}
