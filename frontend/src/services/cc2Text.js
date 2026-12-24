// cc2Text.js — textos de las fichas CC del agente C2 (meta /goal, consola de agentes, modos de permiso). Espacio propio, sin tocar los
// diccionarios principales ni los pmn.* (presupuesto de tamaño). Idioma activo → español. `ct` es reactiva (lee el signal `lang`).
import { lang } from '../stores/i18n.js'

export const CC2 = {
  es: {
    'goal.title': 'Meta', 'goal.placeholder': 'Condición de fin, p. ej. «los tests pasan»', 'goal.turns': 'Turnos máx.', 'goal.set': 'Fijar meta',
    'goal.cancel': 'Cancelar meta', 'goal.turn_of': 'turno {n} de {m}', 'goal.tokens': '{n} tokens del evaluador', 'goal.need_cap': 'Indica un tope de turnos.',
    'goal.s_active': 'en curso', 'goal.s_achieved': 'cumplida', 'goal.s_impossible': 'imposible', 'goal.s_exhausted': 'sin completar (tope)',
    'goal.s_stalled': 'detenida sin progreso', 'goal.s_cancelled': 'cancelada',
    'con.s_working': 'trabajando', 'con.s_needs_input': 'necesita respuesta', 'con.s_idle': 'en reposo', 'con.s_completed': 'completado',
    'con.s_failed': 'fallido', 'con.s_stopped': 'detenido', 'con.filter': 'Filtro: s:estado a:aprobación n:nombre o:carpeta', 'con.peek': 'Ver',
    'con.reply': 'Responder', 'con.send': 'Enviar', 'con.dispatch': 'Nueva tarea', 'con.json': 'Copiar JSON', 'con.reply_ph': 'Tu respuesta…',
    'pm.chip': 'Modo de permisos', 'pm.ask': 'Preguntar', 'pm.accept_edits': 'Aceptar ediciones', 'pm.auto': 'Automático', 'pm.plan': 'Plan', 'pm.cycle': 'Mayús+Tab cambia de modo',
    'pm.by_rule': 'permitido por la regla {r}', 'pm.unattended': 'Sin supervisión: lo que pida permiso se deniega',
  },
  en: {
    'goal.title': 'Goal', 'goal.placeholder': 'End condition, e.g. “tests pass”', 'goal.turns': 'Max turns', 'goal.set': 'Set goal',
    'goal.cancel': 'Cancel goal', 'goal.turn_of': 'turn {n} of {m}', 'goal.tokens': '{n} evaluator tokens', 'goal.need_cap': 'Set a turn limit.',
    'goal.s_active': 'active', 'goal.s_achieved': 'achieved', 'goal.s_impossible': 'impossible', 'goal.s_exhausted': 'not completed (limit)',
    'goal.s_stalled': 'stopped, no progress', 'goal.s_cancelled': 'cancelled',
    'con.s_working': 'working', 'con.s_needs_input': 'needs input', 'con.s_idle': 'idle', 'con.s_completed': 'completed',
    'con.s_failed': 'failed', 'con.s_stopped': 'stopped', 'con.filter': 'Filter: s:state a:approval n:name o:folder', 'con.peek': 'Peek',
    'con.reply': 'Reply', 'con.send': 'Send', 'con.dispatch': 'New task', 'con.json': 'Copy JSON', 'con.reply_ph': 'Your reply…',
    'pm.chip': 'Permission mode', 'pm.ask': 'Ask', 'pm.accept_edits': 'Accept edits', 'pm.auto': 'Auto', 'pm.plan': 'Plan', 'pm.cycle': 'Shift+Tab switches mode',
    'pm.by_rule': 'allowed by rule {r}', 'pm.unattended': 'Unattended: anything needing permission is denied',
  },
}

export function ct(key, vars) {
  const l = lang()
  let s = CC2[l]?.[key] ?? CC2.es[key] ?? key
  if (vars) for (const k of Object.keys(vars)) s = s.replace('{' + k + '}', String(vars[k]))
  return s
}
