/**
 * Start.jsx — BOOT-04: configuración inicial (antes Onboarding.jsx).
 * Pasos (Apéndice B.4): 0 Hola (tres tarjetas y hardware) · 1 Ollama (detectar; si falta, comando literal que el
 * usuario ejecuta: Andromeda no instala nada, SEC-02) · 2 Modelos recomendados por hardware (MOD-02) con descarga
 * cancelable · 3 Activación (asignar y probar con una consulta) · 4 Listo (recorrido breve y enlace a la Guía).
 * Saltar deja un estado útil y un recordatorio no intrusivo. Sin listas de modelos fijas ni roles de la edición Pro.
 */
import '../styles/privacy.css'
import { createSignal, createResource, For, Show, onMount } from 'solid-js'
import axios from 'axios'
import { t, lang } from '../stores/i18n.js'
import { pulls, startPull, cancelPull } from '../stores/pulls.js'
import { STEPS, firstPendingStep, ollamaInstallCommand } from '../services/startstate.js'
import { StateLoading, StateError } from './State.jsx'

const fill = (txt, p) => Object.entries(p || {}).reduce((a, [k, v]) => a.replace(`{${k}}`, v), txt)

export default function Start(props) {
  const [step, setStep] = createSignal('hello')
  const [setup, setSetup] = createSignal(null)
  const [checking, setChecking] = createSignal(false)
  const [copied, setCopied] = createSignal(false)
  const [elegido, setElegido] = createSignal('')
  const [prueba, setPrueba] = createSignal(null)          // { ok, ms } | { ok:false, msg }
  const [probando, setProbando] = createSignal(false)
  const [hw] = createResource(async () => { try { return (await axios.get('/api/health/hardware', { timeout: 6000 })).data } catch { return null } })
  const [rec, { refetch: recargarRec }] = createResource(async () => { try { return (await axios.get('/api/models/recommend', { timeout: 10000 })).data } catch { return null } })

  async function comprobar() {
    setChecking(true)
    try { setSetup((await axios.get('/api/health/setup', { timeout: 8000 })).data) } catch { setSetup({ ollama_reachable: false }) }
    setChecking(false)
    return setup()
  }
  onMount(comprobar)
  const instalados = () => new Set([...(setup()?.installed_models || []),
    ...Object.entries(pulls()).filter(([, j]) => j.status === 'done').map(([m]) => m)])
  const hayModelos = () => instalados().size > 0
  const estado = () => ({ ollama: !!setup()?.ollama_reachable, hasModels: hayModelos(), hasActive: (setup()?.active_specialists || 0) > 0 })
  const seguir = async () => { await comprobar(); setStep(firstPendingStep(estado())); if (step() === 'models') recargarRec() }

  async function activar() {
    const m = elegido() || [...instalados()][0]
    if (!m) return
    setProbando(true); setPrueba(null)
    try {
      await axios.put('/api/models/generalist', { model_name: m, active: true })
      const r = (await axios.post('/api/models/generalist/test', {}, { timeout: 120000 })).data
      setPrueba({ ok: true, ms: Math.round(r.latency_ms || r.elapsed_ms || 0) })
    } catch (e) { setPrueba({ ok: false, msg: e?.response?.data?.message || t('err.generic') }) }
    setProbando(false)
  }
  const os = () => hw()?.os || (navigator.platform || '')
  const cmd = () => ollamaInstallCommand(os())
  const copiar = () => { try { navigator.clipboard.writeText(cmd()); setCopied(true); setTimeout(() => setCopied(false), 2000) } catch { /* sin portapapeles */ } }
  const sugeridos = () => [...(rec()?.categories?.chat || []), ...(rec()?.categories?.embeddings || []).slice(0, 1)]
  const razon = (r) => fill(t('rec.' + r.code), r.params)
  // CATALOGO-GAMAS-01DIC: gama del equipo y de cada modelo, y «sin medir», ya traducidos por el backend (sin claves i18n nuevas)
  const tr = (o) => (o && (o[lang()] || o.en || o.es)) || ''

  return (
    <div class="start" role="dialog" aria-modal="true" aria-labelledby="start-title">
      <div class="start-box">
        <div class="start-head">
          <h1 id="start-title">{t('start.title')}</h1>
          <ol class="start-steps" aria-label={t('start.progress')}>
            <For each={STEPS}>{(s, i) => (
              <li classList={{ on: step() === s, done: STEPS.indexOf(step()) > i() }} aria-current={step() === s ? 'step' : undefined}>{t('start.s_' + s)}</li>
            )}</For>
          </ol>
        </div>

        <Show when={step() === 'hello'}>
          <section class="start-sec">
            <div class="start-cards">
              <For each={['private', 'agent', 'extend']}>{(k) => (
                <div class="sheet-card start-card"><b>{t('start.card_' + k)}</b><small>{t('start.card_' + k + '_d')}</small></div>
              )}</For>
            </div>
            <div class="start-hw" role="status">
              <Show when={hw()} fallback={<StateLoading inline title={t('start.hw_detecting')} />}>
                {fill(t(hw().gpus?.length ? 'start.hw' : 'start.hw_nogpu'), { ram: Math.round(hw().ram_total_gb || 0), vram: Math.round(hw().total_vram_gb || 0),
                  gpu: hw().gpus?.[0]?.name || t('start.no_gpu'), cpu: hw().cpu_model || '' })}
              </Show>
            </div>
            <div class="sheet-actions"><button class="btn btn-primary" onClick={seguir}>{t('start.begin')}</button></div>
          </section>
        </Show>

        <Show when={step() === 'ollama'}>
          <section class="start-sec">
            <h2>{t('onb.install_title')}</h2>
            <p class="section-sub">{t('onb.install_desc')}</p>
            <p class="section-sub">{t('start.cmd_hint')}</p>
            <div class="start-cmd"><code>{cmd()}</code>
              <button class="btn btn-ghost" onClick={copiar}>{copied() ? '✓ ' + t('mb.copied') : t('mb.copy')}</button></div>
            <a class="start-link" href="https://ollama.com/download" target="_blank" rel="noopener noreferrer">{t('onb.download_ollama')} ↗</a>
            <Show when={setup() && !setup().ollama_reachable && !checking()}>
              <StateError inline title={t('onb.ollama_not_found')} />
            </Show>
            <div class="sheet-actions"><button class="btn btn-primary" disabled={checking()} onClick={seguir}>{checking() ? t('onb.checking') : t('onb.already_installed')}</button></div>
          </section>
        </Show>

        <Show when={step() === 'models'}>
          <section class="start-sec">
            <h2>{t('onb.step2')}</h2>
            <p class="section-sub">{fill(t('start.models_for'), { gb: rec()?.memory_gb ?? '…' })}<Show when={rec()?.gama}> · {tr(rec().gama.phrase)}</Show></p>
            <Show when={rec()} fallback={<StateLoading />}>
              <For each={sugeridos()}>{(m) => {
                const j = () => pulls()[m.name]
                const activo = () => j() && !['done', 'error', 'cancelled'].includes(j().status)
                const listo = () => instalados().has(m.name) || m.installed
                return (
                  <div class="sheet-card start-model">
                    <div class="start-model-head">
                      <div class="pv-col-flex"><b class="sec-path">{m.name}</b>
                        <small>{fill(t('start.size'), { gb: m.size_gb, need: m.requirements.memory_gb })}<Show when={m.gama_label}> · {tr(m.gama_label)}</Show><Show when={m.estado === 'sin medir'}> · {tr(m.estado_label)}</Show></small></div>
                      <Show when={!listo()} fallback={<span class="sec-pill on">{t('onb.downloaded')}</span>}>
                        <Show when={activo()} fallback={<button class="btn btn-primary" onClick={() => startPull(m.name).catch(() => {})}>{j()?.status === 'error' ? t('onb.retry') : t('onb.download')}</button>}>
                          <button class="btn btn-glass" onClick={() => cancelPull(m.name)}>{t('start.cancel')} · {j().pct || 0}%</button>
                        </Show>
                      </Show>
                    </div>
                    <ul class="start-reasons"><For each={m.reasons.slice(0, 3)}>{(r) => <li>{razon(r)}</li>}</For></ul>
                  </div>
                )
              }}</For>
              <Show when={rec().none_fit}><StateError inline title={t('start.none_fit')} /></Show>
            </Show>
            <div class="sheet-actions"><button class="btn btn-primary" disabled={!hayModelos()} onClick={seguir}>{t('onb.continue')}</button></div>
          </section>
        </Show>

        <Show when={step() === 'activate'}>
          <section class="start-sec">
            <h2>{t('onb.step3')}</h2>
            <p class="section-sub">{t('start.activate_d')}</p>
            <div class="start-chips" role="radiogroup" aria-label={t('onb.step3')}>
              <For each={[...instalados()].filter(m => !/embed/i.test(m))}>{(m) => (
                <button class="seg-b" role="radio" aria-checked={(elegido() || [...instalados()][0]) === m} classList={{ on: (elegido() || [...instalados()][0]) === m }} onClick={() => setElegido(m)}>{m}</button>
              )}</For>
            </div>
            <Show when={prueba()}>
              <p role="status" class={prueba().ok ? 'start-ok' : 'sec-err'}>{prueba().ok ? fill(t('start.test_ok'), { ms: prueba().ms }) : prueba().msg}</p>
            </Show>
            <div class="sheet-actions">
              <button class="btn btn-glass" disabled={probando()} onClick={activar}>{probando() ? t('onb.checking') : t('start.test')}</button>
              <button class="btn btn-primary" disabled={!prueba()?.ok} onClick={() => setStep('ready')}>{t('onb.continue')}</button>
            </div>
          </section>
        </Show>

        <Show when={step() === 'ready'}>
          <section class="start-sec">
            <h2>{t('start.ready')}</h2>
            <ul class="start-tour"><For each={['chat', 'code', 'settings']}>{(k) => <li>{t('start.tour_' + k)}</li>}</For></ul>
            <div class="sheet-actions">
              <button class="btn btn-primary" onClick={() => props.onDone?.('done')}>{t('start.go')}</button>
            </div>
          </section>
        </Show>

        <Show when={step() !== 'ready'}>
          <button class="btn btn-ghost start-skip" onClick={() => props.onDone?.('skipped')}>{t('onb.skip')}</button>
        </Show>
      </div>
    </div>
  )
}
