/**
 * InfoButton.jsx — Botón (i) con explicación contextual.
 *
 * Popover anclado al botón, no un modal centrado: la explicación aparece junto
 * a lo que explica, así no se pierde la referencia visual de qué se describe.
 * Se posiciona solo para no salirse de la pantalla y se cierra con clic fuera,
 * Escape o el botón.
 */
import { createEffect, createSignal, createUniqueId, For, Show, onCleanup } from 'solid-js'
import { t } from '../stores/i18n.js'
import { attachPanel } from '../services/panel16.js'

export default function InfoButton(props) {
  const [open, setOpen] = createSignal(false)
  const titleId = createUniqueId()
  let btnRef, panel
  function toggle(e) {
    e.stopPropagation()
    setOpen(v => !v)
  }
  function close() {
    setOpen(false)
    btnRef.focus({preventScroll:true})
  }
  createEffect(() => {
    if (open()) onCleanup(attachPanel(btnRef,panel,()=>setOpen(false),{placement:'bottom'}))
  })

  return (
    <>
      <button
        type="button" ref={btnRef} aria-haspopup="dialog"
        onClick={toggle}
        title={props.label || t('info.how_it_works')}
        aria-label={props.label || t("info.how_it_works")}
        aria-expanded={open()}
        class="info-dot"
        style={`background:${open() ? 'var(--glass-bright)' : 'transparent'};color:${open() ? 'var(--text-1)' : 'var(--text-3)'};border-color:${open() ? 'var(--text-3)' : 'var(--glass-border)'}`}
      >i</button>

      <Show when={open()}>
        <div ref={panel} class="info-pop" role="dialog" aria-labelledby={titleId} tabindex="-1">
          <div class="info-pop-head">
            <h4 id={titleId}>{props.title || t("info.how_it_works")}</h4>
            <button type="button" onClick={close} aria-label={t("common.close")}>×</button>
          </div>

          <Show when={props.intro}>
            <p class="info-pop-intro">{props.intro}</p>
          </Show>

          <div class="info-pop-body">
            <For each={props.items || []}>
              {(it, i) => (
                <div class="info-pop-item" style={`animation-delay:${i() * 40}ms`}>
                  <div class="info-pop-item-h">{it.h}</div>
                  <div class="info-pop-item-d">{it.d}</div>
                </div>
              )}
            </For>
          </div>
        </div>
      </Show>
    </>
  )
}
