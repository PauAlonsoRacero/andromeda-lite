/**
 * VoiceSettings.jsx — Configuración → Voz: estado del dictado local e instalación del modelo
 * con consentimiento explícito. Nada se descarga hasta pulsar "Descargar" en el diálogo.
 */
import { createSignal, onMount, onCleanup, Show, For } from 'solid-js'
import axios from 'axios'
import { Toggle, SettingRow } from './SettingControls.jsx'
import { voiceMode, setVoiceMode, ttsVoice, setTtsVoice, ttsRate, setTtsRate, ttsEngine, setTtsEngine, voiceAutoModel, setVoiceAutoModel } from '../stores/settings.js'
import { t, lang } from '../stores/i18n.js'
import { rankVoices, ttsAvailable, stopSpeaking } from '../services/voice.js'
import { errorMessage } from '../services/errors.js'
import { speakAuto, forgetNeuralStatus } from '../services/neuralVoice.js'

export default function VoiceSettings() {
  const [info, setInfo] = createSignal(null)
  const [ask, setAsk] = createSignal(false)
  const [model, setModel] = createSignal('base')
  const [err, setErr] = createSignal('')
  let timer = null
  const [voices, setVoices] = createSignal([])
  const loadVoices = () => { try { setVoices(globalThis.speechSynthesis?.getVoices?.() || []) } catch { setVoices([]) } }
  const ranked = () => rankVoices(voices(), lang())

  // Voz neuronal local (Piper): motor + voces que se instalan a petición
  const [tinfo, setTinfo] = createSignal(null)
  const [askVoice, setAskVoice] = createSignal('')
  const tjob = () => tinfo()?.job || {}
  const tbusy = () => ['downloading', 'verifying'].includes(tjob().status)
  async function trefresh() { try { setTinfo((await axios.get('/api/voice/tts')).data); forgetNeuralStatus() } catch (e) { setErr(errorMessage(e)) } }
  async function tinstall() {
    const id = askVoice(); setErr(''); setAskVoice('')
    try { await axios.post('/api/voice/tts/install', { voice: id, consent: true }) } catch (e) { setErr(e?.response?.data?.detail || errorMessage(e)) }
    trefresh()
  }
  const tact = async (fn) => { setErr(''); try { await fn() } catch (e) { setErr(e?.response?.data?.detail || errorMessage(e)) } trefresh() }
  const asking = () => tinfo()?.voices?.find(v => v.id === askVoice())
  const job = () => info()?.job || {}
  const busy = () => ['downloading', 'verifying'].includes(job().status)

  async function refresh() {
    try { setInfo((await axios.get('/api/voice/model')).data) } catch (e) { setErr(errorMessage(e)) }
  }
  onMount(() => { loadVoices(); try { speechSynthesis.addEventListener('voiceschanged', loadVoices) } catch { /* sin voces */ } refresh(); trefresh(); timer = setInterval(() => { if (busy()) refresh(); if (tbusy()) trefresh() }, 700) })
  onCleanup(() => { clearInterval(timer); try { speechSynthesis.removeEventListener('voiceschanged', loadVoices) } catch { /* sin voces */ } stopSpeaking() })

  async function install() {
    setErr(''); setAsk(false)
    try { await axios.post('/api/voice/model/install', { model: model(), consent: true }) }
    catch (e) { setErr(e?.response?.data?.detail || errorMessage(e)) }
    refresh()
  }
  const act = async (fn) => { setErr(''); try { await fn() } catch (e) { setErr(e?.response?.data?.detail || errorMessage(e)) } refresh() }
  const cancel = () => act(() => axios.post('/api/voice/model/cancel', {}))
  const remove = () => act(() => axios.delete('/api/voice/model'))
  const chosen = () => info()?.models?.find(m => m.id === model())

  return (
    <div>
      <div class="cfg-title">{t('vs.title')}</div>
      <div class="set-cap" style="margin:8px 0">{t('vs.read_title')}</div>
      <SettingRow title={t('vs.read_on')} desc={t('vs.read_on_desc')}>
        <Toggle checked={voiceMode()} onChange={(v) => { setVoiceMode(v); if (!v) stopSpeaking() }} />
      </SettingRow>
      <Show when={ttsAvailable()} fallback={<p class="vs-p vs-warn" role="note">{t('vs.no_tts')}</p>}>
        <SettingRow title={t('vs.voice_pick')} desc={t('vs.better_voices')}>
          <select class="vs-select" value={ttsVoice()} aria-label={t('vs.voice_pick')} onChange={(e) => setTtsVoice(e.currentTarget.value)}>
            <option value="">{t('vs.voice_auto')}</option>
            <For each={ranked()}>{(r) => (
              <option value={r.voice.voiceURI}>{r.voice.name} · {r.natural ? t('vs.voice_natural') : t('vs.voice_standard')}{r.online ? ` · ${t('vs.voice_online')}` : ''}</option>
            )}</For>
          </select>
        </SettingRow>
        <SettingRow title={t('vs.n_engine')} desc={t('vs.n_engine_desc')}>
          <select class="vs-select" value={ttsEngine()} aria-label={t('vs.n_engine')} onChange={(e) => setTtsEngine(e.currentTarget.value)}>
            <option value="auto">{t('vs.n_auto')}</option><option value="neural">{t('vs.n_neural')}</option><option value="system">{t('vs.n_system')}</option>
          </select>
        </SettingRow>
        <SettingRow title={t('vs.rate')}>
          <input type="range" min="0.6" max="1.6" step="0.05" value={ttsRate()} aria-label={t('vs.rate')} onInput={(e) => setTtsRate(Number(e.currentTarget.value))} />
          <span class="vs-rate">{Number(ttsRate()).toFixed(2)}×</span>
        </SettingRow>
        <div class="vs-row" style="margin:10px 0 0">
          <button class="btn btn-glass" onClick={() => speakAuto(t('vs.sample'), lang(), { engine: ttsEngine(), voice: ttsVoice(), rate: ttsRate() })}>{t('vs.preview')}</button>
          <button class="btn btn-glass" onClick={stopSpeaking}>{t('vs.stop')}</button>
        </div>
      </Show>

      <div class="set-cap" style="margin:24px 0 8px">{t('vs.n_title')}</div>
      <p class="vs-p">{t('vs.n_desc')}</p>
      <Show when={tinfo()}>
        <Show when={!tinfo().engine.supported}><p class="vs-p vs-warn" role="note">{t('vs.n_unsupported')}</p></Show>
        <div class="vs-state" role="status">
          <span class={'vs-dot ' + (tinfo().engine.installed ? 'ok' : 'off')} />
          <span>{tinfo().engine.installed ? t('vs.n_engine_ready') : t('vs.n_engine_missing')}</span>
        </div>
        <div class="vs-voices">
          <For each={tinfo().voices}>{(v) => (
            <div class="vs-voice" classList={{ on: v.installed }}>
              <span class="vs-voice-name">{v.name}<small>~{v.approx_mb} MB</small></span>
              <Show when={v.installed} fallback={<button class="btn btn-glass" disabled={tbusy() || !tinfo().engine.supported} onClick={() => setAskVoice(v.id)}>{t('vs.n_install')}</button>}>
                <button class="btn btn-glass" onClick={() => speakAuto(t('vs.sample'), v.lang, { engine: 'neural', neuralVoice: v.id, rate: ttsRate() })}>{t('vs.preview')}</button>
                <button class="btn btn-glass" onClick={() => tact(() => axios.delete('/api/voice/tts/voice/' + v.id))}>{t('vs.n_remove')}</button>
              </Show>
            </div>
          )}</For>
        </div>
        <Show when={tbusy()}>
          <div class="vs-bar" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow={tjob().progress || 0} aria-label={t('vs.downloading')}><i style={{ width: (tjob().progress || 0) + '%' }} /></div>
          <div class="vs-row"><span class="vs-p">{t('vs.downloading')} {tjob().item === 'engine' ? t('vs.n_engine_name') : tjob().item} {tjob().progress || 0}%</span>
            <button class="btn btn-glass" onClick={() => tact(() => axios.post('/api/voice/tts/cancel', {}))}>{t('vs.cancel')}</button></div>
        </Show>
        <Show when={tjob().status === 'error'}><p class="vs-p vs-err" role="alert">{t('vs.failed')}: {tjob().error}</p></Show>
        <Show when={tinfo().engine.installed && !tbusy()}>
          <button class="btn btn-glass" style="margin-top:8px" onClick={() => tact(() => axios.delete('/api/voice/tts'))}>{t('vs.n_remove_all')}</button>
        </Show>
        <Show when={asking()}>
          <div class="vs-consent" role="alertdialog" aria-modal="false" aria-label={t('vs.consent_title')}>
            <div class="vs-consent-t">{t('vs.consent_title')}</div>
            <ul class="vs-list">
              <Show when={!tinfo().engine.installed}><li>{t('vs.n_c_engine').replace('{mb}', String(tinfo().engine.approx_mb)).replace('{host}', tinfo().engine.host)}</li></Show>
              <li>{t('vs.n_c_voice').replace('{name}', asking().name).replace('{mb}', String(asking().approx_mb)).replace('{host}', tinfo().hf_host).replace('{license}', asking().license)}</li>
              <li>{t('vs.n_c_where').replace('{path}', tinfo().path)}</li>
              <li>{t('vs.c_privacy')}</li>
            </ul>
            <div class="vs-row" style="margin-top:12px">
              <button class="btn btn-glass" onClick={() => setAskVoice('')}>{t('vs.decline')}</button>
              <button class="btn btn-primary" onClick={tinstall}>{t('vs.accept')}</button>
            </div>
          </div>
        </Show>
      </Show>

      <div class="set-cap" style="margin:24px 0 8px">{t('vs.dictation')}</div>
      <SettingRow title={t('vs.auto_model')} desc={t('vs.auto_model_desc')}>
        <Toggle checked={voiceAutoModel()} onChange={setVoiceAutoModel} />
      </SettingRow>
      <p class="vs-p">{t('vs.why')}</p>
      <Show when={info()}>
        <div class="vs-state" role="status">
          <span class={'vs-dot ' + (info().installed && info().package ? 'ok' : 'off')} />
          <span>{info().installed && info().package ? t('vs.ready') : info().installed ? t('vs.need_pkg') : t('vs.not_installed')}</span>
        </div>
        <Show when={!info().package}><p class="vs-p vs-warn" role="note">{t('vs.pkg_missing')}</p></Show>

        <Show when={busy()}>
          <div class="vs-bar" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow={job().progress || 0} aria-label={t('vs.downloading')}>
            <i style={{ width: (job().progress || 0) + '%' }} />
          </div>
          <div class="vs-row">
            <span class="vs-p">{t('vs.downloading')} {job().progress || 0}%</span>
            <button class="btn btn-glass" onClick={cancel}>{t('vs.cancel')}</button>
          </div>
        </Show>
        <Show when={job().status === 'error'}><p class="vs-p vs-err" role="alert">{t('vs.failed')}: {job().error}</p></Show>
        <Show when={err()}><p class="vs-p vs-err" role="alert">{err()}</p></Show>

        <Show when={!busy() && !info().installed}>
          <button class="btn btn-primary" onClick={() => setAsk(true)}>{t('vs.install')}</button>
        </Show>
        <Show when={info().installed && !busy()}>
          <button class="btn btn-glass" onClick={remove}>{t('vs.remove')}</button>
        </Show>

        <Show when={ask()}>
          <div class="vs-consent" role="alertdialog" aria-modal="false" aria-label={t('vs.consent_title')}>
            <div class="vs-consent-t">{t('vs.consent_title')}</div>
            <ul class="vs-list">
              <li>{t('vs.c_what')}</li>
              <li>{t('vs.c_from').replace('{host}', info().host)}</li>
              <li>{t('vs.c_size').replace('{mb}', String(chosen()?.approx_mb || '?')).replace('{path}', info().path)}</li>
              <li>{t('vs.c_privacy')}</li>
              <Show when={!info().package}><li class="vs-warn">{t('vs.pkg_missing')}</li></Show>
            </ul>
            <div class="vs-models" role="radiogroup" aria-label={t('vs.size')}>
              <For each={info().models}>
                {(m) => (
                  <button class="snd-pack" role="radio" aria-checked={model() === m.id} onClick={() => setModel(m.id)}>
                    {m.id} · ~{m.approx_mb} MB
                  </button>
                )}
              </For>
            </div>
            <div class="vs-row" style="margin-top:12px">
              <button class="btn btn-glass" onClick={() => setAsk(false)}>{t('vs.decline')}</button>
              <button class="btn btn-primary" onClick={install}>{t('vs.accept')}</button>
            </div>
          </div>
        </Show>
      </Show>
    </div>
  )
}
