/** powerSlider.js — cuentas del deslizador de potencia. Puro (node --test). `usable[i]` dice si el nivel i se puede elegir. */

/** Nivel utilizable más cercano a una posición continua; en empate, el de menos potencia. -1 si no hay ninguno. */
export function nearestLevel(position, usable) {
  let best = -1
  usable.forEach((ok, i) => { if (ok && (best < 0 || Math.abs(i - position) < Math.abs(best - position))) best = i })
  return best
}

/** Nivel al que lleva una tecla, saltando los que no están disponibles. null = la tecla no es del deslizador. */
export function stepLevel(key, value, usable) {
  const list = usable.flatMap((ok, i) => ok ? [i] : [])
  const first = list[0] ?? value, last = list.at(-1) ?? value
  if (key === 'Home') return first
  if (key === 'End') return last
  if (['ArrowRight', 'ArrowUp', 'PageUp'].includes(key)) return list.find(i => i > value) ?? value
  if (['ArrowLeft', 'ArrowDown', 'PageDown'].includes(key)) return list.findLast(i => i < value) ?? value
  return null
}

/** Un paso del muelle que lleva `at` hacia `goal` (dt en segundos). Firme: sigue al dedo sin rebote. Suelto: rebasa un poco y se asienta. */
export function spring(at, speed, goal, dt, firm) {
  const [pull, brake] = firm ? [1500, 74] : [250, 23]
  for (let left = Math.min(dt, .05); left > 1e-6; left -= .004) {          // pasos cortos: igual a 60 que a 120 Hz
    const h = Math.min(left, .004)
    speed += ((goal - at) * pull - speed * brake) * h
    at += speed * h
  }
  return Math.abs(goal - at) < .0008 && Math.abs(speed) < .01 ? { at: goal, speed: 0, done: true } : { at, speed, done: false }
}
