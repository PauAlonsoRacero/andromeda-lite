import { createEffect } from 'solid-js'
import { typesetMath } from '../services/math.js'

/** Bloque de Markdown ya saneado + fórmulas bajo demanda (KaTeX solo se carga si hay alguna). */
export default function MdHtml(props) {
  let el
  createEffect(() => {
    const h = props.html
    if (!el) return
    el.innerHTML = h
    typesetMath(el)
  })
  return <div ref={el} class={props.class || 'md-content'} onClick={props.onClick} />
}
