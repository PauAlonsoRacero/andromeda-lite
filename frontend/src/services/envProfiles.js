/**
 * envProfiles.js — Lógica pura de los perfiles de entorno de Code (formulario ↔ API y textos de error). Probada con node --test.
 */
export const NAME_RE = /^[a-z0-9][a-z0-9_-]{0,39}$/

/** Perfil de la API → formulario editable (variables y guion como texto, una línea cada uno). */
export function profileForm(p) {
  if (!p) return { name: '', runtime: 'local', network: 'inherit', vars: '', setup: '', isNew: true }
  return { name: p.name, runtime: p.runtime || 'local', network: p.network || 'inherit',
           vars: Object.entries(p.vars || {}).map(([k, v]) => `${k}=${v}`).join('\n'), setup: (p.setup || []).join('\n'), isNew: false }
}

/** Formulario → cuerpo del PUT (el servidor valida y rechaza secretos; aquí solo se da forma). */
export const profileBody = (f) => ({ runtime: f.runtime, network: f.network, vars: String(f.vars || ''), setup: String(f.setup || '') })

/** Mensaje de error traducido; si el servidor dice qué variable falló, se añade. */
export function envpErr(body, t) {
  const key = body && typeof body.error_key === 'string' && body.error_key.startsWith('envp.e_') ? body.error_key : 'envp.e_generic'
  const txt = t(key)
  return body?.detail ? `${txt} (${body.detail})` : txt
}

/** Opciones del trabajo del agente: el perfil elegido para la sesión (o nada: el servidor usa el predeterminado). */
export const envProfileOption = (cfg) => (cfg && typeof cfg.envProfile === 'string' && NAME_RE.test(cfg.envProfile) ? { env_profile: cfg.envProfile } : {})
