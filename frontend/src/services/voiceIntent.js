/**
 * voiceIntent.js — NEW-21: qué hace la interfaz con la respuesta de POST /api/voice/intent (lógica pura, sin dependencias).
 * «Parar» solo corta la lectura en voz alta; cancelar exige nombrar la tarea y lo decide el servidor sobre el run correcto.
 */
export function voiceAction(r) {
  if (r?.error_key) return { notice: r.error_key }
  switch (r?.action) {
    case 'stop_speech': return { stopSpeech: true, notice: 'vi.speech_stopped' }
    case 'cancel_task': return { notice: r.cancelled ? 'vi.cancelled' : 'vi.not_cancelled' }
    case 'redirect_task': return { notice: 'vi.redirected' }
    case 'progress': return { notice: 'vi.progress', args: { status: r.progress?.status || '', n: r.progress?.tools_done ?? 0 } }
    case 'aside': return { aside: r.text || '' }
    case 'new_task': return { send: r.text || '' }
    default: return { input: r?.text || '', notice: 'vi.unclear' }
  }
}

/** Petición al servidor: el texto ya transcrito en local y el run que el usuario está mirando (si lo hay). */
export async function postVoiceIntent(text, runId, post) {
  const r = await post('/api/voice/intent', { text, run_id: runId || undefined, id: `voz-${Date.now()}` })
  const a = voiceAction(r)
  return r?.error_key ? { ...a, input: text } : a        // error: lo dictado no se pierde, queda en el cuadro
}
