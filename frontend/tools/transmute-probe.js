/* transmute-probe.js — ¿se mezcla de verdad el cambio de tema/apariencia, o salta? (solo lectura)
   Pégalo en la consola del Inspector web, ejecuta  probeTransmute()  y, DENTRO de los 6 s siguientes, cambia el tema (claro/oscuro, tema de color o acento).
   Muestrea cada 40 ms el color calculado de varios puntos de la interfaz y cuenta cuántos valores INTERMEDIOS distintos ve (≥ 5 = se mezcla; 0-1 = salta). */
async function probeTransmute(ms = 6000, cada = 40) {
  const pick = (sel) => document.querySelector(sel)
  const puntos = {
    'var --bg-0': () => getComputedStyle(document.body).getPropertyValue('--bg-0').trim(),
    'var --text-1': () => getComputedStyle(document.body).getPropertyValue('--text-1').trim(),
    'var --orb-1': () => getComputedStyle(document.body).getPropertyValue('--orb-1').trim(),
    'var --accent': () => getComputedStyle(document.body).getPropertyValue('--accent').trim(),
    'fondo del cuerpo': () => getComputedStyle(document.body).backgroundColor,
    'barra lateral': () => { const e = pick('.sidebar, .sidebar-anim, aside'); return e ? getComputedStyle(e).backgroundColor : '' },
    'tarjeta/cristal': () => { const e = pick('.card, .liquid-glass, .glass'); return e ? getComputedStyle(e).backgroundColor : '' },
    'botón estándar': () => { const e = pick('.btn:not(.btn-primary)'); return e ? getComputedStyle(e).backgroundColor + ' / ' + getComputedStyle(e).color : '' },
    'botón principal': () => { const e = pick('.btn-primary'); return e ? getComputedStyle(e).backgroundColor : '' },
    'texto de mensaje': () => { const e = pick('.msg-content, .md-content, p'); return e ? getComputedStyle(e).color : '' },
    'campo de texto': () => { const e = pick('textarea, input[type="text"]'); return e ? getComputedStyle(e).backgroundColor : '' },
  }
  const vistos = Object.fromEntries(Object.keys(puntos).map(k => [k, []]))
  const marcas = []
  const t0 = performance.now()
  const clase = () => document.documentElement.className + ' | ' + document.body.className
  let c0 = clase()
  await new Promise((res) => {
    const id = setInterval(() => {
      for (const [k, f] of Object.entries(puntos)) { let v = ''; try { v = f() } catch { /* sin elemento */ } const a = vistos[k]; if (a[a.length - 1] !== v) a.push(v) }
      if (clase() !== c0) { c0 = clase(); marcas.push(Math.round(performance.now() - t0) + ' ms: ' + c0) }
      if (performance.now() - t0 > ms) { clearInterval(id); res() }
    }, cada)
  })
  const tabla = Object.entries(vistos).map(([k, a]) => ({ punto: k, valores_distintos: a.length, intermedios: Math.max(0, a.length - 2), veredicto: a.length <= 1 ? '(sin cambio / no existe)' : a.length === 2 ? 'SALTA' : 'se mezcla' }))
  console.table(tabla); console.log('Cambios de clase:', marcas)
  return tabla
}
if (typeof module !== 'undefined') module.exports = { probeTransmute }
