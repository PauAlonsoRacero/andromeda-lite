import test from 'node:test'
import assert from 'node:assert/strict'
import { fileState, reviewBody, nextAction, summaryParts } from '../src/services/review.js'

test('fileState: conflicto manda sobre pendiente; lo revisado se conserva', () => {
  assert.equal(fileState({ review: 'pending', conflict: false }), 'pending')
  assert.equal(fileState({ review: 'pending', conflict: true }), 'conflict')
  assert.equal(fileState({ review: 'accepted', conflict: true }), 'accepted')
  assert.equal(fileState({ review: 'rejected', conflict: false }), 'rejected')
  assert.equal(fileState({}), 'pending')
})
test('reviewBody: solo accept|reject; force solo al rechazar', () => {
  assert.deepEqual(reviewBody('a.txt', 'accept'), { path: 'a.txt', action: 'accept' })
  assert.deepEqual(reviewBody('a.txt', 'reject', true), { path: 'a.txt', action: 'reject', force: true })
  assert.deepEqual(reviewBody('a.txt', 'accept', true), { path: 'a.txt', action: 'accept' })
  assert.throws(() => reviewBody('a.txt', 'bypass'))
})
test('nextAction: un conflicto pide confirmar antes de forzar', () => {
  assert.equal(nextAction({ status: 409, data: { conflicts: ['a.txt'] } }), 'confirm_force')
  assert.equal(nextAction({ status: 200, data: { success: true } }), 'done')
  assert.equal(nextAction({ status: 500, data: {} }), 'error')
})
test('summaryParts', () => {
  assert.deepEqual(summaryParts({ files: 3, accepted: 1, rejected: 1, pending: 1 }), { total: 3, reviewed: 2, pending: 1, allDone: false })
  assert.equal(summaryParts({ files: 2, accepted: 1, rejected: 1, pending: 0 }).allDone, true)
  assert.equal(summaryParts(null).total, 0)
})

// ── revisión por bloque ──
import { hasHunks, hunkBody, hunkOutcome, hunkDoneKey, hunkActions, hunkKeyAction, nextHunkIndex } from '../src/services/review.js'

test('fileState: parcial y mixto son estados propios y no los pisa el conflicto', () => {
  assert.equal(fileState({ review: 'partial', conflict: true }), 'partial')
  assert.equal(fileState({ review: 'mixed', conflict: false }), 'mixed')
})
test('summaryParts: partial cuenta como sin terminar; mixed como revisado', () => {
  assert.deepEqual(summaryParts({ files: 4, accepted: 1, rejected: 0, pending: 1, partial: 1, mixed: 1 }), { total: 4, reviewed: 2, pending: 2, allDone: false })
  assert.equal(summaryParts({ files: 2, accepted: 1, rejected: 0, pending: 0, partial: 0, mixed: 1 }).allDone, true)
})
test('hasHunks: solo con lista no vacía', () => {
  assert.equal(hasHunks({ hunks: [{ id: '0-a' }] }), true)
  assert.equal(hasHunks({ hunks: null, hunks_reason: 'binary' }), false)
  assert.equal(hasHunks({ hunks: [] }), false)
  assert.equal(hasHunks(undefined), false)
})
test('hunkBody: id obligatorio y acción válida', () => {
  assert.deepEqual(hunkBody('a.txt', '1-abc', 'reject'), { path: 'a.txt', action: 'reject', hunk: '1-abc' })
  assert.throws(() => hunkBody('a.txt', '', 'reject'))
  assert.throws(() => hunkBody('a.txt', '1-abc', 'bypass'))
})
test('hunkOutcome: distingue edición a mano, bloque obsoleto y archivo no revisable por bloque', () => {
  assert.equal(hunkOutcome({ status: 200, data: {} }), 'done')
  assert.equal(hunkOutcome({ status: 409, data: { error_key: 'err.code_edited_after', conflicts: ['a'] } }), 'conflict')
  assert.equal(hunkOutcome({ status: 409, data: { error_key: 'err.code_hunk_stale' } }), 'stale')
  assert.equal(hunkOutcome({ status: 400, data: { error_key: 'err.code_hunk_unsupported' } }), 'unsupported')
  assert.equal(hunkOutcome({ status: 400, data: { detail: 'x' } }), 'error')
  assert.equal(hunkOutcome({ status: 500, data: {} }), 'error')
})
test('hunkDoneKey y hunkActions', () => {
  assert.equal(hunkDoneKey('pending', 'reject'), 'rejected')
  assert.equal(hunkDoneKey('rejected', 'accept'), 'reapplied')
  assert.equal(hunkDoneKey('pending', 'accept'), 'accepted')
  assert.deepEqual(hunkActions('pending'), ['accept', 'reject'])
  assert.deepEqual(hunkActions('accepted'), ['reject'])
  assert.deepEqual(hunkActions('rejected'), ['accept'])
})
test('hunkKeyAction: A, R y flechas; nada con Ctrl/Cmd/Alt', () => {
  assert.equal(hunkKeyAction({ key: 'a' }), 'accept')
  assert.equal(hunkKeyAction({ key: 'R' }), 'reject')
  assert.equal(hunkKeyAction({ key: 'ArrowDown' }), 'next')
  assert.equal(hunkKeyAction({ key: 'j' }), 'next')
  assert.equal(hunkKeyAction({ key: 'ArrowUp' }), 'prev')
  assert.equal(hunkKeyAction({ key: 'k' }), 'prev')
  assert.equal(hunkKeyAction({ key: 'a', ctrlKey: true }), null)
  assert.equal(hunkKeyAction({ key: 'r', metaKey: true }), null)
  assert.equal(hunkKeyAction({ key: 'Tab' }), null)
  assert.equal(hunkKeyAction(null), null)
})
test('nextHunkIndex: no da la vuelta ni se sale', () => {
  assert.equal(nextHunkIndex(0, 3, 'next'), 1)
  assert.equal(nextHunkIndex(2, 3, 'next'), 2)
  assert.equal(nextHunkIndex(0, 3, 'prev'), 0)
  assert.equal(nextHunkIndex(1, 3, 'prev'), 0)
  assert.equal(nextHunkIndex(0, 0, 'next'), -1)
})
