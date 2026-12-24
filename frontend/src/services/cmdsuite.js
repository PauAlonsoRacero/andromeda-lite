/**
 * cmdsuite.js — PMN-031: suite de conflictos/ámbitos GENERADA desde el registro de comandos (no escrita a mano: un comando nuevo entra solo).
 * `buildSuite(registry)` enumera casos; `runSuite(registry)` los ejecuta y devuelve resultados. Es lógica pura (se prueba con `node --test`);
 * los atajos reales del SO (IME, AltGr, Cmd+`, VoiceOver) NO se pueden comprobar aquí y van a la campaña nativa (docs/pmn/CAMPANA-nativa.md).
 */
import { validateBinding, reservedReason, formatBinding, bindingId, resolveBinding } from './keymap.js'

const PLATFORMS = ['mac', 'windows', 'linux']

export function buildSuite(registry) {
  const cases = []
  for (const pf of PLATFORMS) cases.push({ kind: 'conflicts', platform: pf, id: `conflicts:${pf}` })
  for (const c of registry.snapshot()) {
    const def = registry.get(c.id)
    if (def.kind === 'approval') cases.push({ kind: 'approval-no-key', id: `approval-no-key:${c.id}`, command: c.id })
    for (const pf of PLATFORMS) for (const b of c.bindings[pf] || []) {
      cases.push({ kind: 'binding-valid', id: `binding-valid:${pf}:${c.id}:${b}`, platform: pf, command: c.id, binding: b, scope: c.scope })
      cases.push({ kind: 'binding-printable', id: `binding-printable:${pf}:${c.id}:${b}`, platform: pf, command: c.id, binding: b })
      if (pf === registry.platform) cases.push({ kind: 'ime-ignored', id: `ime-ignored:${pf}:${c.id}:${b}`, platform: pf, command: c.id, binding: b })   // solo la plataforma en la que corre el registro
    }
  }
  return cases
}

export function runSuite(registry, cases = buildSuite(registry)) {
  return cases.map((c) => {
    let ok = true, why = ''
    if (c.kind === 'conflicts') { const x = registry.conflicts(c.platform); ok = x.length === 0; why = x.map((y) => y.ids.join('/')).join(', ') }
    else if (c.kind === 'approval-no-key') { ok = PLATFORMS.every((pf) => !registry.bindingsFor(c.command, pf).length); why = 'la aprobación de efectos no tiene tecla' }
    else if (c.kind === 'binding-valid') { const v = validateBinding(c.binding, c.platform, c.scope); ok = v.ok && !reservedReason(c.binding, c.platform, c.scope); why = v.reason || reservedReason(c.binding, c.platform, c.scope) || '' }
    else if (c.kind === 'binding-printable') { const s = formatBinding(c.binding, c.platform); ok = !!bindingId(c.binding, c.platform) && !!s; why = s }
    else if (c.kind === 'ime-ignored') {
      // el atajo EXACTO llegado durante una composición IME no debe ejecutar el comando (con un handler enlazado, para que pudiera ejecutarse)
      const r0 = resolveBinding(c.binding, c.platform)
      let ran = false
      const unbind = registry.bindHandlers({ [c.command]: () => { ran = true } })
      const ev = { key: r0?.key || 'x', isComposing: true, keyCode: 229, ctrlKey: !!r0?.ctrl, metaKey: !!r0?.meta, altKey: !!r0?.alt, shiftKey: !!r0?.shift, target: { tagName: 'BODY' }, preventDefault() {}, defaultPrevented: false }
      const r = registry.handleKey(ev, { settingsOpen: true }); unbind(); ok = !ran && (!r || !r.consumed)
    }
    return { ...c, ok, why }
  })
}

/** Resumen en Markdown para docs/CI. */
export function suiteMarkdown(results) {
  const bad = results.filter((r) => !r.ok)
  const by = {}
  for (const r of results) by[r.kind] = (by[r.kind] || 0) + 1
  const L = ['| tipo | casos |', '|---|---|', ...Object.entries(by).map(([k, n]) => `| ${k} | ${n} |`), '', `Total ${results.length} · fallan ${bad.length}`]
  for (const r of bad) L.push(`- FALLA ${r.id}: ${r.why}`)
  return L.join('\n')
}
