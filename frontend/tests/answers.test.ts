import assert from 'node:assert/strict'
import test from 'node:test'
import { answers, forget, startAnswer, stopAnswer, unseen } from '../src/answers.ts'

/** Backend-Attrappe: Ereignisse per emit(), „Stopp“ ruft onStop. */
function backend(onStop: () => void = () => {}) {
  let stream!: ReadableStreamDefaultController<Uint8Array>
  const body = new ReadableStream<Uint8Array>({ start: (c) => { stream = c } })
  globalThis.fetch = (async (url: string) => {
    if (!url.endsWith('/stop')) return new Response(body)
    onStop()
    return Response.json({ ok: true })
  }) as typeof fetch
  return {
    emit: (event: object) => stream.enqueue(new TextEncoder().encode(JSON.stringify(event) + '\n')),
    close: () => stream.close(),
  }
}
const chat = { chatId: 1, moduleId: 7, notebookId: null }

test('a finished answer waits until it has been seen', async () => {
  const b = backend()
  const done = startAnswer(chat, [], 'Was ist Bindung?')
  assert.equal(unseen((a) => a.moduleId === 7)?.active, true)
  b.emit({ type: 'sources', sources: [] })
  b.emit({ type: 'token', text: 'Ein ' })
  b.emit({ type: 'token', text: 'Band.' })
  b.emit({ type: 'done', message_id: 4 })
  b.close()
  await done
  const answer = unseen((a) => a.moduleId === 7)!
  assert.deepEqual([answer.active, answer.since, answer.messages.at(-1)?.content, answer.messages.at(-1)?.id, answer.messages.at(-1)?.aborted],
    [false, null, 'Ein Band.', 4, undefined])
  forget(1)
  assert.equal(answers().size, 0)
})

test('stopping before the first word gives the question back, afterwards it keeps the partial answer', async () => {
  let b = backend(() => { b.emit({ type: 'stopped', message_id: null }); b.close() })
  let done = startAnswer(chat, [], 'Frage?')
  await stopAnswer(1)
  await done
  assert.deepEqual([answers().get(1)?.messages, answers().get(1)?.unsaved], [[], { question: 'Frage?', error: null }])

  b = backend(() => { b.emit({ type: 'stopped', message_id: 9 }); b.close() })
  done = startAnswer(chat, [], 'Frage?')
  b.emit({ type: 'token', text: 'Halb' })
  await stopAnswer(1)
  await done
  const last = answers().get(1)?.messages.at(-1)
  assert.deepEqual([last?.content, last?.aborted, last?.id, answers().get(1)?.unsaved], ['Halb', '', 9, undefined])
})

test('an answer that just breaks off is not shown as finished', async () => {
  const b = backend()
  const done = startAnswer(chat, [], 'Frage?')
  b.emit({ type: 'token', text: 'Halb' })
  b.close()
  await done
  assert.match(answers().get(1)?.messages.at(-1)?.aborted ?? '', /abgerissen/)
})

test('stopping while the backend is still searching does not wait for the search', async () => {
  globalThis.fetch = ((url: string, init: RequestInit) => url.endsWith('/stop') ? Promise.resolve(Response.json({ ok: true }))
    : new Promise((_, reject) => init.signal!.addEventListener('abort', () => reject(new Error('abgebrochen'))))) as typeof fetch
  const done = startAnswer(chat, [], 'Frage?')
  await new Promise((r) => setTimeout(r)) // Anfrage ist draußen
  await stopAnswer(1)
  await done
  assert.deepEqual([answers().get(1)?.active, answers().get(1)?.unsaved], [false, { question: 'Frage?', error: null }])
  forget(1)
})
