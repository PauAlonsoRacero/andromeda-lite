/**
 * poll.js — sondeo periódico que se pausa con la ventana oculta y se reanuda (con una lectura inmediata) al volver a verse.
 * Sin DOM en las pruebas: `doc` y los temporizadores se inyectan. Devuelve `stop()`; úsalo con onCleanup.
 *   const stop = pollWhileVisible(load, 5000)            // llama a load cada 5 s solo si document no está oculto
 *   const stop = pollWhileVisible(load, 5000, { immediate: true })   // además, una vez ahora
 * Si `fn` aún está en curso (promesa pendiente) no se lanza otra: los sondeos no se apilan.
 */
export function pollWhileVisible(fn, ms, { immediate = false, doc = (typeof document !== 'undefined' ? document : null), setI = setInterval, clearI = clearInterval } = {}) {
  let busy = false, stopped = false
  const hidden = () => !!(doc && doc.hidden)
  const run = () => {
    if (stopped || busy || hidden()) return
    let r
    try { r = fn() } catch { return }
    if (r && typeof r.then === 'function') { busy = true; const done = () => { busy = false }; r.then(done, done) }
  }
  const id = setI(run, ms)
  const onVis = () => { if (!hidden()) run() }
  try { doc && doc.addEventListener && doc.addEventListener('visibilitychange', onVis) } catch { /* sin DOM */ }
  if (immediate) run()
  return function stop() {
    stopped = true
    clearI(id)
    try { doc && doc.removeEventListener && doc.removeEventListener('visibilitychange', onVis) } catch { /* sin DOM */ }
  }
}
