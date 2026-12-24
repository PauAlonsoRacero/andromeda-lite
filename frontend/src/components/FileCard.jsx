import { toast } from './Toaster.jsx'
import { fromCard } from '../services/cardMotion.js'
/**
 * FileCard.jsx — UI7-FILE: tarjeta de archivo creado con portada (primera página, diapositiva, web o imagen) antes de abrirlo.
 * Pulsar la tarjeta abre la vista previa del panel; «Abrir» y «Descargar» no navegan la ventana (services/outputActions).
 * Un artefacto del estudio ({artifact, title, format}) se abre en Artefactos.
 * props: file {path, format?, size?, project?, folder?}
 */
import { Show, createSignal, onMount } from 'solid-js'
import { t } from '../stores/i18n.js'
import { tp } from '../services/pmnText.js'
import { openPreview } from '../stores/preview.js'
import { CREATE_ENTRIES, openArtifact } from '../stores/artifactCreate.js'
import { openOutput, downloadOutput } from '../services/outputActions.js'
import { isDesktopApp, downloadWorkspaceFile } from '../services/download.js'
import { coverPlan, titleOf, kindKey, kindOf, extOf, excerpt, sizeLabel } from '../services/fileCard.js'
import Icon from './Icon'

const ARTIFACT_ICON = Object.fromEntries(CREATE_ENTRIES.map(e => [e.type, e.icon]))
const postJson = (u, b) => fetch(u, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(b) }).then(r => r.json().catch(() => null))

export function Cover(props) {
  const plan = () => coverPlan(props.file)
  const [txt, setTxt] = createSignal('')
  const [failed, setFailed] = createSignal(false)
  let box
  onMount(() => {
    if (plan().how !== 'text') return
    const load = () => fetch(plan().src).then(async r => {
      if (!r.ok || !r.body) return
      const rd = r.body.getReader()
      try { const { value } = await rd.read(); setTxt(excerpt(new TextDecoder().decode(value?.subarray(0, 4096)), extOf(props.file.path))) } finally { await rd.cancel() }
    }).catch(() => setFailed(true))
    if (typeof IntersectionObserver === 'function' && box) {
      const io = new IntersectionObserver((es) => { if (es.some(e => e.isIntersecting)) { io.disconnect(); load() } })
      io.observe(box)
    } else load()
  })
  return (
    <div ref={box} class={`fc-cover k-${kindOf(props.file.path)}`} classList={{ portrait: plan().portrait !== false, landscape: plan().portrait === false }} aria-hidden="true">
      <Show when={!failed()} fallback={<span class="fc-ico"><Icon name="file" size={22} /></span>}>
        <Show when={plan().how === 'img'}><img src={plan().src} alt="" loading="lazy" onError={() => setFailed(true)} /></Show>
        <Show when={plan().how === 'frame'}>
          <div class="fc-frame"><iframe src={plan().src} title="" tabindex="-1" sandbox="" loading="lazy" referrerpolicy="no-referrer" /></div>
        </Show>
        <Show when={plan().how === 'text'}><pre class="fc-txt">{txt()}</pre></Show>
        <Show when={plan().how === 'icon'}><span class="fc-ico"><Icon name={ARTIFACT_ICON[props.file.format] || 'file'} size={22} /></span></Show>
      </Show>
      <Show when={!props.file.artifact}><span class="fc-badge">{extOf(props.file.path).toUpperCase() || 'FILE'}</span></Show>
    </div>
  )
}

export default function FileCard(props) {
  const f = () => props.file
  const deps = () => ({ desktop: isDesktopApp(), post: postJson, openTab: (u) => window.open(u, '_blank', 'noopener'), download: downloadWorkspaceFile })
  const say = (r) => toast.info(r?.key ? tp('pmn.' + r.key).replace('{x}', r.detail || '') : '')
  const name = () => f().artifact ? f().title : titleOf(f().path)
  const open = (e) => f().artifact ? openArtifact(f().artifact) : fromCard(e.currentTarget, () => openPreview(f().path, f().project || null, [], f().folder || ''))
  const sub = () => f().artifact ? t('studio.type_' + f().format) : [t(kindKey(f().path)), extOf(f().path).toUpperCase(), sizeLabel(f().size)].filter(Boolean).join(' · ')
  return (
    <div class="fc" role="group" aria-label={name()} data-testid="file-card">
      <button type="button" class="fc-main" onClick={open} title={f().path || name()}>
        <Cover file={f()} />
        <span class="fc-text">
          <span class="fc-title">{name()}</span>
          <span class="fc-sub">{sub()}</span>
          <Show when={props.version > 1}><span class="fc-sub">v{props.version}</span></Show>
        </span>
      </button>
      <Show when={!f().artifact}><div class="fc-actions">
        <button type="button" class="fc-btn" title={t('ag.out_open')} aria-label={t('ag.out_open')} onClick={async () => say(await openOutput(f(), deps()))}><Icon name="expand" size={15} /></button>
        <button type="button" class="fc-btn" title={t('ag.out_download')} aria-label={t('ag.out_download')} onClick={async () => say(await downloadOutput(f(), deps()))}><Icon name="download" size={15} /></button>
      </div></Show>
    </div>
  )
}
