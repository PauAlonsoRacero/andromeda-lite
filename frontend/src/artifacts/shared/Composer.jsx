/** Composer.jsx — la caja en la que se escribe la petición (barra de «Pregunta a Andromeda» y conversación lateral) y su progreso. */
import { createEffect, For, Show, onMount } from 'solid-js'
import { t } from '../../stores/i18n.js'
import { envPrivate } from '../../stores/artifactCreate.js'
import { renderMarkdown } from '../../services/markdown.js'
import { IconBtn, Popover } from './parts.jsx'
import { utilsFor, diffWords } from './envutils.js'
import { activeSelection, setActiveSelection } from './selstate.js'
import { ta } from './art2Text.js'
import Icon from '../../components/Icon.jsx'
import { canPlan } from '../studio/studio.js'
import { canGround, wholeFor } from './sources.js'

export const FILE_TYPES = '.txt,.md,.markdown,.csv,.tsv,.json,.html,.xlsx,.docx,.pdf,.pptx'

/** Lo que más se pide sobre un trozo marcado. En una hoja solo tiene sentido dibujarlo. */
const quickFor = (type) => ({ docs: ['exec', 'chart', 'short'], slides: ['exec', 'chart', 'short'], sheet: ['chart'] }[type] || [])

export default function Composer(p) {
  let file, box
  const s = () => p.s
  // Con la conversación a la vista, un fallo que ya está escrito en ella no se repite encima de la caja.
  const flat = (x) => String(x || '').replace(/\s+/g, ' ').trim()
  const said = () => p.inChat && flat(s().messages().at(-1)?.content) === flat(s().notice())
  const listening = () => s().voice() === 'listening'
  const grow = () => { if (box) { box.style.height = 'auto'; box.style.height = `${Math.min(box.scrollHeight, 160)}px` } }
  createEffect(() => { s().ask(); grow() })
  onMount(() => { if (p.autofocus) requestAnimationFrame(() => box?.focus({ preventScroll: true })) })
  return (
    <div class="ax-composer-wrap">
      <Show when={envPrivate()}><p class="ax-note" role="status">{t('ui7.env_private')}</p></Show>
      <Show when={s().voice() && s().voice() !== 'starting'}><p class="ax-note" role="status">{t('voice.' + s().voice())}</p></Show>
      <Show when={s().notice() && !said()}><p class="ax-note warn" role="alert">{s().notice()}</p></Show>
      <Show when={s().reading()}><p class="ax-note" role="status">{ta('gen.src_reading', { file: s().reading() })}</p></Show>
      <Show when={s().files().length || activeSelection()?.snippet}>
        <ul class="ax-ctx">
          <For each={s().files()}>{(c, i) => <li title={c.parts}><Icon name="file" size={12} /><span>{c.name}</span>
            <IconBtn icon="close" class="xs" label={t('uic.remove')} onClick={() => s().setFiles(s().files().filter((_, k) => k !== i()))} /></li>}</For>
          <Show when={canGround(p.a.type, s().files())}>
            <li class="ax-quick"><button type="button" data-testid="grounded" class={s().grounded() ? 'on' : ''} aria-pressed={s().grounded()} title={ta('gen.grounded_tip')} onClick={() => s().setGrounded(!s().grounded())}>{ta('gen.grounded')}</button></li>
          </Show>
          <Show when={activeSelection()?.snippet}>
            <li data-testid="art2-sel-chip"><Icon name="cursor" size={12} /><span>{activeSelection().snippet}</span>
              <IconBtn icon="close" class="xs" label={ta('art2.sel_clear')} onClick={() => setActiveSelection(null)} /></li>
            <For each={quickFor(p.a.type)}>{(k) => <li class="ax-quick"><button type="button" data-testid={`quick-${k}`} disabled={envPrivate() || s().running()} onClick={() => s().send(ta(`gen.q_${k}_ask`))}>{ta(`gen.q_${k}`)}</button></li>}</For>
          </Show>
        </ul>
      </Show>
      <div class="ax-composer">
        <input ref={file} type="file" hidden multiple accept={FILE_TYPES} onChange={(e) => { s().attach(e.currentTarget.files); e.currentTarget.value = '' }} />
        <Popover label={ta('gen.more')} noChevron btnClass="ax-ib" button={<Icon name="plus" size={18} />}>
          {(close) => <>
            <button role="menuitem" disabled={envPrivate()} onClick={() => { close(); file.click() }}><Icon name="file" size={15} />{ta('gen.attach')}</button>
            <Show when={!p.empty}>
              <hr />
              <For each={wholeFor(p.a.type)}>{(k) => <button role="menuitem" data-tool={'whole-' + k} disabled={envPrivate() || s().running()} onClick={() => { close(); if (k === 'lang') { s().setAsk(ta('gen.w_lang_ask')); queueMicrotask(() => { box.focus(); box.setSelectionRange(box.value.length, box.value.length) }) } else s().send(ta(`gen.w_${k}_ask`)) }}>{ta(`gen.w_${k}`)}</button>}</For>
              <hr />
              <For each={utilsFor(p.a.type)}>{(id) => <button role="menuitem" data-tool={'util-' + id} disabled={envPrivate() || s().util()?.busy} onClick={() => { close(); s().useUtility(id) }}>{ta(`art2.util.${p.a.type}.${id}`)}</button>}</For>
            </Show>
          </>}
        </Popover>
        <textarea ref={box} rows={1} disabled={envPrivate()} aria-label={t('ux.layout.ask')} placeholder={ta(p.empty ? 'gen.ask_ph' : 'gen.change_ph')} value={s().ask()}
          onInput={(e) => s().setAsk(e.currentTarget.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); s().send() }
            else if (e.key === 'Escape' && p.onClose) { e.preventDefault(); e.stopPropagation(); p.onClose() }
          }} />
        <Show when={p.empty && canPlan(p.a)}><IconBtn icon="plan" tool="plan-first" on={s().planFirst()} pressed={s().planFirst()} label={ta('st.bp_first')} disabled={envPrivate()} onClick={() => s().setPlanFirst(!s().planFirst())} /></Show>
        <IconBtn icon={listening() ? 'stop' : 'mic'} on={listening()} label={t(listening() ? 'voice.stop' : 'voice.dictate')} disabled={envPrivate() || ['starting', 'transcribing'].includes(s().voice())} onClick={s().dictate} />
        <Show when={s().running()} fallback={
          <button type="button" class="ax-send" title={ta('art2.send')} aria-label={ta('art2.send')} disabled={envPrivate() || (!s().ask().trim() && !s().files().length)} onClick={s().send}>
            <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 19V5M6 11l6-6 6 6" /></svg>
          </button>}>
          <button type="button" class="ax-send busy" title={ta('art2.cancel')} aria-label={ta('art2.cancel')} onClick={s().cancel}><Icon name="stop" size={14} /></button>
        </Show>
      </div>
    </div>
  )
}

/** Lo que está haciendo ahora, con lo que lleva escrito. */
export function Progress(p) {
  const text = () => {
    const r = p.run
    if (r.phase === 'writing' && r.total) return ta('gen.parts', { n: Math.min(r.total, (r.ready || 0) + 1), total: r.total })
    return ta(`gen.ph_${r.phase || 'starting'}`, { n: r.attempt }) + (r.chars ? ` · ${ta('gen.chars', { n: r.chars.toLocaleString() })}` : '')
  }
  return <p class="ax-progress" role="status" data-phase={p.run.phase}><span class="ax-pulse" aria-hidden="true" />{text()}</p>
}

export const Markdown = (p) => <div class="ax-md" innerHTML={renderMarkdown(p.text || '')} />

/** Tarjeta sobre la barra: progreso, resultado de la última petición o propuesta de una acción rápida. */
export function DockCard(p) {
  const s = () => p.s
  const u = () => s().util()
  const live = () => s().running()
  const res = () => s().result()
  const note = (x) => [x.reason && x.reason !== 'text_only' ? ta(`art2.util_r_${x.reason}`) : '', x.skipped ? ta('art2.util_skipped', { n: x.skipped }) : '', x.left ? ta('art2.util_left', { n: x.left }) : ''].filter(Boolean).join(' ')
  const Close = (q) => <IconBtn icon="close" class="xs ax-x" label={t('uic.close')} onClick={q.onClick} />
  return (
    <>
      <Show when={live()}>
        <div class="ax-toast"><Show when={s().run().text} fallback={<Progress run={s().run()} />}><Markdown text={s().run().text} /></Show>
          <button type="button" class="ax-btn" onClick={s().cancel}>{ta('art2.cancel')}</button></div>
      </Show>
      <Show when={!live() && res()}>
        <div class="ax-toast" role="status" data-testid="env-result">
          <Markdown text={res().content} />
          <Show when={res().result?.exports}><span class="ax-links"><For each={p.formats}>{(f) => <a class="ax-btn" href={`/api/art/${p.a.id}/export?fmt=${f}`} download>{f.toUpperCase()}</a>}</For></span></Show>
          <Show when={res().result?.changed}><button type="button" class="ax-btn" onClick={() => { p.onUndo(); s().setResult(null) }}>{ta('art2.step_undo')}</button></Show>
          <Close onClick={() => s().setResult(null)} />
        </div>
      </Show>
      <Show when={u()}>
        <div class="ax-toast col" role="status" data-testid="env-util-out">
          <b>{ta(`art2.util.${p.a.type}.${u().id}`)}</b>
          <Show when={!u().busy} fallback={<p class="ax-progress"><span class="ax-pulse" aria-hidden="true" />{ta('art2.util_busy')}</p>}>
            <Show when={!u().error} fallback={<p class="ax-note warn" role="alert">{ta('art2.util_err')} {u().error}</p>}>
              <Show when={u().ops} fallback={<Markdown text={u().text} />}>
                <ul class="art2-diff" aria-label={ta('art2.util_preview')} data-testid="env-util-preview">
                  <For each={u().preview}>{(v) => <li><b>{v.where}</b> <span><For each={diffWords(v.before, v.after)}>{(d) => d.t === 'del' ? <del>{d.s}</del> : d.t === 'ins' ? <ins>{d.s}</ins> : d.s}</For></span></li>}</For>
                </ul>
              </Show>
              <Show when={note(u())}><p class="ax-note">{note(u())}</p></Show>
              <span class="ax-links">
                <button type="button" class="ax-btn main" disabled={u().applying} onClick={s().applyUtility} data-testid="env-util-apply">{ta(u().ops ? 'art2.util_apply_now' : 'gen.use')}</button>
                <button type="button" class="ax-btn" onClick={() => navigator.clipboard?.writeText(u().text)}>{ta('art2.util_copy')}</button>
              </span>
            </Show>
          </Show>
          <Close onClick={() => s().setUtil(null)} />
        </div>
      </Show>
    </>
  )
}
