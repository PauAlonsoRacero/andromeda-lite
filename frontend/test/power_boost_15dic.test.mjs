import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import { acceptPower, boostLevel, powerText, setPowerBoost } from '../src/services/powerBoost.js'
import { FORCE_MODEL } from '../src/services/escalation.js'
import { applyEvents, emptyRun } from '../src/services/agentRun.js'

const S = { model: 'qwen3.5:9b', from_level: 'mid', to_level: 'high', reason: 'context', num_ctx_from: 32768, num_ctx_to: 65536, think_from: false, think_to: true }

test('aceptar fija la potencia para el MISMO modelo y lo fija (sin descargar nada)', () => {
  const ev = []
  assert.equal(acceptPower(S, (n, m) => ev.push([n, m])), true)
  assert.deepEqual(ev, [[FORCE_MODEL, 'qwen3.5:9b']])
  assert.equal(boostLevel('qwen3.5:9b'), 'high')
  assert.equal(boostLevel('otro:7b'), null)          // otro modelo: la potencia no se hereda
  assert.equal(boostLevel(''), null)
  setPowerBoost(null)
  assert.equal(boostLevel('qwen3.5:9b'), null)
  assert.equal(acceptPower({}, () => assert.fail('no debe emitir')), false)
})

test('el evento del agente llega al estado', () => {
  const r = applyEvents(emptyRun(), [{ type: 'power_suggested', ...S }], 1)
  assert.equal(r.power.to_level, 'high'); assert.equal(r.power.reason, 'context'); assert.equal(r.power.model, 'qwen3.5:9b')
})

test('texto de la tarjeta con niveles y contexto en k', () => {
  const t = (k) => ({ 'pw.context': 'ctx {from}→{to} {ctx}', 'ux.power.mid': 'Equilibrado', 'ux.power.high': 'Potente' }[k] || k)
  assert.equal(powerText(S, t, 'pw.context'), 'ctx Equilibrado→Potente 32k → 64k')
  assert.equal(powerText({ ...S, num_ctx_to: 32768 }, t, 'pw.context'), 'ctx Equilibrado→Potente ')
})

test('claves de la tarjeta en los 6 idiomas', () => {
  for (const l of ['es', 'en', 'de', 'zh', 'fr', 'ca']) {
    const src = fs.readFileSync(new URL(`../src/i18n/${l}.js`, import.meta.url), 'utf8')
    for (const k of ['pw.context', 'pw.stuck', 'pw.unverified', 'pw.complex', 'pw.accept', 'pw.think']) assert.ok(src.includes(`'${k}'`), `${l}: ${k}`)
  }
})

test('chat y agente envían la potencia del mismo modelo', () => {
  const chat = fs.readFileSync(new URL('../src/components/Chat.jsx', import.meta.url), 'utf8')
  const sse = fs.readFileSync(new URL('../src/services/sse.js', import.meta.url), 'utf8')
  const ag = fs.readFileSync(new URL('../src/stores/agent.js', import.meta.url), 'utf8')
  assert.ok(chat.includes('const selectedBoost = armed?.level || boostLevel(selectedModel)'))
  assert.ok(chat.includes('power_level: selectedBoost'))
  assert.ok(chat.includes('requestContext: agentContext'))
  assert.ok(chat.includes('conversation_id: sendConv'))
  assert.equal((sse.match(/power_level,/g) || []).length >= 2, true)
  assert.ok(ag.includes('power: boostLevel(model) || undefined'))
})
