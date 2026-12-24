/**
 * voice.js — Chat por voz (1.3).
 *  · Dictado: graba con MediaRecorder y envía el audio al backend (/api/voice/transcribe),
 *    que transcribe EN LOCAL. No se usa el reconocimiento del navegador: en Chromium/WebView2
 *    manda el audio a servidores de Google y en WKWebView no es fiable.
 *  · Lectura en voz alta: voces del propio sistema (speechSynthesis). Se ordenan por naturalidad (las «Premium/Mejoradas/Natural» primero,
 *    las de efecto del sistema fuera) y las que viajan a un servidor se marcan. Un motor neuronal propio no está incluido.
 */
import axios from 'axios'

const MIMES = ['audio/webm;codecs=opus', 'audio/webm', 'audio/ogg;codecs=opus', 'audio/mp4']

export function pickMime(isSupported = (m) => globalThis.MediaRecorder?.isTypeSupported?.(m)) {
  return MIMES.find(m => { try { return isSupported(m) } catch { return false } }) || ''
}

/** Texto apto para leer: sin código, sin imágenes, sin sintaxis Markdown. */
export function speakable(md) {
  return String(md || '')
    .replace(/```[\s\S]*?```/g, ' ')
    .replace(/`([^`]*)`/g, '$1')
    .replace(/!\[[^\]]*\]\([^)]*\)/g, ' ')
    .replace(/\[([^\]]+)\]\([^)]*\)/g, '$1')
    .replace(/^\s{0,3}#{1,6}\s+/gm, '')
    .replace(/(\*\*|__|\*|_|~~)/g, '')
    .replace(/^\s*[-*+]\s+/gm, '')
    .replace(/^\s*>\s?/gm, '')
    .replace(/\|/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
}

/** Parte el texto en frases de ≤ max caracteres (las voces del SO se cortan con textos largos). */
export function chunkForSpeech(text, max = 220) {
  const out = []
  let cur = ''
  for (const s of (text.match(/[^.!?…\n]+[.!?…]*\s*/g) || [text])) {
    if ((cur + s).length > max && cur) { out.push(cur.trim()); cur = '' }
    if (s.length > max) { for (let i = 0; i < s.length; i += max) out.push(s.slice(i, i + max).trim()); continue }
    cur += s
  }
  if (cur.trim()) out.push(cur.trim())
  return out.filter(Boolean)
}

export const ttsAvailable = () => typeof speechSynthesis !== 'undefined' && typeof SpeechSynthesisUtterance !== 'undefined'
export const micAvailable = () => !!(globalThis.navigator?.mediaDevices?.getUserMedia && globalThis.MediaRecorder)

// Voces de novedad de macOS: suenan a robot o a juguete y no sirven para leer una respuesta.
const NOVELTY = /^(albert|bad news|bahh|bells|boing|bubbles|cellos|good news|jester|organ|superstar|trinoids|whisper|wobble|zarvox|fred|junior|kathy|ralph|princess|deranged|hysterical|pipe organ)\b/i
const NATURAL = /(premium|enhanced|mejorada|améliorée|erweitert|neural|natural|siri|hd\b|studio|wavenet)/i

/** Cómo de natural es una voz del sistema (0 = de efecto, 3 = de las mejores) y si manda el texto a un servidor. */
export function voiceInfo(v) {
  const name = String(v?.name || '')
  if (NOVELTY.test(name)) return { score: 0, natural: false, online: false, novelty: true }
  const online = v?.localService === false
  let score = 1
  if (NATURAL.test(name)) score = 3
  else if (/compact/i.test(name)) score = 0.5
  return { score, natural: score >= 3, online, novelty: false }
}

/** Voces del idioma pedido (o todas si no hay), de más a menos natural; las que van a la nube, detrás de las locales de igual calidad. */
export function rankVoices(voices, lang) {
  const base = String(lang || '').toLowerCase().split(/[-_]/)[0]
  const todas = (voices || []).filter(v => v && v.name)
  const delIdioma = base ? todas.filter(v => String(v.lang || '').toLowerCase().startsWith(base)) : []
  const pool = (delIdioma.length ? delIdioma : todas).filter(v => !voiceInfo(v).novelty)
  return pool.map(v => ({ voice: v, ...voiceInfo(v) }))
    .sort((a, b) => b.score - a.score || a.online - b.online || a.voice.name.localeCompare(b.voice.name))
}

/** La voz elegida (por voiceURI/nombre) si existe; si no, la mejor del idioma. */
export function chooseVoice(voices, lang, wanted = '') {
  const w = (voices || []).find(v => wanted && (v.voiceURI === wanted || v.name === wanted))
  return w || rankVoices(voices, lang)[0]?.voice || null
}

export function speak(markdown, lang, opts = {}) {
  if (!ttsAvailable()) return false
  const parts = chunkForSpeech(speakable(markdown))
  if (!parts.length) return false
  stopSpeaking()
  const voice = chooseVoice(speechSynthesis.getVoices?.() || [], lang, opts.voice)
  const rate = Math.min(2, Math.max(0.5, Number(opts.rate) || 1))
  for (const p of parts) {
    const u = new SpeechSynthesisUtterance(p)
    if (voice) { u.voice = voice; u.lang = voice.lang || lang }
    else if (lang) u.lang = lang
    u.rate = rate
    speechSynthesis.speak(u)
  }
  return true
}
// Otros motores (voz neuronal) se registran aquí para que «parar» y «¿está hablando?» los incluyan sin importarse en círculo.
const _stoppers = [], _speakers = []
export function registerEngine(stop, speaking) { _stoppers.push(stop); _speakers.push(speaking) }
export function stopSpeaking() {
  for (const f of _stoppers) { try { f() } catch { /* motor ya parado */ } }
  try { if (ttsAvailable()) speechSynthesis.cancel() } catch { /* sin voz */ }
}
export const isSpeaking = () => {
  try { if (_speakers.some(f => f())) return true; return ttsAvailable() && speechSynthesis.speaking } catch { return false }
}

/** Estado del dictado local en el backend. */
export async function voiceStatus() {
  try { return (await axios.get('/api/voice/status')).data } catch { return { stt: { available: false, reasons: [] } } }
}

export async function transcribe(blob, language = 'auto') {
  const fd = new FormData()
  fd.append('audio', blob, 'voz.webm')
  const r = await axios.post('/api/voice/transcribe', fd, { params: { language } })
  return (r.data?.text || '').trim()
}

/** Grabadora: start() pide el micrófono; stop() devuelve el Blob y libera el micrófono. */
export async function startRecording() {
  const stream = await navigator.mediaDevices.getUserMedia({ audio: true })
  const mime = pickMime()
  const rec = new MediaRecorder(stream, mime ? { mimeType: mime } : undefined)
  const chunks = []
  rec.ondataavailable = (e) => { if (e.data?.size) chunks.push(e.data) }
  rec.start()
  const release = () => stream.getTracks().forEach(t => t.stop())
  return {
    stop: () => new Promise((resolve) => {
      rec.onstop = () => { release(); resolve(new Blob(chunks, { type: rec.mimeType || mime || 'audio/webm' })) }
      if (rec.state !== 'inactive') rec.stop(); else { release(); resolve(new Blob(chunks)) }
    }),
    cancel: () => { rec.onstop = null; try { if (rec.state !== 'inactive') rec.stop() } catch { /* ya parada */ } release() },
  }
}

/**
 * Dictado: si el motor está en la app y el modelo no está descargado, lo baja una vez en segundo plano (ajuste «Descargar el modelo de voz
 * automáticamente», activado por defecto: ese ajuste es el consentimiento y se puede apagar). Devuelve el motivo de no hacerlo, o 'started'.
 */
export async function ensureVoiceModel(post = (u, b) => axios.post(u, b).then(r => r.data), get = (u) => axios.get(u).then(r => r.data)) {
  try {
    const info = await get('/api/voice/model')
    if (!info?.package) return 'no_engine'
    if (info.installed) return 'installed'
    if (['downloading', 'verifying'].includes(info.job?.status)) return 'busy'
    if (info.job?.status === 'error') return 'failed_before'
    await post('/api/voice/model/install', { model: 'base', consent: true })
    return 'started'
  } catch { return 'error' }
}
