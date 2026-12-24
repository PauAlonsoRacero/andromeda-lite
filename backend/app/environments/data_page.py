"""data_page.py — guion de la página interactiva del entorno de datos. Va escrito aquí (y no en un .js) para que viaje dentro del programa empaquetado.

Sin red, sin `innerHTML` y sin manejadores en atributos: los datos entran por JSON y salen por `textContent`."""

SCRIPT = r"""
(() => {
  const D = JSON.parse(document.getElementById('datos').textContent), C = D.colors, NS = 'http://www.w3.org/2000/svg'
  const nf = new Intl.NumberFormat(D.lang, { maximumFractionDigits: 2 }), cf = new Intl.NumberFormat(D.lang, { notation: 'compact', maximumFractionDigits: 1 })
  const el = (n, a, p, t) => { const x = document.createElementNS(NS, n); for (const k in a) x.setAttribute(k, a[k]); if (t != null) x.textContent = t; if (p) p.append(x); return x }
  const color = (i) => C.series[i % C.series.length]
  const ticks = (lo, hi) => {
    const s = (hi - lo || 1) / 4, m = 10 ** Math.floor(Math.log10(s)), p = [1, 2, 2.5, 5, 10].map((k) => k * m).find((k) => k >= s - 1e-12), out = []
    for (let v = Math.floor(lo / p) * p; out.length < 12; v += p) { out.push(+v.toPrecision(12)); if (v >= hi - p * 1e-9) break }
    return out
  }
  document.querySelectorAll('figure[data-chart]').forEach((fig) => {
    const g = D.charts[+fig.dataset.chart], pie = g.kind === 'pie', off = new Set(), W = Math.max(320, Math.min(760, fig.clientWidth || 760)), H = Math.round(Math.min(340, Math.max(230, W * 0.6)))
    const old = fig.querySelector('svg'), tip = document.createElement('div')
    tip.className = 'pista'; tip.hidden = true
    const show = (e, t) => { const b = fig.getBoundingClientRect(); tip.textContent = t; tip.hidden = false; tip.style.left = Math.min(b.width - 60, Math.max(60, e.clientX - b.left)) + 'px'; tip.style.top = Math.max(34, e.clientY - b.top) + 'px' }
    const draw = () => {
      const s = el('svg', { viewBox: `0 0 ${W} ${H}`, role: 'img', 'aria-label': g.series.map((x) => x.name).join(', ') })
      el('rect', { width: W, height: H, fill: C.bg }, s)
      if (pie) {
        const v = g.series[0].values, tot = v.reduce((a, x, i) => a + (off.has(i) ? 0 : x), 0) || 1
        let a = -Math.PI / 2
        v.forEach((x, i) => {
          if (off.has(i)) return
          const b = a + Math.min(0.99999, x / tot) * 2 * Math.PI, r = H * 0.43, q = H * 0.25, big = b - a > Math.PI ? 1 : 0, P = (R, t) => `${W / 2 + R * Math.cos(t)} ${H / 2 + R * Math.sin(t)}`
          const p = el('path', { d: `M${P(r, a)}A${r} ${r} 0 ${big} 1 ${P(r, b)}L${P(q, b)}A${q} ${q} 0 ${big} 0 ${P(q, a)}Z`, fill: color(i), stroke: C.bg, 'stroke-width': 2, 'fill-opacity': i < 6 ? 1 : 0.6 }, s)
          p.addEventListener('pointermove', (e) => show(e, `${g.categories[i]}: ${nf.format(x)} (${nf.format(100 * x / tot)} %)`))
          a = b
        })
        return s
      }
      const on = g.series.map((x, i) => [x, i]).filter(([, i]) => !off.has(i)), all = on.flatMap(([x]) => x.values)
      let lo = Math.min(0, ...all), hi = Math.max(0, ...all)
      const mn = Math.min(...all), mx = Math.max(...all)
      if (g.kind === 'line' && mn > 0 && mn > mx * 0.6) lo = mn - (mx - mn) * 0.3
      const ts = ticks(lo, hi); lo = ts[0]; hi = ts[ts.length - 1]
      const L = 64, T = 14, w = W - L - 12, h = H - T - 40, y = (v) => T + h * (hi - v) / (hi - lo || 1), n = g.categories.length, step = w / n
      ts.forEach((t) => { el('line', { x1: L, x2: L + w, y1: y(t), y2: y(t), stroke: t ? C.grid : C.muted }, s); el('text', { x: L - 8, y: y(t) + 4, 'text-anchor': 'end', 'font-size': 13, fill: C.muted }, s, cf.format(t)) })
      const every = Math.max(1, Math.ceil(Math.max(...g.categories.map((k) => Math.min(18, k.length))) * 7.5 / step))
      g.categories.forEach((k, i) => { if (i % every === 0) el('text', { x: L + (i + 0.5) * step, y: H - 14, 'text-anchor': 'middle', 'font-size': 13, fill: C.muted }, s, k.length > 18 ? k.slice(0, 17) + '…' : k) })
      const bw = Math.min(step * 0.72 / Math.max(1, on.length), 110)
      on.forEach(([x, i], j) => {
        if (g.kind === 'bar') x.values.forEach((v, k) => el('rect', { x: L + (k + 0.5) * step - bw * on.length / 2 + j * bw + 1, y: Math.min(y(v), y(0)), width: Math.max(1, bw - 2), height: Math.abs(y(v) - y(0)), fill: color(i) }, s))
        else {
          el('polyline', { points: x.values.map((v, k) => `${L + (k + 0.5) * step},${y(v)}`).join(' '), fill: 'none', stroke: color(i), 'stroke-width': 3, 'stroke-linejoin': 'round' }, s)
          if (n <= 40) x.values.forEach((v, k) => el('circle', { cx: L + (k + 0.5) * step, cy: y(v), r: 4, fill: color(i), stroke: C.bg, 'stroke-width': 1.5 }, s))
        }
      })
      const guide = el('rect', { y: T, height: h, width: step, fill: C.text, 'fill-opacity': 0.07, visibility: 'hidden' }, s)
      s.addEventListener('pointermove', (e) => {
        const b = s.getBoundingClientRect(), k = Math.floor(((e.clientX - b.left) * W / b.width - L) / step)
        if (k < 0 || k >= n || !on.length) { tip.hidden = true; guide.setAttribute('visibility', 'hidden'); return }
        guide.setAttribute('x', L + k * step); guide.setAttribute('visibility', 'visible')
        show(e, [g.categories[k], ...on.map(([x]) => `${x.name}: ${nf.format(x.values[k])}`)].join('\n'))
      })
      s.addEventListener('pointerleave', () => guide.setAttribute('visibility', 'hidden'))
      return s
    }
    let cur = old
    const paint = () => { const s = draw(); cur.replaceWith(s); cur = s }
    fig.addEventListener('pointerleave', () => { tip.hidden = true })
    paint(); fig.append(tip)
    const names = pie ? g.categories : g.series.map((s) => s.name)
    if (names.length > 1) names.forEach((n, i) => {
      const b = document.createElement('button'), k = document.createElement('i')
      b.type = 'button'; b.className = 'serie'; b.setAttribute('aria-pressed', 'true'); k.style.background = color(i); if (i > 5) k.style.opacity = 0.6
      b.append(k, n)
      b.addEventListener('click', () => {
        if (off.has(i)) off.delete(i); else if (off.size < names.length - 1) off.add(i)
        b.setAttribute('aria-pressed', String(!off.has(i))); paint()
      })
      fig.append(b)
    })
  })
  document.querySelectorAll('.tabla').forEach((box) => {
    const tb = box.querySelector('tbody'), rows = [...tb.rows]
    box.querySelectorAll('th').forEach((th, j) => {
      const b = document.createElement('button'), num = th.classList.contains('n')
      b.type = 'button'; b.textContent = th.textContent; th.replaceChildren(b)
      b.addEventListener('click', () => {
        const up = th.getAttribute('aria-sort') !== 'ascending'
        box.querySelectorAll('th').forEach((x) => x.removeAttribute('aria-sort')); th.setAttribute('aria-sort', up ? 'ascending' : 'descending')
        const key = (r) => (num ? (r.cells[j].dataset.v == null ? null : +r.cells[j].dataset.v) : r.cells[j].textContent)
        rows.sort((a, c) => { const x = key(a), y = key(c); if (x == null || y == null) return (x == null) - (y == null); return (num ? x - y : x.localeCompare(y, D.lang, { numeric: true })) * (up ? 1 : -1) })
        tb.append(...rows)
      })
    })
    if (rows.length > 8) {
      const q = document.createElement('input'), plain = (s) => s.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase()
      q.type = 'search'; q.placeholder = D.search; q.setAttribute('aria-label', D.search)
      q.addEventListener('input', () => rows.forEach((r) => { r.hidden = !plain(r.textContent).includes(plain(q.value)) }))
      box.before(q)
    }
  })
})()
"""
