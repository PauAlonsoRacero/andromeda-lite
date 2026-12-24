/** powerBoost.js — 15-dic: subir la POTENCIA del MISMO modelo (más contexto y/o razonamiento), como «Opus en high».
 * El orquestador lo SUGIERE (evento `power_suggested` del agente o `power_suggestion` en el final del chat); la persona acepta.
 * Aceptar fija ese modelo (para que el orquestador no cambie de LLM) y recuerda el nivel solo para ESE modelo durante la sesión.
 * No descarga nada: el mismo modelo se recarga con más contexto en la siguiente petición (Ollama lo hace solo). */
import { createSignal } from 'solid-js'
import { FORCE_MODEL } from './escalation.js'

export const [powerBoost, setPowerBoost] = createSignal(null)          // { model, level } | null

export function boostLevel(model) {
  const b = powerBoost()
  return b && model && b.model === model ? b.level : null
}

export function acceptPower(s, emitFn) {
  if (!s?.model || !s?.to_level) return false
  setPowerBoost({ model: s.model, level: s.to_level })
  emitFn(FORCE_MODEL, s.model)
  return true
}

const k = (n) => (n ? `${Math.round(n / 1024)}k` : '')

/** Texto de la tarjeta: {from}/{to} son los nombres de nivel traducidos y {ctx} el salto de contexto si lo hay. */
export function powerText(s, t, key) {
  const ctx = s.num_ctx_to > s.num_ctx_from ? `${k(s.num_ctx_from)} → ${k(s.num_ctx_to)}` : ''
  return t(key).replace('{from}', t('ux.power.' + s.from_level)).replace('{to}', t('ux.power.' + s.to_level)).replace('{ctx}', ctx)
}

// One explicit boost for the next turn of this conversation. The normal model preference stays unchanged.
const [boosts,setBoosts]=createSignal(new Map())
export function armedBoost(conv){return boosts().get(conv)}
export function armBoost(s,conv,message){
  if(!s?.model||!s?.to_level||!conv)return
  const next=new Map(boosts())
  if(next.get(conv)?.message===message)next.delete(conv)
  else next.set(conv,{conv,message,model:s.model,level:s.to_level})
  setBoosts(next)
}
// Repetir la misma oferta tras consumirla no aporta otra mejora.
const [accepted,setAccepted] = createSignal(new Map())
export function alreadyBoosted(conv,s) {
  const prior = accepted().get(conv)
  return !!prior && prior.model === s?.model && prior.level === s?.to_level
}
export function takeBoost(conv){
  const next=armedBoost(conv)
  if(!next)return null
  const history = new Map(accepted())
  history.delete(conv)
  history.set(conv, {model:next.model, level:next.level})
  if (history.size > 100) history.delete(history.keys().next().value)
  setAccepted(history)
  const rest=new Map(boosts())
  rest.delete(conv)
  setBoosts(rest)
  return next
}
