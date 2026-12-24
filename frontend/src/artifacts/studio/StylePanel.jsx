/**
 * StylePanel.jsx — el aspecto del artefacto abierto: los cinco temas, las marcas guardadas y «copiar el estilo de una captura».
 * Cambiar de estilo no toca el contenido y es una revisión más: se deshace con el paso atrás de siempre.
 * props: a, close(), onPick({theme, brand}) opcional (con el esquema abierto el estilo se aplica a las miniaturas, no al artefacto).
 */
import { createResource, createSignal, For, Show } from 'solid-js'
import { t } from '../../stores/i18n.js'
import { emitRevision } from '../shared/artcollab.js'
import { ta } from '../shared/art2Text.js'
import { IconBtn } from '../shared/parts.jsx'
import Icon from '../../components/Icon.jsx'
import { ask } from '../../services/dialog.js'
import { call, at, themeOf, swatches, newBrand, brandBody, imageFile, styleFile, BRAND_COLORS, IMAGE_TYPES } from './studio.js'
import './studio.css'

const readFile = (f) => new Promise((ok, no) => { const r = new FileReader(); r.onload = () => ok(r.result); r.onerror = () => no(r.error); r.readAsDataURL(f) })

/** Miniatura de un tema: su fondo, su titular con su letra y sus colores. */
function Swatch(p) {
  const c = () => p.colors
  return (
    <span class="st-sw" style={{ background: c()[0], color: c()[1], 'font-family': p.font }} aria-hidden="true">
      <b>Aa</b><i style={{ background: c()[2] }} /><i style={{ background: c()[3] }} />
    </span>
  )
}

export default function StylePanel(p) {
  const [cat, { mutate }] = createResource(() => call('/catalog'))
  const [busy, setBusy] = createSignal(false)
  const [err, setErr] = createSignal('')
  const [edit, setEdit] = createSignal(null)           // marca que se está creando o cambiando
  const [over, setOver] = createSignal(false)
  const [picked, setPicked] = createSignal({ theme: themeOf(p.a.content), brand: '' })
  let file, logo
  const themes = () => cat()?.themes || []
  const themeById = (id) => themes().find((x) => x.id === id) || themes()[0]
  const run = async (fn) => {
    if (busy()) return
    setBusy(true); setErr('')
    try { await fn() } catch (e) { setErr(String(e.message || e)) } finally { setBusy(false) }
  }
  const use = (sel) => run(async () => {
    if (p.onPick) p.onPick(sel)
    else emitRevision(await call(at(p.a.id, '/restyle'), sel), 'user')
    setPicked({ theme: '', brand: '', ...sel })
  })
  // ── tres direcciones y guía de diseño ──
  const [dirs, setDirs] = createSignal(null)
  const suggest = () => run(async () => setDirs((await call(at(p.a.id, '/directions'), {})).directions))
  const [guide, setGuide] = createSignal(null)
  const [text, setText] = createSignal('')
  const showGuide = (g) => { setGuide(g); setText(g.text) }
  const loadGuide = () => run(async () => showGuide(await call(at(p.a.id, '/guide'))))
  const saveGuide = () => run(async () => showGuide(await call(at(p.a.id, '/guide'), { text: text() }, { method: 'PUT' })))
  const fixGuide = () => run(async () => { emitRevision((await call(at(p.a.id, '/guide/fix'), {})).artifact, 'user'); showGuide(await call(at(p.a.id, '/guide'))) })
  const dropGuide = () => run(async () => showGuide(await call(at(p.a.id, '/guide'), null, { method: 'DELETE' })))
  const refresh = async () => mutate({ ...cat(), brands: (await call('/brands')).brands })
  const save = () => run(async () => {
    const b = edit()
    const r = b.id ? await call(`/brands/${b.id}`, { brand: brandBody(b), revision: b.revision }, { method: 'PUT' }) : await call('/brands', { brand: brandBody(b) })
    await refresh()
    setEdit(null)
    if (p.onPick) p.onPick({ brand: r.id })
    else emitRevision(await call(at(p.a.id, '/restyle'), { brand: r.id }), 'user')
    setPicked({ theme: '', brand: r.id })
  })
  const remove = () => run(async () => {
    if (!await ask(ta('st.brand_delete_q', { name: edit().name }))) return
    await call(`/brands/${edit().id}`, null, { method: 'DELETE' })
    setEdit(null); await refresh()
  })
  const clone = (f) => run(async () => {
    if (!f) throw new Error(ta('st.clone_type'))
    const r = await call('/style/clone', { image: await readFile(f), name: ta('st.clone_name'), file_name: f.name })
    setEdit({ fonts: { heading: themeById(r.brand.theme).fonts.heading[0], body: themeById(r.brand.theme).fonts.body[0] }, ...r.brand, adjusted: r.adjusted, plain: r.warnings?.includes('default_theme') })
  })
  const setLogo = (f) => run(async () => { if (f) setEdit({ ...edit(), logo: await readFile(f) }) })
  const drop = (e) => { e.preventDefault(); setOver(false); clone(styleFile(e.dataTransfer?.files)) }
  const paste = (e) => { const f = styleFile(e.clipboardData?.files); if (f) { e.preventDefault(); clone(f) } }

  return (
    <aside class="st-side" aria-label={ta('st.style')} data-testid="style-panel" onPaste={paste} onKeyDown={(e) => { if (e.key === 'Escape') { e.stopPropagation(); edit() ? setEdit(null) : p.close() } }}>
      <header><Show when={edit()}><IconBtn icon="undo" label={t('studio.back')} onClick={() => setEdit(null)} /></Show>
        <h3>{edit() ? ta(edit().id ? 'st.brand_edit' : 'st.brand_new') : ta('st.style')}</h3><IconBtn icon="close" label={t('uic.close')} onClick={p.close} /></header>
      <Show when={err()}><p class="ax-note warn" role="alert">{err()}</p></Show>
      <Show when={edit()} fallback={
        <div class="st-body" aria-busy={busy()}>
          <Show when={!p.onPick}>
            <button type="button" class="ax-btn" disabled={busy()} onClick={suggest} data-testid="style-directions"><Icon name="sparkle" size={14} />{ta(dirs() ? 'st.dir_again' : 'st.dir_ask')}</button>
            <Show when={dirs()}><div class="st-dirs" role="group" aria-label={ta('st.dir_title')}>
              <For each={dirs()}>{(x) => <button type="button" class="st-dir" disabled={busy()} onClick={() => use({ theme: x.theme })} data-direction={x.theme}>
                <img src={`data:image/svg+xml;charset=utf-8,${encodeURIComponent(x.preview)}`} alt="" /><span><b>{x.name}</b></span></button>}</For>
            </div></Show>
          </Show>
          <ul class="st-themes" aria-label={ta('st.themes')}>
            <For each={themes()}>{(x, i) => (
              <li style={{ '--i': i() }}><button type="button" class="st-card" aria-pressed={picked().theme === x.id} disabled={busy()} onClick={() => use({ theme: x.id })} data-theme-id={x.id}>
                <Swatch colors={swatches(x, themes())} font={x.fonts.heading.join(', ')} /><span>{x.name}</span>
              </button></li>
            )}</For>
          </ul>
          <Show when={cat()?.brands.length}>
            <h4>{ta('st.brands')}</h4>
            <ul class="st-brands">
              <For each={cat().brands}>{(b) => (
                <li>
                  <button type="button" class="st-row" aria-pressed={picked().brand === b.id} disabled={busy()} onClick={() => use({ brand: b.id })}>
                    <Swatch colors={swatches(b, themes())} font={b.fonts.heading || themeById(b.theme)?.fonts.heading.join(', ')} /><span>{b.name}</span>
                  </button>
                  <IconBtn icon="pencil" label={`${ta('st.brand_edit')}: ${b.name}`} onClick={() => setEdit({ ...b, colors: { ...newBrand(themeById(b.theme)).colors, ...b.colors } })} />
                </li>
              )}</For>
            </ul>
          </Show>
          <button type="button" class="ax-btn" disabled={!themes().length} onClick={() => setEdit(newBrand(themeById(picked().theme)))}><Icon name="plus" size={14} />{ta('st.brand_new')}</button>
          <button type="button" class="st-drop" classList={{ over: over() }} disabled={busy()} onClick={() => file.click()} data-testid="style-drop"
            onDragOver={(e) => { e.preventDefault(); setOver(true) }} onDragLeave={() => setOver(false)} onDrop={drop}>
            <Icon name="image" size={18} /><b>{ta('st.clone')}</b><small>{ta('st.clone_hint')}</small>
          </button>
          <Show when={!p.onPick}><details class="st-guide" onToggle={(e) => e.currentTarget.open && !guide() && loadGuide()} data-testid="style-guide">
            <summary>{ta('st.gd')}</summary>
            <Show when={guide()}>
              <p class="ax-note">{ta(guide().scope === 'project' ? 'st.gd_project' : 'st.gd_file')}</p>
              <Show when={guide().error}><p class="ax-note warn" role="alert">{guide().error}</p></Show>
              <textarea class="st-in" aria-label={ta('st.gd')} spellcheck={false} value={text()} onInput={(e) => setText(e.currentTarget.value)} />
              <span class="ax-links"><button type="button" class="ax-btn main" disabled={busy() || (guide().exists && text() === guide().text)} onClick={saveGuide}>{ta('st.gd_save')}</button>
                <Show when={guide().exists && guide().off}><button type="button" class="ax-btn" disabled={busy()} onClick={fixGuide} data-testid="guide-fix">{ta('st.gd_fix', { n: guide().off })}</button></Show>
                <Show when={guide().exists}><button type="button" class="ax-btn" disabled={busy()} onClick={dropGuide}>{ta('st.gd_drop')}</button></Show></span>
              <Show when={guide().exists && !guide().off}><p class="ax-note" role="status">{ta('st.gd_ok')}</p></Show>
            </Show>
          </details></Show>
          <input ref={file} type="file" hidden accept={[...IMAGE_TYPES, '.pptx', '.potx', '.docx', '.dotx'].join(',')} onChange={(e) => { const f = styleFile(e.currentTarget.files); e.currentTarget.value = ''; clone(f) }} />
        </div>}>
        <form class="st-body" onSubmit={(e) => { e.preventDefault(); save() }}>
          <div class="st-preview" style={{ background: edit().colors.background, color: edit().colors.text, 'font-family': edit().fonts.body }}>
            <Show when={edit().logo}><img src={edit().logo} alt="" /></Show>
            <b style={{ 'font-family': edit().fonts.heading }}>{edit().name || ta('st.brand_sample')}</b><span>{ta('st.brand_text')}</span>
            <span class="st-chips"><i style={{ background: edit().colors.primary }} /><i style={{ background: edit().colors.accent }} /></span>
          </div>
          <Show when={edit().adjusted?.length}><p class="ax-note">{ta('st.clone_adjusted')}</p></Show>
          <Show when={edit().plain}><p class="ax-note">{ta('st.clone_plain')}</p></Show>
          <label class="st-f"><span>{ta('st.brand_name')}</span><input class="st-in" required maxLength={60} value={edit().name} onInput={(e) => setEdit({ ...edit(), name: e.currentTarget.value })} /></label>
          <div class="st-colors">
            <For each={BRAND_COLORS}>{(k) => (
              <label><input type="color" value={edit().colors[k] || '#000000'} onInput={(e) => setEdit({ ...edit(), colors: { ...edit().colors, [k]: e.currentTarget.value } })} /><span>{ta(`st.c_${k}`)}</span></label>
            )}</For>
          </div>
          <For each={['heading', 'body']}>{(k) => (
            <label class="st-f"><span>{ta(`st.f_${k}`)}</span>
              <select class="st-in" value={edit().fonts[k]} onChange={(e) => setEdit({ ...edit(), fonts: { ...edit().fonts, [k]: e.currentTarget.value } })}>
                <For each={cat().fonts}>{(f) => <option value={f}>{f}</option>}</For>
              </select></label>
          )}</For>
          <div class="st-f"><span>{ta('st.logo')}</span>
            <span class="ax-links"><button type="button" class="ax-btn" onClick={() => logo.click()}>{ta('st.logo_pick')}</button>
              <Show when={edit().logo}><button type="button" class="ax-btn" onClick={() => { const { logo: _, ...b } = edit(); setEdit(b) }}>{t('uic.remove')}</button></Show></span></div>
          <input ref={logo} type="file" hidden accept={IMAGE_TYPES.join(',')} onChange={(e) => { const f = imageFile(e.currentTarget.files); e.currentTarget.value = ''; setLogo(f) }} />
          <div class="st-actions">
            <button type="submit" class="ax-btn main" disabled={busy() || !edit().name.trim()}>{ta('st.brand_save')}</button>
            <Show when={edit().id}><button type="button" class="ax-btn" disabled={busy()} onClick={remove}>{t('art.delete')}</button></Show>
          </div>
        </form>
      </Show>
    </aside>
  )
}
