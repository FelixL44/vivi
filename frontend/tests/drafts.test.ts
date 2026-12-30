import assert from 'node:assert/strict'
import test from 'node:test'
import { draft, draftKey, leftOff, setDraft, setOpenedChat } from '../src/drafts.ts'

test('every chat and every new chat of a module or notebook keeps its own draft', () => {
  const keys = [draftKey(null, null, null), draftKey(null, 7, null), draftKey(null, 7, 3), draftKey(7, 7, null), draftKey(3, 7, null)]
  keys.forEach((key, i) => setDraft(key, `Frage ${i}`))
  assert.deepEqual(keys.map(draft), ['Frage 0', 'Frage 1', 'Frage 2', 'Frage 3', 'Frage 4'])
  setDraft(keys[1], (old) => `${old}?`)
  assert.equal(draft(keys[1]), 'Frage 1?')
  setDraft(keys[1], '')
  assert.equal(draft(keys[1]), '')
  assert.equal(draft(keys[0]), 'Frage 0')
})

test('a place is left off with an open chat or an unfinished question', () => {
  assert.equal(leftOff(9, null), false)
  setDraft(draftKey(null, 9, null), '  ')
  assert.equal(leftOff(9, null), false)
  setDraft(draftKey(null, 9, null), 'Was ist')
  assert.equal(leftOff(9, null), true)
  setDraft(draftKey(null, 9, null), '')
  setOpenedChat(9, null, 4)
  assert.equal(leftOff(9, null), true)
  setOpenedChat(9, null, null)
  assert.equal(leftOff(9, null), false)
})
