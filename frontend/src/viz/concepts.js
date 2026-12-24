/**
 * concepts.js — ConceptLab: 20 conceptos ya dibujados. El modelo solo escribe {"concept":"fourier","params":{"n":5}} (unos 20 tokens)
 * y la escena sale de aquí, con sus controles. Son datos en el mismo formato que `motion.js`; no hay código por concepto.
 * Los textos llevan clave de traducción (`c.*` en i18n/viz) y se resuelven al montar.
 */
const P = (id, min, max, value, step, unit) => ({ id, label: `c.p.${id}`, min, max, value, step, ...(unit ? { unit } : {}) })
const curve = (y, o = {}) => ({ type: 'curve', y: '=' + y, ...o })
const dot = (x, y, o = {}) => ({ type: 'circle', x, y, r: 5, ...o })
const line = (x1, y1, x2, y2, o = {}) => ({ type: 'line', x1, y1, x2, y2, ...o })
const read = (value, text, o = {}) => ({ type: 'text', x: '=0', y: '=0', color: -1, value: '=' + value, text, ...o })
const at = (x, y) => ({ x, y })

// Anomalía excéntrica: tres vueltas de E = M + e·sen(E), de sobra para excentricidades de hasta 0,7 en pantalla.
const E = ['sin(M)', 'sin(M+ex*#)', 'sin(M+ex*#)'].reduce((a, b) => b.replace('#', a)).replace(/^/, 'M+ex*').replaceAll('M', '(2*pi*t/8)')

const S = {
  // ── matemáticas ──
  sine: { duration: 6, loop: true, axes: { x: [0, 10], y: [-3, 3], xLabel: 'x', yLabel: 'y' }, params: [P('A', 0.2, 2.5, 1.5, 0.1), P('f', 0.1, 1, 0.3, 0.05, 'Hz'), P('fase', 0, 6.28, 0, 0.01, 'rad')],
    nodes: [curve('A*sin(2*pi*f*(x-t)+fase)'), dot(5, '=A*sin(2*pi*f*(5-t)+fase)', { color: 2 }), line(0, '=A', 10, '=A', { color: -1, dash: true, width: 1 })] },
  fourier: { duration: 6, loop: true, axes: { x: [0, 6.283], y: [-1.6, 1.6], xLabel: 'x' }, params: [P('n', 1, 9, 3, 1)],
    nodes: [curve('sin(x-t)>=0?1:-1', { color: -1, width: 1, dash: true }),
      curve(`4/pi*(${[1, 3, 5, 7, 9, 11, 13, 15, 17].map((k, j) => `(n>${j})*sin(${k}*(x-t))/${k}`).join('+')})`)] },
  derivative: { duration: 8, axes: { x: [-3, 3], y: [-4, 6], xLabel: 'x', yLabel: 'f(x)' }, params: [P('a', 0.2, 1.5, 0.6, 0.1)],
    nodes: [curve('a*x^2-1'), curve('2*a*(-2.5+t*5/8)*(x-(-2.5+t*5/8))+a*(-2.5+t*5/8)^2-1', { color: 2, width: 1.5 }), dot('=-2.5+t*5/8', '=a*(-2.5+t*5/8)^2-1', { color: 2 }),
      read('2*a*(-2.5+t*5/8)', "f'(x) =", at(-2.8, 5.3))] },
  integral: { duration: 6, axes: { x: [0, 4], y: [0, 5], xLabel: 'x', yLabel: 'f(x)' }, params: [P('n', 2, 60, 8, 1)],
    nodes: [{ type: 'rect', x: '=4*i/n', y: 0, w: '=4/n*0.96', h: '=0.25*(4*(i+0.5)/n)^2+0.5', repeat: 60, show: '=i<n*min(1,t/4)', opacity: 0.45 }, curve('0.25*x^2+0.5', { color: 2 }),
      read('4*(0.25*16/3*(1-1/(4*n^2))+0.5)', 'Σ ≈', at(0.2, 4.6)), read('4*(0.25*16/3+0.5)', '∫ =', at(0.2, 4.1))] },
  normal: { duration: 5, axes: { x: [-6, 6], y: [0, 1], xLabel: 'x' }, params: [P('mu', -3, 3, 0, 0.1), P('sigma', 0.4, 2.5, 1, 0.1)],
    nodes: [{ type: 'line', x1: '=mu-1.96*sigma+3.92*sigma*i/160', y1: 0, x2: '=mu-1.96*sigma+3.92*sigma*i/160', y2: '=exp(-(1.96*(i/80-1))^2/2)/(sigma*2.5066)', repeat: 160, show: '=i/160<t/3', opacity: 0.3, width: 3 },
      curve('exp(-((x-mu)/sigma)^2/2)/(sigma*2.5066)'), { type: 'text', x: -5.7, y: 0.92, text: 'μ ± 1.96 σ = 95 %', color: -1 }] },
  montecarlo: { duration: 10, axes: { x: [0, 1.78], y: [0, 1] }, params: [P('seed', 1, 50, 7, 1)],
    nodes: [curve('sqrt(1-x^2)', { from: 0, to: 1, color: 2 }), dot('=noise(i,seed)', '=noise(i+500,seed)', { r: 2, repeat: 400, show: '=(i<t*40)*(noise(i,seed)^2+noise(i+500,seed)^2<=1)' }),
      dot('=noise(i,seed)', '=noise(i+500,seed)', { r: 2, color: 3, repeat: 400, show: '=(i<t*40)*(noise(i,seed)^2+noise(i+500,seed)^2>1)' }), read('min(400,ceil(t*40))', 'n =', { ...at(1.1, 0.9), digits: 0 })] },
  // ── física ──
  projectile: { duration: 5, axes: { x: [0, 60], y: [0, 32], xLabel: 'm', yLabel: 'm' }, params: [P('v', 8, 24, 20, 0.5, 'm/s'), P('ang', 10, 80, 45, 1, '°')],
    nodes: [curve('x*tan(ang*pi/180)-9.81*x^2/(2*(v*cos(ang*pi/180))^2)', { dash: true, width: 1, from: 0, to: '=v^2*sin(2*ang*pi/180)/9.81' }),
      dot('=v*cos(ang*pi/180)*min(t,2*v*sin(ang*pi/180)/9.81)', '=max(0,v*sin(ang*pi/180)*min(t,2*v*sin(ang*pi/180)/9.81)-4.905*min(t,2*v*sin(ang*pi/180)/9.81)^2)', { r: 7, color: 2 }), read('v^2*sin(2*ang*pi/180)/9.81', 'm:', at(1, 30))] },
  pendulum: { duration: 10, loop: true, axes: { x: [-3.2, 3.2], y: [-3.4, 0.4] }, params: [P('L', 0.5, 3, 2, 0.1, 'm'), P('ang', 5, 40, 25, 1, '°')],
    nodes: [line(0, 0, '=L*sin(ang*pi/180*cos(sqrt(9.81/L)*t))', '=-L*cos(ang*pi/180*cos(sqrt(9.81/L)*t))'), dot('=L*sin(ang*pi/180*cos(sqrt(9.81/L)*t))', '=-L*cos(ang*pi/180*cos(sqrt(9.81/L)*t))', { r: 11, color: 2 }), read('2*pi*sqrt(L/9.81)', 'T (s) =', at(-3, 0.1))] },
  interference: { duration: 6, loop: true, axes: { x: [0, 10], y: [-4, 4], xLabel: 'x' }, params: [P('f1', 0.2, 1, 0.5, 0.05), P('f2', 0.2, 1, 0.6, 0.05)],
    nodes: [curve('sin(2*pi*f1*(x-t))', { color: 1, width: 1 }), curve('sin(2*pi*f2*(x-t))', { color: 3, width: 1 }), curve('sin(2*pi*f1*(x-t))+sin(2*pi*f2*(x-t))', { width: 3 })] },
  orbit: { duration: 8, loop: true, params: [P('ex', 0, 0.7, 0.4, 0.05)],
    nodes: [dot('=50+24*cos(2*pi*i/120)', '=28+24*sqrt(1-ex^2)*sin(2*pi*i/120)', { r: 0.3, repeat: 120, color: -1 }), dot('=50+24*ex', 28, { r: 3, color: 2 }),
      dot(`=50+24*cos(${E})`, `=28+24*sqrt(1-ex^2)*sin(${E})`, { r: 1.6 })] },
  // ── algoritmos y sistemas ──
  binary_search: { duration: 6, axes: { x: [0, 64], y: [0, 6] }, params: [P('obj', 0, 63, 41, 1)],
    nodes: [...[0, 1, 2, 3, 4, 5].map(k => ({ type: 'rect', x: `=floor(obj/${64 >> k})*${64 >> k}`, y: 5.1 - k, w: 64 >> k, h: 0.7, show: `=t>=${k}*0.9`, opacity: 0.25 + k * 0.12 })), line('=obj+0.5', 0, '=obj+0.5', 6, { color: 2 }), read('min(6,floor(t/0.9)+1)', 'log₂ 64 = 6 ·', { ...at(1, 0.15), digits: 0 })] },
  complexity: { duration: 6, axes: { x: [1, 40], y: [0, 400], xLabel: 'n' }, params: [P('n', 2, 40, 20, 1)],
    nodes: [curve('x', { color: 1 }), curve('x*ln(x)/ln(2)', { color: 0 }), curve('x^2', { color: 3 }), line('=n', 0, '=n', 400, { color: -1, dash: true, width: 1 }), read('n', 'O(n) =', { ...at(2, 370), color: 1 }), read('n*ln(n)/ln(2)', 'O(n log n) =', { ...at(2, 335), color: 0 }), read('n^2', 'O(n²) =', { ...at(2, 300), color: 3 })] },
  queue: { duration: 5, axes: { x: [0, 1], y: [0, 20], xLabel: 'ρ', yLabel: 'L' }, params: [P('lam', 1, 9.5, 7, 0.1, '/s'), P('mu', 10, 20, 10, 0.5, '/s')],
    nodes: [curve('x/(1-x)', { from: 0, to: 0.952 }), dot('=lam/mu*min(1,t/2)', '=lam/mu*min(1,t/2)/(1-lam/mu*min(1,t/2))', { color: 2, r: 6 }), read('lam/(mu-lam)', 'L =', at(0.05, 18.5)), read('1000/(mu-lam)', 'W (ms) =', at(0.05, 16.8))] },
  // ── datos y aprendizaje automático ──
  gradient_descent: { duration: 8, axes: { x: [-4, 4], y: [0, 9], xLabel: 'w', yLabel: 'L(w)' }, params: [P('lr', 0.02, 2.1, 0.15, 0.01), P('w0', -3.5, 3.5, -3.2, 0.1)],
    nodes: [curve('0.5*x^2+0.3'), dot('=w0*(1-lr)^i', '=0.5*(w0*(1-lr)^i)^2+0.3', { repeat: 17, show: '=i<=t*2', r: 4, color: 2, opacity: '=i>=floor(t*2)?1:0.35' }), read('w0*(1-lr)^floor(t*2)', 'w =', { ...at(-0.9, 8.3), digits: 3 })] },
  softmax: { duration: 4, axes: { x: [0, 5], y: [0, 1], yLabel: 'p' }, params: [P('T', 0.1, 3, 1, 0.05)],
    nodes: [{ type: 'rect', x: '=i+0.15', y: 0, w: 0.7, h: '=min(1,t)*exp(-i*0.8/T)/(1+exp(-0.8/T)+exp(-1.6/T)+exp(-2.4/T)+exp(-3.2/T))', repeat: 5 }, read('exp(-i*0.8/T)/(1+exp(-0.8/T)+exp(-1.6/T)+exp(-2.4/T)+exp(-3.2/T))', '', { x: '=i+0.5', y: '=0.03+exp(-i*0.8/T)/(1+exp(-0.8/T)+exp(-1.6/T)+exp(-2.4/T)+exp(-3.2/T))*0.93', repeat: 5, align: 'center' })] },
  sigmoid: { duration: 6, axes: { x: [-8, 8], y: [0, 1], xLabel: 'x', yLabel: 'p' }, params: [P('w', -3, 3, 1, 0.1), P('b', -5, 5, 0, 0.1)],
    nodes: [curve('1/(1+exp(-(w*x+b)))'), line(-8, 0.5, 8, 0.5, { color: -1, dash: true, width: 1 }), dot('=-7+t*14/6', '=1/(1+exp(-(w*(-7+t*14/6)+b)))', { color: 2 }), read('1/(1+exp(-(w*(-7+t*14/6)+b)))', 'p =', at(-7.6, 0.93))] },
  regression: { duration: 6, axes: { x: [0, 10], y: [0, 10], xLabel: 'x', yLabel: 'y' }, params: [P('m', -1, 2, 0.3, 0.05), P('b', -2, 8, 4, 0.1), P('ruido', 0, 3, 1.5, 0.1)],
    nodes: [dot('=0.4+i*0.48', '=0.7*(0.4+i*0.48)+1.5+ruido*(noise(i,3)-0.5)', { repeat: 20, r: 4 }), line('=0.4+i*0.48', '=0.7*(0.4+i*0.48)+1.5+ruido*(noise(i,3)-0.5)', '=0.4+i*0.48', '=m*(0.4+i*0.48)+b', { repeat: 20, color: 3, width: 1, show: '=i<t*4' }), curve('m*x+b', { color: 2 })] },
  bayes: { duration: 5, axes: { x: [0, 1], y: [0, 1], xLabel: 'P(H)', yLabel: 'P(H|+)' }, params: [P('prev', 0.001, 0.5, 0.02, 0.001), P('sens', 0.5, 1, 0.95, 0.01), P('esp', 0.5, 0.999, 0.95, 0.001)],
    nodes: [curve('sens*x/(sens*x+(1-esp)*(1-x))'), line('=prev', 0, '=prev', '=sens*prev/(sens*prev+(1-esp)*(1-prev))*min(1,t)', { color: 2, dash: true }), dot('=prev', '=sens*prev/(sens*prev+(1-esp)*(1-prev))*min(1,t)', { color: 2, r: 6 }), read('100*sens*prev/(sens*prev+(1-esp)*(1-prev))', 'P(H|+) % =', { ...at(0.55, 0.08), digits: 1 })] },
  compound: { duration: 6, axes: { x: [0, 30], y: [0, 10], xLabel: 'c.years', yLabel: '×' }, params: [P('r', 0, 8, 5, 0.1, '%')],
    nodes: [curve('1+r/100*x', { color: -1, dash: true, width: 1 }), curve('(1+r/100)^x', { from: 0, to: '=0.01+t*5' }), dot('=t*5', '=(1+r/100)^(t*5)', { color: 2 }), read('(1+r/100)^(t*5)', '×', at(1, 9.2))] },
}

// Ordenación por burbuja: los intercambios se calculan una vez aquí y quedan como fórmulas de posición.
S.sorting = (() => {
  const a = [7, 3, 9, 1, 6, 2, 8, 4], pasos = [a.slice()]
  for (let i = 0; i < a.length; i++) for (let j = 0; j + 1 < a.length - i; j++) if (a[j] > a[j + 1]) { [a[j], a[j + 1]] = [a[j + 1], a[j]]; pasos.push(a.slice()) }
  const seg = 0.4, xs = (v) => pasos.map(p => p.indexOf(v))
  // Posición de cada barra: suma de los saltos ya hechos (±1), suavizados. Cada fórmula lleva como mucho 7 saltos.
  const pos = (v) => { const x = xs(v); return x[0] + x.slice(1).map((q, k) => (q === x[k] ? '' : `${q > x[k] ? '+' : '-'}clamp(t/${seg}-${k},0,1)`)).join('') }
  return { duration: +(pasos.length * seg + 0.6).toFixed(1), axes: { x: [0, 8], y: [0, 10] }, params: [], nodes: pasos[0].map(v => ({ type: 'rect', x: `=${pos(v)}+0.1`, y: 0, w: 0.8, h: v, color: v % 6 })) }
})()

export const CONCEPTS = Object.fromEntries(Object.entries(S).map(([id, s]) => [id, { ...s, title: `c.${id}` }]))
