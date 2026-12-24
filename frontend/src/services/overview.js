/**
 * overview.js — Resumen en audio (1.3): reproduce un guion de dos locutores con las voces del propio sistema.
 * El guion lo genera el modelo local (/api/overview); aquí solo se eligen voces y se encadena la lectura.
 * Puro y probado donde se puede (pickVoices, planScript); la reproducción necesita speechSynthesis real.
 */
import { speakable, ttsAvailable } from './voice.js'

/** Dos voces distintas para A y B. Con una sola voz instalada, B cambia de tono para distinguirse. */
export function pickVoices(voices, lang) {
  const base = String(lang || '').toLowerCase().split(/[-_]/)[0]
  const todas = (voices || []).filter(v => v && v.name)
  const delIdioma = base ? todas.filter(v => String(v.lang || '').toLowerCase().startsWith(base)) : []
  const pool = (delIdioma.length ? delIdioma : todas).slice()
  // Primero las que funcionan sin red (localService), luego el resto; orden estable por nombre
  pool.sort((a, b) => (b.localService === true) - (a.localService === true) || a.name.localeCompare(b.name))
  const a = pool[0] || null
  const b = pool.find(v => v.name !== a?.name) || null
  return { A: { voice: a, pitch: 1 }, B: { voice: b || a, pitch: b ? 1 : 1.35 } }
}

/** Guion del servidor → lista de elementos reproducibles; descarta lo vacío y limpia el Markdown. */
export function planScript(script) {
  return (Array.isArray(script) ? script : [])
    .map(x => ({ s: x?.s === 'B' ? 'B' : 'A', t: speakable(x?.t) }))
    .filter(x => x.t)
}

/**
 * Reproduce el guion turno a turno. Devuelve un controlador {pause, resume, stop, jump(i)}.
 * Los turnos se encadenan a mano (onend) porque las colas largas de speechSynthesis se cortan en Chromium.
 */
export function playOverview(script, { lang, rate = 1, onTurn, onEnd } = {}) {
  const plan = planScript(script)
  const synth = ttsAvailable() ? globalThis.speechSynthesis : null
  if (!synth || !plan.length) { onEnd?.(false); return null }
  const picks = pickVoices(synth.getVoices?.() || [], lang)
  let i = 0, vivo = true, gen = 0
  const hablar = (n) => {
    if (!vivo) return
    if (n < 0) n = 0
    if (n >= plan.length) { vivo = false; onEnd?.(true); return }
    i = n; const mia = ++gen
    synth.cancel()
    const p = picks[plan[n].s]
    const u = new globalThis.SpeechSynthesisUtterance(plan[n].t)
    if (p.voice) u.voice = p.voice
    if (lang) u.lang = p.voice?.lang || lang
    u.pitch = p.pitch; u.rate = rate
    u.onend = () => { if (vivo && mia === gen) hablar(n + 1) }
    u.onerror = (e) => { if (vivo && mia === gen && e?.error !== 'canceled' && e?.error !== 'interrupted') hablar(n + 1) }
    onTurn?.(n, plan[n], plan.length)
    synth.speak(u)
  }
  hablar(0)
  return {
    total: plan.length,
    pause: () => { try { synth.pause() } catch { /* sin voz */ } },
    resume: () => { try { synth.resume() } catch { /* sin voz */ } },
    jump: (n) => hablar(Math.max(0, Math.min(plan.length - 1, n))),
    current: () => i,
    stop: () => { vivo = false; gen++; try { synth.cancel() } catch { /* sin voz */ } onEnd?.(false) },
  }
}
