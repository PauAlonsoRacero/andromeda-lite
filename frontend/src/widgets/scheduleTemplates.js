/** scheduleTemplates.js — Plantillas que solo RELLENAN el formulario de tareas programadas (no crean nada). Nunca piden escritura. */
export const SCHEDULE_TEMPLATES = [
  { id: 'brief',  kind: 'daily',    at: '08:00', days: [0, 1, 2, 3, 4], tools: 'none' },
  { id: 'review', kind: 'weekly',   at: '18:00', days: [4],             tools: 'none' },
  { id: 'watch',  kind: 'interval', every_min: 360,                     tools: 'read' },
]

/** Valores del formulario para una plantilla; `tr` traduce una clave. Devuelve null si no existe. */
export function applyTemplate(id, base, tr) {
  const tpl = SCHEDULE_TEMPLATES.find(x => x.id === id)
  if (!tpl) return null
  const { id: _id, ...vals } = tpl
  return { ...base, ...vals, title: tr(`sch.tpl.${id}.name`), prompt: tr(`sch.tpl.${id}.prompt`), wfrom: '', wto: '' }
}
