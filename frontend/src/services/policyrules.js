/** policyrules.js — NEW-42/NEW-43: lógica pura de la tarjeta de compromiso y del editor de reglas en lenguaje llano.
 * Nada aquí decide permisos: lo hace el motor determinista del servidor. Esto solo prepara lo que se MUESTRA y lo que se envía. */
export const COMMIT_KINDS = ['send', 'publish', 'pay', 'book', 'quote']

/** Importe tal cual lo verá quien aprueba: número y moneda, o el texto original marcado como ilegible. */
export function fmtAmount(c) {
  if (!c) return ''
  if (c.amount !== null && c.amount !== undefined) return `${c.amount}${c.currency ? ' ' + c.currency : ''}`
  return c.amount_raw ? `${c.amount_raw} (?)` : ''
}

/** Filas de un compromiso: clase, destinatarios, importe, asunto y texto EXACTO (sin recortar). `tv` = el valor es una clave i18n. */
export function commitRows(c) {
  if (!c) return []
  const rows = [{ id: 'c:kind', label: 'commit.kind', value: 'commit.kind_' + (COMMIT_KINDS.includes(c.kind) ? c.kind : 'send'), tv: true }]
  const rec = Array.isArray(c.recipients) ? c.recipients : []
  rows.push(rec.length ? { id: 'c:recipients', label: 'commit.recipients', value: rec.join('\n') }
    : { id: 'c:recipients', label: 'commit.recipients', value: 'commit.no_recipients', tv: true, warn: true })
  const amt = fmtAmount(c)
  if (amt) rows.push({ id: 'c:amount', label: 'commit.amount', value: amt, warn: c.amount === null || c.amount === undefined })
  if (c.subject) rows.push({ id: 'c:subject', label: 'commit.subject', value: c.subject })
  rows.push({ id: 'c:text', label: 'commit.text', value: c.text || '' })
  return rows
}

/** ¿Se puede activar la traducción mostrada? Solo si se entendió y no choca con nada. */
export const canActivate = (compiled) => !!compiled && compiled.ok === true && !!compiled.fingerprint && !(compiled.conflicts || []).length

/** Cuerpo de POST /api/rules: el texto y la huella de la traducción que la persona VIO (si cambia, el servidor lo rechaza). */
export const activateBody = (compiled) => ({ text: compiled.text, fingerprint: compiled.fingerprint })

const lista = (s) => String(s || '').split(/[,;\n]/).map((x) => x.trim()).filter(Boolean)

/** Cuerpo de POST /api/commitments/templates desde el formulario. Importe vacío = sin máximo (el servidor lo exige en pago/presupuesto/reserva). */
export function templateBody(f) {
  const max = String(f.max_amount ?? '').trim().replace(',', '.')
  return {
    name: String(f.name || '').trim(),
    kind: f.kind,
    tools: lista(f.tools),
    allowed_recipients: lista(f.recipients).map((x) => x.toLowerCase()),
    max_amount: max === '' ? null : Number(max),
    currency: String(f.currency || '').trim().toUpperCase(),
  }
}

/** Fallo del formulario antes de enviar (el servidor vuelve a validar). Devuelve una clave i18n o ''. */
export function templateProblem(b) {
  if (!COMMIT_KINDS.includes(b.kind)) return 'commit.err_recipients'
  if (!b.allowed_recipients.length || b.allowed_recipients.some((r) => r === '*' || r === '@')) return 'commit.err_recipients'
  if (b.max_amount !== null && !(Number.isFinite(b.max_amount) && b.max_amount >= 0)) return 'commit.err_amount'
  if (['pay', 'quote', 'book'].includes(b.kind) && b.max_amount === null) return 'commit.err_amount'
  return ''
}
