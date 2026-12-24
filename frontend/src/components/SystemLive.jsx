/**
 * SystemLive.jsx — Memoria y disco en vivo (RAM, swap, disco, tamaño de datos y modelos, modelos cargados).
 * Solo mide mientras está en pantalla y la ventana visible, cada 10 s.
 */
import { For, Show, createSignal, onCleanup, onMount } from 'solid-js'
import axios from 'axios'
import { systemCards, formatSys, splitLoaded, fmtBytes } from '../widgets/system.js'
import { thresholdState } from '../widgets/registry.js'
import { t } from '../stores/i18n.js'

const COLOR = { ok: 'var(--green)', warn: 'var(--amber)', bad: 'var(--red)', none: 'var(--text-3)' }
const MARK = { ok: '●', warn: '▲', bad: '■', none: '○' }

export default function SystemLive() {
  const [data, setData] = createSignal(null)
  const [fail, setFail] = createSignal(false)
  let timer = null, alive = true
  async function tick() {
    if (!alive) return
    if (!document.hidden) {
      try { setData((await axios.get('/api/metrics/system/live')).data); setFail(false) } catch { setFail(true) }
    }
    timer = setTimeout(tick, 10000)
  }
  onMount(tick)
  onCleanup(() => { alive = false; clearTimeout(timer) })
  const cards = () => systemCards(data())
  const loaded = () => splitLoaded(data()?.loaded)
  return (
    <section class="mx-card mx-l" aria-label={t('mx.sys.title')}>
      <header class="mx-head"><h3 class="mx-title">{t('mx.sys.title')}</h3></header>
      <Show when={!fail()} fallback={<div class="mx-empty">{t('mx.error')}</div>}>
        <Show when={data()} fallback={<div class="mx-skel" aria-busy="true" />}>
          <div class="hw-grid">
            <For each={cards()}>{(c) => {
              const st = c.th ? thresholdState(c.value, c.th) : 'none'
              return (
                <div class="hw-card">
                  <div class="hw-l">{t('mx.sys.' + c.id)}</div>
                  <div class="hw-v" style={`color:${st === 'none' ? 'var(--text-1)' : COLOR[st]}`}>{c.th && st !== 'none' ? MARK[st] + ' ' : ''}{formatSys(c.value, c.unit)}</div>
                  <Show when={c.sub}><div class="hw-s">{c.sub}</div></Show>
                </div>
              )
            }}</For>
          </div>
          <Show when={loaded()}>
            <div class="sys-loaded">
              <div class="hw-l">{t('mx.sys.loaded_llm')}</div>
              <Show when={loaded().llms.length} fallback={<div class="hw-s">{t('mx.sys.none_loaded')}</div>}>
                <For each={loaded().llms}>{(m) => <div class="hw-s">{m.model} · {fmtBytes(m.size)}{m.gpuPct != null ? ` · ${m.gpuPct} % ${t('mx.sys.on_gpu')}` : ''}</div>}</For>
              </Show>
              <Show when={loaded().multi}><div class="hw-s" style="color:var(--warn, #e0a030)">⚠ {t('mx.sys.multi_warn')}</div></Show>
              <Show when={loaded().embeddings.length}>
                <div class="hw-l" style="margin-top:8px">{t('mx.sys.loaded_emb')}</div>
                <For each={loaded().embeddings}>{(m) => <div class="hw-s">{m.model} · {fmtBytes(m.size)}</div>}</For>
              </Show>
            </div>
          </Show>
        </Show>
      </Show>
    </section>
  )
}
