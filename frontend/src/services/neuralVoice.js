/**
 * neuralVoice.js — Lectura en voz alta con la voz NEURONAL local (Piper, backend /api/voice/speak) y, si no hay o falla, las voces del
 * sistema. El texto se parte en frases: mientras suena una, la siguiente ya se está sintetizando (sin huecos largos entre frases).
 * Las dependencias (red, audio) se inyectan para probarlo con node --test.
 */
import axios from 'axios'
import { chunkForSpeech, speakable, speak, registerEngine } from './voice.js'

export const NEURAL_CHUNK = 380          // el motor aguanta frases más largas que las voces del SO; el backend acepta hasta 1500

/** ¿Hay una voz neuronal instalada para `lang`? Devuelve su id o null. Puro. */
export function neuralVoiceFor(status, lang, wanted = '') {
  if (!status?.engine?.installed) return null
  const ok = (status.voices || []).filter(v => v.installed)
  if (wanted && ok.some(v => v.id === wanted)) return wanted
  const base = String(lang || '').split('-')[0].toLowerCase()
  return ok.find(v => v.lang === base)?.id || null
}

/** Decide el motor: 'neural' | 'system'. `engine` = ajuste del usuario ('auto' | 'neural' | 'system'). Puro. */
export function pickEngine(engine, status, lang, wanted = '') {
  if (engine === 'system') return 'system'
  return neuralVoiceFor(status, lang, wanted) ? 'neural' : 'system'
}

// ── estado compartido ────────────────────────────────────────────────────────────────────────
let _gen = 0
let _audio = null
let _url = ''
let _cache = { at: 0, value: null }

function freeAudio() {
  try { _audio?.pause?.() } catch { /* ya parado */ }
  if (_url) { try { URL.revokeObjectURL(_url) } catch { /* nada */ } }
  _audio = null; _url = ''
}
export function stopNeural() { _gen++; freeAudio() }
registerEngine(stopNeural, () => !!_audio && !_audio.paused)

export async function neuralStatus(get = (u) => axios.get(u).then(r => r.data), now = Date.now(), force = false) {
  if (!force && _cache.value && now - _cache.at < 20000) return _cache.value
  try { _cache = { at: now, value: await get('/api/voice/tts') } } catch { _cache = { at: now, value: null } }
  return _cache.value
}
export const forgetNeuralStatus = () => { _cache = { at: 0, value: null } }

const realDeps = {
  fetchWav: async (text, lang, voice, rate) => (await axios.post('/api/voice/speak', { text, lang, voice, rate }, { responseType: 'blob' })).data,
  play: (blob) => new Promise((resolve, reject) => {
    _url = URL.createObjectURL(blob)
    const a = new Audio(_url)
    _audio = a
    a.onended = () => { freeAudio(); resolve() }
    a.onerror = () => { freeAudio(); reject(new Error('audio')) }
    a.onpause = () => { if (_audio !== a) resolve() }          // parada desde fuera
    a.play().catch(reject)
  }),
}

/**
 * Lee `markdown` con la voz neuronal. Devuelve { ok, rest }: `rest` son las frases que NO llegaron a sonar si algo falla a medias,
 * para que quien llama las lea con otra voz en vez de empezar de cero.
 */
export async function speakNeural(markdown, lang, opts = {}, deps = realDeps) {
  const parts = chunkForSpeech(speakable(markdown), NEURAL_CHUNK)
  if (!parts.length) return { ok: false, rest: [] }
  stopNeural()
  const my = _gen
  let next = deps.fetchWav(parts[0], lang, opts.voice || '', opts.rate || 1)
  next.catch?.(() => {})                       // el error se gestiona al esperarla; evita «rechazo no capturado» si se cancela antes
  for (let i = 0; i < parts.length; i++) {
    let blob
    try { blob = await next } catch { return my === _gen ? { ok: false, rest: parts.slice(i) } : { ok: true, rest: [] } }
    if (my !== _gen) return { ok: true, rest: [] }
    next = i + 1 < parts.length ? deps.fetchWav(parts[i + 1], lang, opts.voice || '', opts.rate || 1) : null
    next?.catch?.(() => {})
    try { await deps.play(blob) } catch { return my === _gen ? { ok: false, rest: parts.slice(i) } : { ok: true, rest: [] } }
    if (my !== _gen) return { ok: true, rest: [] }
  }
  return { ok: true, rest: [] }
}

/**
 * Punto de entrada único para leer una respuesta: elige motor según el ajuste y lo que haya instalado, y cae a las voces del sistema
 * si la neuronal falla. `opts`: { engine:'auto'|'neural'|'system', neuralVoice, voice (del sistema), rate }.
 */
export async function speakAuto(markdown, lang, opts = {}) {
  const status = opts.engine === 'system' ? null : await neuralStatus()
  const vid = neuralVoiceFor(status, lang, opts.neuralVoice)
  if (pickEngine(opts.engine, status, lang, opts.neuralVoice) === 'neural') {
    const r = await speakNeural(markdown, lang, { voice: vid, rate: opts.rate })
    if (r.ok) return 'neural'
    if (r.rest.length) { speak(r.rest.join(' '), lang, { voice: opts.voice, rate: opts.rate }); return 'system' }
    return 'neural'
  }
  speak(markdown, lang, { voice: opts.voice, rate: opts.rate })
  return 'system'
}
