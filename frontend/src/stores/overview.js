/** overview.js (store) — estado del reproductor del resumen en audio. Solo un resumen a la vez. */
import { createSignal } from 'solid-js'
import axios from 'axios'
import { errorMessage } from '../services/errors.js'
import { playOverview } from '../services/overview.js'
import { stopSpeaking } from '../services/voice.js'
import { lang } from './i18n.js'
import { t } from './i18n.js'

export const [overview, setOverview] = createSignal(null)   // null = cerrado | { phase, error, turn, total, who, text, paused }
let ctl = null

export function closeOverview() {
  try { ctl?.stop() } catch { /* ya parado */ }
  ctl = null; setOverview(null)
}

export async function startOverview(text, style = 'dialogue') {
  closeOverview(); stopSpeaking()
  setOverview({ phase: 'loading', error: '', turn: 0, total: 0, who: 'A', text: '', paused: false })
  let script
  try {
    const r = await axios.post('/api/overview', { text, style }, { timeout: 200000 })
    script = r.data?.script || []
  } catch (e) { setOverview({ phase: 'error', error: errorMessage(e), turn: 0, total: 0, who: 'A', text: '', paused: false }); return }
  if (!script.length) { setOverview({ phase: 'error', error: t('ov.none'), turn: 0, total: 0, who: 'A', text: '', paused: false }); return }
  if (!overview()) return                                    // el usuario cerró mientras se generaba
  ctl = playOverview(script, {
    lang: lang(),
    onTurn: (n, item, total) => setOverview({ phase: 'play', error: '', turn: n + 1, total, who: item.s, text: item.t, paused: false }),
    onEnd: (terminado) => { ctl = null; if (terminado) setOverview(o => o && { ...o, phase: 'done', paused: false }) },
  })
  if (!ctl) setOverview({ phase: 'error', error: t('ov.no_voice'), turn: 0, total: 0, who: 'A', text: '', paused: false })
}

export function togglePause() {
  const o = overview()
  if (!ctl || !o) return
  if (o.paused) ctl.resume(); else ctl.pause()
  setOverview({ ...o, paused: !o.paused })
}
export const skip = (d) => { if (ctl) { ctl.jump(ctl.current() + d); setOverview(o => o && { ...o, paused: false }) } }
