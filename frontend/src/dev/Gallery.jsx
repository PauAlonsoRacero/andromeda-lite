import { t as t17 } from './../stores/i18n.js'
/**
 * Gallery.jsx — VIS-10: galería interna de componentes compartidos en todos sus estados, para la regresión visual.
 * SOLO desarrollo: index.jsx la carga cuando `import.meta.env.DEV` o la compilación de pruebas (`VITE_GALLERY=1`) y la
 * URL es `#/__gallery?design=1.2&theme=light`. En la compilación normal la condición es falsa en tiempo de compilación
 * y este módulo no se genera (lo comprueba tests/test_v10_vis10_galeria.py).
 */
import { For } from 'solid-js'
import './gallery.css'
import { t } from '../stores/i18n'
import { designClasses } from '../stores/settings'
import { StateView, STATES } from '../components/State'
import { Toggle, SettingRow } from '../components/SettingControls'
import Dropdown from '../components/Dropdown'
import ContextMeter from '../components/ContextMeter'

const params = new URLSearchParams((location.hash.split('?')[1]) || '')
export const GAL_DESIGN = ['1.0', '1.1', '1.2'].includes(params.get('design')) ? params.get('design') : '1.2'
export const GAL_THEME = params.get('theme') === 'light' ? 'light' : 'dark'

const CTX = { model: 'modelo-de-ejemplo', num_ctx: 8192, input_estimated: 3100, report: {
  num_ctx: 8192, trimmed: ['memoria'], layers: [
    { layer: 'instrucciones', tokens: 320, budget: 327 }, { layer: 'skills', tokens: 210, budget: 409 },
    { layer: 'memoria', tokens: 410, budget: 409, trimmed: true }, { layer: 'rag', tokens: 600, budget: 819 },
    { layer: 'web', tokens: 0 }, { layer: 'herramientas', tokens: 540, budget: 819, external: true },
    { layer: 'historial', tokens: 1020, budget: 1966 }] } }

function Item(props) {
  return (
    <section class="gal-item" data-gal={props.name}>
      <div class="gal-name">{props.name}</div>
      <div class="gal-body">{props.children}</div>
    </section>
  )
}

export default function Gallery() {
  document.body.className = ''
  for (const c of ['theme-' + GAL_THEME, ...designClasses(GAL_DESIGN), 'gallery']) document.body.classList.add(c)
  const noop = () => {}
  return (
    <main class="gal" aria-label={t17('gallery.component_gallery_ui')}>
      <h1 class="gal-h">{t17('gallery.gallery_ui')} {GAL_DESIGN} · {GAL_THEME}</h1>
      <For each={STATES}>{(k) => (
        <Item name={`state-${k}`}>
          <StateView kind={k} cause={k === 'error' ? 'ValueError: fallo en /Users/x/secreto/archivo.py' : t('art.empty_hint')}
            action={k === 'error' || k === 'blocked' ? { label: t('state.retry'), onClick: noop } : null} />
        </Item>
      )}</For>
      <Item name="state-inline"><StateView kind="empty" inline title={t('proj.no_files')} /></Item>
      <Item name="state-inline-loading"><StateView kind="loading" inline title={t('pj.loading')} /></Item>
      <Item name="state-banner"><StateView kind="blocked" variant="banner" title={t('mdl.ollama_down')} cause={t('mdl.install_ollama')} /></Item>
      <Item name="state-card"><StateView kind="empty" variant="card" title={t('mdl.none_active')} cause={t('mdl.activate_hint')} /></Item>
      <Item name="toggle"><Toggle checked label="on" onChange={noop} /> <Toggle checked={false} label="off" onChange={noop} /></Item>
      <Item name="setting-row"><SettingRow title={t('cap.trace_content')} desc={t('cap.trace_content_d')}><Toggle checked={false} onChange={noop} /></SettingRow></Item>
      <Item name="dropdown"><Dropdown ariaLabel="Idioma" value="es" options={[{ id: 'es', label: 'Español' }, { id: 'en', label: 'English' }]} onPick={noop} /></Item>
      <Item name="buttons">
        <button class="btn btn-primary">{t('ap.d12_try')}</button> <button class="btn btn-ghost">{t('ap.d12_dismiss')}</button>{' '}
        <button class="cust-add">{t('skills.create')}</button> <button class="btn btn-glass">{t('state.retry')}</button>
      </Item>
      <Item name="banners">
        <div class="banner banner-warn">warn</div><div class="banner banner-error">error</div><div class="banner banner-ok">ok</div>
      </Item>
      <Item name="context-meter"><ContextMeter context={CTX} /></Item>
    </main>
  )
}
