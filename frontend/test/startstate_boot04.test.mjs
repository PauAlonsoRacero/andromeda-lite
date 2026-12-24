import test from 'node:test'
import assert from 'node:assert/strict'
import { decideStart, firstPendingStep, migrateKeys, ollamaInstallCommand, STEPS } from '../src/services/startstate.js'

test('migración de la clave antigua: quien ya lo hizo no lo repite', () => {
  assert.deepEqual(migrateKeys({ startDone: null, onboardingDone: 'true' }), { startDone: 'done', write: 'done' })
  assert.equal(decideStart({ onboardingDone: true, ollama: false, hasModels: false }).show, false)
  assert.equal(decideStart({ startDone: 'done', onboardingDone: null, ollama: false }).show, false)
})
test('cuatro escenarios de Ollama y modelos', () => {
  const sin = { startDone: null, onboardingDone: null }
  // Ollama ausente
  assert.equal(decideStart({ ...sin, ollama: false, hasModels: false }).show, true)
  assert.equal(firstPendingStep({ ollama: false }), 'ollama')
  // Ollama presente, sin modelos
  assert.equal(decideStart({ ...sin, ollama: true, hasModels: false }).show, true)
  assert.equal(firstPendingStep({ ollama: true, hasModels: false }), 'models')
  // Con modelos pero sin activar
  assert.equal(firstPendingStep({ ollama: true, hasModels: true, hasActive: false }), 'activate')
  // Con modelos y activo: no se molesta y se marca hecho
  assert.deepEqual(decideStart({ ...sin, ollama: true, hasModels: true, hasActive: true }), { show: false, step: null, reminder: false, write: 'done' })
})
test('saltar deja un recordatorio solo si falta algo', () => {
  assert.equal(decideStart({ startDone: 'skipped', ollama: false, hasModels: false }).reminder, true)
  assert.equal(decideStart({ startDone: 'skipped', ollama: true, hasModels: true }).reminder, false)
})
test('comando literal por plataforma y pasos', () => {
  assert.equal(ollamaInstallCommand('Darwin'), 'brew install ollama')
  assert.ok(ollamaInstallCommand('Windows').startsWith('winget'))
  assert.ok(ollamaInstallCommand('Linux').includes('ollama.com/install.sh'))
  assert.deepEqual(STEPS, ['hello', 'ollama', 'models', 'activate', 'ready'])
})
