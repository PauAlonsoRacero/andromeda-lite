/**
 * HardwareLive.jsx — Lectura en vivo de la GPU NVIDIA (MLOps fase 3) y coste del propio muestreo.
 * Se actualiza solo mientras está en pantalla y la ventana visible; si el muestreo es caro, espacia las lecturas.
 */
import { For, Show, createSignal, onCleanup, onMount } from 'solid-js'
import axios from 'axios'
import { gpuCards, formatHw, refreshInterval } from '../widgets/hardware.js'
import { thresholdState } from '../widgets/registry.js'
import { t } from '../stores/i18n.js'

/** Sube cada vez que se guarda una muestra: los gráficos de historial de GPU se vuelven a pedir. */
export const [hwTick, setHwTick] = createSignal(0)
/** ¿Hay una GPU que se pueda medir? Sin ella no se enseña nada: ni aviso ni gráficos vacíos. */
export const [hwAvailable, setHwAvailable] = createSignal(false)
const COLOR = { ok: 'var(--green)', warn: 'var(--amber)', bad: 'var(--red)', none: 'var(--text-3)' }
const MARK = { ok: '●', warn: '▲', bad: '■', none: '○' }

export default function HardwareLive() {
  const [data, setData] = createSignal(null)
  const [fail, setFail] = createSignal(false)
  let timer = null, alive = true
  async function tick() {
    if (!alive) return
    if (!document.hidden) {
      try { const d = (await axios.get('/api/metrics/hardware/live')).data
        setData(d); setFail(false); setHwAvailable(!!d.available)
        if (d.sample && !d.throttled) setHwTick(n => n + 1) } catch { setFail(true) }
    }
    timer = setTimeout(tick, refreshInterval(data()?.sample?.sample_ms))
  }
  onMount(tick)
  onCleanup(() => { alive = false; clearTimeout(timer) })
  const g = () => data()?.sample?.gpus?.[0]
  const cards = () => gpuCards(g())
  return (
    <Show when={hwAvailable()}>
    <section class="mx-card mx-l" aria-label={t('mx.hw.title')}>
      <header class="mx-head"><div><h3 class="mx-title">{t('mx.hw.title')}</h3><Show when={g()?.name}><div class="hw-s">{g().name}</div></Show></div></header>
      <Show when={!fail()} fallback={<div class="mx-empty">{t('mx.error')}</div>}>
        <Show when={data()} fallback={<div class="mx-skel" aria-busy="true" />}>
          <Show when={data().available && g()} fallback={<div class="mx-empty">{t('mx.hw.none')}</div>}>
            <div class="hw-grid">
              <For each={cards()}>{(c) => {
                const st = c.th ? thresholdState(c.value, c.th) : 'none'
                return (
                  <div class="hw-card">
                    <div class="hw-l">{t('mx.hw.' + c.id)}</div>
                    <div class="hw-v" style={`color:${st === 'none' ? 'var(--text-1)' : COLOR[st]}`}>{c.th && st !== 'none' ? MARK[st] + ' ' : ''}{formatHw(c.value, c.unit)}</div>
                    <Show when={c.sub}><div class="hw-s">{c.sub}</div></Show>
                  </div>
                )
              }}</For>
            </div>
          </Show>
        </Show>
      </Show>
    </section>
    </Show>
  )
}
