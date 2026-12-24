/**
 * LivePreview.jsx — lo que se va terminando mientras se crea: cada diapositiva, apartado o tabla aparece en cuanto está lista, encima del
 * lienzo. Es solo una vista: hasta que no pasa la revisión no se guarda nada, y al cancelar desaparece.
 */
import { createEffect, For, Show, Switch, Match } from 'solid-js'
import { blocksToHtml } from '../docs/docmodel.js'
import { sanitizeEditorHtml } from '../../services/markdown.js'
import { ta } from './art2Text.js'

/** El dibujo va como imagen: aunque trajera algo activo, dentro de <img> no se ejecuta. */
const svgSrc = (svg) => `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`

function Page(p) {
  let el
  createEffect(() => { if (el) el.innerHTML = sanitizeEditorHtml(blocksToHtml(p.part.blocks || [])) })
  return <section class="lp-sec"><h2 classList={{ 'lp-title': p.part.n === 0 }}>{p.part.title}</h2><div ref={el} class="doc-page" /></section>
}

export default function LivePreview(p) {
  let box
  const parts = () => p.run.parts
  const pending = () => Math.max(0, p.run.total - parts().length)
  createEffect(() => { if (parts().length && p.type !== 'slides') requestAnimationFrame(() => box?.scrollTo?.({ top: box.scrollHeight, behavior: 'smooth' })) })
  return (
    <div ref={box} class="lp" data-type={p.type} data-testid="live-preview" aria-label={ta('gen.live')} role="region">
      <Switch>
        <Match when={p.type === 'slides'}>
          <ol class="lp-deck">
            <For each={parts()}>{(s) => <li><Show when={s.svg} fallback={<span class="lp-card">{s.title}</span>}><img src={svgSrc(s.svg)} alt={`${s.n}. ${s.title}`} /></Show></li>}</For>
            <For each={Array.from({ length: pending() })}>{() => <li class="wait" aria-hidden="true"><span class="lp-card" /></li>}</For>
          </ol>
        </Match>
        <Match when={p.type === 'docs'}><div class="lp-doc"><For each={parts()}>{(s) => <Page part={s} />}</For></div></Match>
        <Match when={p.type === 'sheet'}>
          <For each={parts()}>{(s) => (
            <figure class="lp-tab"><figcaption>{s.title}</figcaption>
              <table><thead><tr><For each={s.header}>{(h) => <th scope="col">{h}</th>}</For></tr></thead>
                <tbody><For each={s.rows}>{(r) => <tr><For each={r}>{(v) => <td classList={{ n: typeof v === 'number' }}>{typeof v === 'number' ? v.toLocaleString() : v}</td>}</For></tr>}</For></tbody></table>
            </figure>)}</For>
        </Match>
      </Switch>
    </div>
  )
}
