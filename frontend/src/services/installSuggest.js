/** installSuggest.js — 15-dic: el orquestador PROPONE activar o instalar algo que no está activo y vendría bien para la tarea
 * (un plugin apagado, un conector MCP del catálogo o una skill que solo se lanza con «/nombre»). Aquí solo hay lógica pura y
 * llamadas a rutas que ya existían; nada se instala sin que la persona pulse el botón de la ventana emergente.
 *  · plugin → POST /api/plugins/{id} {enabled:true} (reversible en Ajustes → Plugins)
 *  · mcp    → POST /api/mcp/catalog/review y /install con el perfil de aislamiento recomendado: entra DESACTIVADO
 *  · skill  → escribe «/nombre » en el cuadro de mensaje (no envía nada) */
import { createSignal } from 'solid-js'

export const [installSuggestion, setInstallSuggestion] = createSignal(null)   // { s, conv, incognito } | null

export const ACTIONS = { plugin: 'enable', mcp: 'review', skill: 'use' }

/** Normaliza lo que llega (evento del agente o respuesta de /api/capabilities/install-suggest). null si no vale. */
export function normalize(s) {
  if (!s || typeof s !== 'object' || !ACTIONS[s.kind] || typeof s.ref !== 'string' || !s.ref) return null
  return { id: String(s.id || `${s.kind}:${s.ref}`), kind: s.kind, ref: s.ref, name: String(s.name || s.ref).slice(0, 80),
           description: String(s.description || '').slice(0, 240), action: ACTIONS[s.kind], why: s.why || {},
           needs_keys: Array.isArray(s.needs_keys) ? s.needs_keys.slice(0, 6) : [], domains: Array.isArray(s.domains) ? s.domains.slice(0, 6) : [],
           network: String(s.network || ''), warning: String(s.warning || '') }
}

/** Motivo legible: «mencionas GitHub», «la tarea fue a api.github.com», «coincide con: issues, repo». `t` = tp(). */
export function whyText(s, t) {
  const w = s?.why || {}
  const partes = []
  if (w.named) partes.push(t('pmn.isg_why_named').replace('{x}', w.named))
  if (w.host) partes.push(t('pmn.isg_why_host').replace('{x}', w.host))
  if (w.missing_tool) partes.push(t('pmn.isg_why_tool').replace('{x}', w.missing_tool))
  if (!partes.length && Array.isArray(w.terms) && w.terms.length) partes.push(t('pmn.isg_why_terms').replace('{x}', w.terms.slice(0, 4).join(', ')))
  return partes.join(' · ')
}

/** Ejecuta lo que la persona aceptó. `post(url, body)` devuelve el JSON. Devuelve {ok, key, detail?}. */
export async function accept(s, post, { onUseSkill } = {}) {
  if (s.kind === 'skill') { onUseSkill?.(`/${s.ref} `); return { ok: true, key: 'pmn.isg_done_skill' } }
  if (s.kind === 'plugin') {
    const r = await post(`/api/plugins/${encodeURIComponent(s.ref)}`, { enabled: true })
    return r?.success ? { ok: true, key: 'pmn.isg_done_plugin' } : { ok: false, key: r?.quarantine ? 'pmn.isg_err_quarantine' : 'pmn.isg_err' }
  }
  const i = s.ref.indexOf('::')
  if (i <= 0) return { ok: false, key: 'pmn.isg_err' }
  const source = s.ref.slice(0, i), id = s.ref.slice(i + 2)
  const rev = await post('/api/mcp/catalog/review', { source, id })
  if (!rev?.review_token) return { ok: false, key: 'pmn.isg_err' }
  const iso = rev.recommended_isolation || {}
  const r = await post('/api/mcp/catalog/install', { source, id, review_token: rev.review_token, profile: iso.profile, domains: iso.domains })
  return r?.id ? { ok: true, key: 'pmn.isg_done_mcp' } : { ok: false, key: 'pmn.isg_err', detail: r?.error || '' }
}

/** Respuesta de la persona: accept | later | never (solo se guarda el id; en incógnito nada). */
export function answer(s, choice, post, { conv = 'chat', incognito = false } = {}) {
  return post('/api/capabilities/install-suggest/answer', { id: s.id, choice, conv, incognito }).catch(() => null)
}
