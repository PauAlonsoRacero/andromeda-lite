/** projectPage.js — piezas de la página de un proyecto: dictado del compositor y fechas. Salen de ProjectsPanel.jsx (tope de tamaño). */
import { createSignal, onCleanup } from 'solid-js'
import { lang, t } from '../stores/i18n.js'
import { startRecording, transcribe, voiceStatus } from './voice.js'

/** Graba, transcribe en el equipo y entrega el texto con `append`, solo si se sigue en el mismo proyecto (`key`). */
export function createDictation({ key, append, fail }) {
  const [rec, setRec] = createSignal(null)
  const [dictating, setDictating] = createSignal(false)
  function stopDictation() { rec()?.cancel?.(); setRec(null) }
  onCleanup(stopDictation)
  async function dictate() {
    if (dictating()) return
    const r = rec(), pid = key()
    setDictating(true); fail('')
    try {
      if (r) {
        setRec(null)
        const text = (await transcribe(await r.stop(), lang()))?.trim()
        if (!text) fail(t('voice.nothing'))
        else if (pid === key()) append(text)
      } else if (!(await voiceStatus())?.stt?.available) fail(t('voice.needs_model'))
      else {
        const started = await startRecording()
        if (pid === key()) setRec(started); else started.cancel()
      }
    } catch (e) { fail(e?.name === 'NotAllowedError' ? t('voice.denied') : e?.response?.data?.detail || t('voice.error')) }
    finally { setDictating(false) }
  }
  return { rec, dictating, stopDictation, dictate }
}

export function ago(iso) {
  const d = (new Date(iso).getTime() - Date.now()) / 1000
  if (!isFinite(d)) return ''
  const f = new Intl.RelativeTimeFormat(lang() || undefined, { numeric: 'auto' }), a = Math.abs(d)
  if (a < 3600) return f.format(Math.round(d / 60), 'minute')
  if (a < 86400) return f.format(Math.round(d / 3600), 'hour')
  return f.format(Math.round(d / 86400), 'day')
}

export function shortDate(iso) {
  const d = new Date(iso)
  if (isNaN(d)) return ''
  return new Intl.DateTimeFormat(lang() || undefined, { day: 'numeric', month: 'short', ...(d.getFullYear() === new Date().getFullYear() ? {} : { year: 'numeric' }) }).format(d)
}

export function load() {
  try { return JSON.parse(localStorage.getItem('andromeda_projects') || '[]') }
  catch { return [] }
}
export function persist(list) {
  try { localStorage.setItem('andromeda_projects', JSON.stringify(list))
    window.dispatchEvent(new Event('andromeda:projects-changed')) } catch { /* carga de fondo: un fallo puntual no debe molestar al usuario */ }
}
