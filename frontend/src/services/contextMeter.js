// P64: medidor de contexto, SEPARADO del progreso de la tarea (nunca se pinta como % de avance).
// status: 'unknown' (sin datos o sin ventana) · 'estimated' · 'stale' (cambió el modelo o la configuración desde la medida).
// Lo «medido» de Ollama (prompt_eval_count) son los tokens EVALUADOS en el turno: con caché de prefijo no es la ocupación
// total, así que se muestra aparte y no se suma. Un 0 o un null nunca se presentan como medición.

export function meter(ctx, { currentModel = null, currentNumCtx = null } = {}) {
  if (!ctx || !ctx.num_ctx || !(ctx.input_estimated > 0)) return { status: 'unknown', model: ctx?.model || currentModel || null }
  const stale = (currentModel && ctx.model && currentModel !== ctx.model) || (currentNumCtx && currentNumCtx !== ctx.num_ctx)
  const reserve = Math.max(0, Math.round(ctx.num_ctx * 0.18))         // reserva de salida (misma que core/budget.py)
  const input = ctx.input_estimated
  return {
    status: stale ? 'stale' : 'estimated',
    model: ctx.model, window: ctx.num_ctx, input, reserve_output: reserve,
    free: Math.max(0, ctx.num_ctx - reserve - input),
    ratio: Math.min(1, input / Math.max(1, ctx.num_ctx - reserve)),
    evaluated: ctx.evaluated_measured > 0 ? ctx.evaluated_measured : null,
    at: ctx.measured_at || null,
    warn: stale ? 'changed' : (input / Math.max(1, ctx.num_ctx - reserve) > 0.85 ? 'near_full' : null),
  }
}

/** Tras compactar, el medidor queda desactualizado hasta la próxima respuesta. */
export const afterCompaction = (m) => (m.status === 'unknown' ? m : { ...m, status: 'stale', warn: 'compacted' })
