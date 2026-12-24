/**
 * iconMorph.js — transmutación entre los iconos de potencia. `position` es continua: 0 = primer icono, 1.5 = a medio camino entre el
 * segundo y el tercero. Cada trazo se muestrea en puntos; los del origen viajan a los del destino mientras el trazo gira sobre sí mismo y cambia de
 * tamaño, y los trazos se dividen o se funden según PAIRS. Solo `sample` toca el DOM; el resto es puro (node --test).
 */
const POINTS = 65                       // el último repite el primero en los trazos cerrados; 64 tramos caen justo en las 8 puntas de la estrella
const TWIST = 90                        // grados que gira cada trazo entre un icono y el siguiente (la estrella tiene esa simetría)
const SWIRL = 38                        // y lo que se arremolina el conjunto a medio camino

// [trazo de origen, trazo de destino] entre iconos consecutivos, en el orden de ICON_STROKES (OrbitIcon.jsx).
export const PAIRS = [
  [[0, 0], [1, 1], [2, 2]],                                            // luna → planeta: el brillo se abre en el anillo
  [[0, 0], [1, 1], [2, 2]],                                            // planeta → estrella: el anillo se recoge en el destello
  [[0, 0], [0, 1], [0, 2], [1, 3], [2, 4], [1, 5], [2, 6]],            // estrella → galaxia: se parte en núcleo y dos brazos
]

export function sample(d, n = POINTS) {
  const path = document.createElementNS('http://www.w3.org/2000/svg', 'path')
  path.setAttribute('d', d)
  const total = path.getTotalLength()
  return Array.from({ length: n }, (_, i) => { const p = path.getPointAtLength(total * i / (n - 1)); return [p.x, p.y] })
}

const far = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1])
const closed = (line) => far(line[0], line.at(-1)) < .05
const spin = ([x, y], degrees, size = 1) => {
  const a = degrees * Math.PI / 180, c = Math.cos(a) * size, s = Math.sin(a) * size
  return [x * c - y * s, x * s + y * c]
}
const mean = (line) => line.reduce((m, p) => [m[0] + p[0] / line.length, m[1] + p[1] / line.length], [0, 0])
const radius = (shape) => Math.sqrt(shape.reduce((sum, [x, y]) => sum + x * x + y * y, 0) / shape.length) || 1e-6
/** Trazo → centro, radio y forma centrada de radio 1. */
const split = (line) => {
  const at = mean(line), moved = line.map(([x, y]) => [x - at[0], y - at[1]]), size = radius(moved)
  return { at, size, shape: moved.map(([x, y]) => [x / size, y / size]) }
}

/** Reordena `b` (sentido y, si es cerrado, punto de partida) para que cada punto de `a` recorra lo menos posible. */
export function align(a, b) {
  const ring = closed(b), loop = ring ? b.slice(0, -1) : b
  let best = b, least = Infinity
  for (const line of [loop, loop.toReversed()]) {
    for (let shift = 0; shift < (ring ? loop.length : 1); shift++) {
      const next = ring ? [...line.slice(shift), ...line.slice(0, shift), line[shift]] : line
      let cost = 0
      for (let i = 0; i < a.length && cost < least; i++) cost += far(a[i], next[i]) ** 2
      if (cost < least) { least = cost; best = next }
    }
  }
  return best
}

/** icons: por icono, sus trazos ya muestreados → por transición, parejas de trazos con sus puntos emparejados. */
export function prepare(icons, pairs = PAIRS) {
  return pairs.map((list, i) => list.map(([from, to]) => {
    const a = split(icons[i][from]), b = split(icons[i + 1][to])
    b.shape = b.shape.map(p => spin(p, -TWIST))                            // se emparejan ya contando el giro: si no, se cruzarían por el centro
    if (closed(a.shape) && !closed(b.shape)) a.shape = align(b.shape, a.shape)
    else b.shape = align(a.shape, b.shape)
    return [a, b]
  }))
}

/** Avance del cambio: quieto cerca de cada nivel, rápido en medio. */
export const ease = (f) => { const x = Math.max(0, Math.min(1, (f - .06) / .88)); return x * x * x * (x * (x * 6 - 15) + 10) }

/** Cuánto está transmutando (0 en un nivel, 1 a medio camino). */
export const energy = (position) => Math.sin(Math.PI * ease(position - Math.floor(position)))

/** → el atributo `d` en esa posición; null si está quieto en un nivel (se dibuja el icono original). */
export function morph(steps, position) {
  const step = Math.min(steps.length - 1, Math.max(0, Math.floor(position)))
  const f = ease(Math.max(0, Math.min(1, position - step)))
  if (f < .001 || f > .999) return null
  const mix = (x, y) => x + (y - x) * f, swirl = SWIRL * Math.sin(Math.PI * f)
  return steps[step].map(([a, b]) => {
    const shape = a.shape.map((p, i) => [mix(p[0], b.shape[i][0]), mix(p[1], b.shape[i][1])])
    const size = mix(a.size, b.size) / Math.max(.45, radius(shape))        // el radio cambia de forma continua: el trazo nunca se hunde
    const [cx, cy] = spin([mix(a.at[0], b.at[0]) - 12, mix(a.at[1], b.at[1]) - 12], swirl)
    return shape.map((p, i) => {
      const [x, y] = spin(p, TWIST * f, size)
      return (i ? 'L' : 'M') + (12 + cx + x).toFixed(2) + ' ' + (12 + cy + y).toFixed(2)
    }).join('')
  }).join('')
}

/** Polvo que sale del icono al transmutar: [x, y, radio, opacidad] por mota. */
export function dust(position, n = 9) {
  const f = position - Math.floor(position), e = energy(position)
  return Array.from({ length: n }, (_, i) => {
    const phase = i * 2.39996 + f * (3.2 + i % 3), r = 5 + e * (4.5 + (i * 7 % 5))
    return [12 + Math.cos(phase) * r, 12 + Math.sin(phase) * r, .28 + .34 * ((i * 5 % 4) / 3), e * (.45 + .55 * ((i * 3 % 4) / 3))]
  })
}
