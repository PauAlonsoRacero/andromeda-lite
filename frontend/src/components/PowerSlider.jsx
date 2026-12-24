/**
 * PowerSlider.jsx — deslizador de potencia: barra gruesa, un punto gris por nivel y el icono del nivel dentro del tirador.
 * El tirador sigue al puntero y, al soltar, cae con muelle en el nivel disponible más cercano. Barra, tirador e icono salen de la misma
 * posición animada, así que el icono se transmuta a la vez que se arrastra. El `input range` real queda
 * encima, invisible, para el teclado y los lectores de pantalla.
 *
 * props: value (índice), levels [{id,label}], valid(id), hint(id), disabled, label, onHover(índice | -1), onPick(id)
 */
import { createEffect, createSignal, For, onCleanup, untrack } from 'solid-js'
import '../styles/powerSlider.css'
import MorphIcon from './MorphIcon.jsx'
import { still } from '../services/pixelWipe.js'
import { nearestLevel, spring, stepLevel } from '../services/powerSlider.js'

export default function PowerSlider(props) {
  let track
  const last = () => props.levels.length - 1
  const usable = () => props.levels.map(level => props.valid(level.id))
  const [drag, setDrag] = createSignal(null)               // posición continua (0…último) mientras se arrastra
  const [held, setHeld] = createSignal(null)               // nivel recién soltado: se queda ahí mientras se guarda, sin volver atrás
  const value = () => held() ?? props.value
  const at = () => drag() ?? value()
  const shown = () => drag() === null ? value() : nearestLevel(drag(), usable())
  const pick = (level) => {
    setHeld(level); props.onPick(props.levels[level].id)
    if (!props.disabled) setHeld(null)
  }
  createEffect(() => { if (!props.disabled) setHeld(null) })
  const none = () => !usable().some(Boolean)
  const off = () => props.disabled || none()

  // Posición que se ve: persigue a `at()` con un muelle, firme mientras se arrastra y más suelto al caer en un nivel.
  const [seen, setSeen] = createSignal(untrack(at))
  let speed = 0, before = 0, raf = 0
  const tick = (now) => {
    const goal = untrack(at)
    const next = spring(untrack(seen), speed, goal, before ? (now - before) / 1000 : 1 / 60, untrack(drag) !== null)
    before = now; speed = next.speed
    setSeen(Math.max(0, Math.min(last(), next.at)))
    track.style.setProperty('--push', Math.min(1, Math.abs(speed) / 14).toFixed(3))
    raf = next.done ? 0 : requestAnimationFrame(tick)
  }
  createEffect(() => {
    const goal = at()
    if (still()) { cancelAnimationFrame(raf); raf = 0; speed = 0; setSeen(drag() === null ? goal : shown()); return }
    if (!raf && goal !== untrack(seen)) { before = 0; raf = requestAnimationFrame(tick) }
  })
  onCleanup(() => cancelAnimationFrame(raf))

  const where = (e) => {
    const box = track.getBoundingClientRect(), pad = box.height / 2
    return Math.max(0, Math.min(last(), (e.clientX - box.left - pad) / Math.max(1, box.width - pad * 2) * last()))
  }
  const move = (e) => { if (drag() !== null) { setDrag(where(e)); props.onHover?.(shown()) } }
  const end = (choose) => {
    if (drag() === null) return
    const level = shown()
    if (choose && level >= 0) pick(level)
    setDrag(null); props.onHover?.(-1)
  }
  const down = (e) => {
    if (off() || e.button) return
    e.preventDefault()
    track.querySelector('input').focus({ preventScroll: true })
    track.setPointerCapture?.(e.pointerId)
    setDrag(where(e)); props.onHover?.(shown())
  }
  const key = (e) => {
    const next = stepLevel(e.key, props.value, usable())
    if (next === null) return
    e.preventDefault()
    if (!off() && next !== props.value) pick(next)
  }
  onCleanup(() => props.onHover?.(-1))

  return (
    <div class="power-slider" ref={track} classList={{ dragging: drag() !== null, off: none() }} style={{ '--at': last() ? seen() / last() : 0 }}
      onPointerDown={down} onPointerMove={move} onPointerUp={() => end(true)} onPointerCancel={() => end(false)}>
      <div class="ps-fill" />
      <div class="ps-dots" aria-hidden="true">
        <For each={props.levels}>{(level, i) =>
          <i classList={{ on: i() <= shown(), missing: !props.valid(level.id) }} style={{ '--dot': i() / last() }} title={[level.label, props.hint?.(level.id)].filter(Boolean).join(' · ')} />}</For>
      </div>
      <div class="ps-rail" aria-hidden="true"><span class="ps-thumb"><MorphIcon at={seen} levels={props.levels.map(level => level.id)} /></span></div>
      <input type="range" min="0" max={last()} step="1" value={props.value} disabled={none()} aria-label={props.label}
        aria-valuetext={props.levels[props.value]?.label} onKeyDown={key}
        onInput={e => { const n = nearestLevel(Number(e.currentTarget.value), usable()); e.currentTarget.value = props.value; if (!off() && n >= 0 && n !== props.value) pick(n) }} />
    </div>
  )
}
