/**
 * CreatePanel.jsx — «Crear a partir de esto»: un resumen para escuchar, una pieza interactiva o lo que hay en la foto de un boceto. Lo abierto no
 * cambia: el resumen se guarda con el archivo y lo demás se abre como archivo nuevo. props: a, files() (los adjuntos de la petición), close().
 */
import { createEffect, createResource, createSignal, For, on, onCleanup, Show } from 'solid-js'
import { t, lang } from '../../stores/i18n.js'
import { forcedModel } from '../../stores/activeModel.js'
import { toast } from '../../components/Toaster.jsx'
import { rankVoices, registerEngine, stopSpeaking, ttsAvailable } from '../../services/voice.js'
import { ta } from '../shared/art2Text.js'
import { IconBtn } from '../shared/parts.jsx'
import Icon from '../../components/Icon.jsx'
import { call, at, imageFile, IMAGE_TYPES } from './studio.js'
import { castVoices, clock, MINUTES, panelError, panelNotes, phaseText, PIECES, requestPanel, SKETCHES, turnAt } from './panel.js'
import './studio.css'

const readFile = (f) => new Promise((ok, no) => { const r = new FileReader(); r.onload = () => ok(r.result); r.onerror = () => no(r.error); r.readAsDataURL(f) })

// Un solo registro para «parar la voz», aunque el panel se abra muchas veces.
let onStop = null
registerEngine(() => onStop?.(), () => false)

/** El resumen: su audio (o el guion leído por el navegador) y el texto, que sigue lo que suena. */
function Listen(p) {
  const b = () => p.b
  const [url, setUrl] = createSignal('')
  const [now, setNow] = createSignal(-1)
  const [reading, setReading] = createSignal(false)
  let audio, list, live = 0
  const free = () => { if (url()) URL.revokeObjectURL(url()) }
  // Se trae entero: el visor de macOS no reproduce un audio servido sin trozos.
  createEffect(on(() => b(), async (x) => {
    free(); setUrl(''); setNow(-1)
    if (!x.audio) return
    const r = await fetch(`/api/studio${at(p.aid, '/briefing/audio')}`)
    if (r.ok) setUrl(URL.createObjectURL(await r.blob()))
  }))
  const quiet = () => { live++; setReading(false); setNow(-1) }
  onStop = quiet
  onCleanup(() => { if (reading()) stopSpeaking(); if (onStop === quiet) onStop = null; free() })
  const readAloud = () => {
    if (reading()) { stopSpeaking(); return }
    stopSpeaking()
    const cast = castVoices(rankVoices(speechSynthesis.getVoices?.() || [], b().lang)), me = ++live
    if (!cast) { p.onErr(ta('st.pn_note_no_voice')); return }
    setReading(true)
    const next = (i) => {
      if (me !== live) return
      if (i >= b().turns.length) { quiet(); return }
      const x = b().turns[i], u = new SpeechSynthesisUtterance(x.text), c = cast[x.who]
      u.voice = c.voice; u.lang = c.voice.lang || b().lang; u.pitch = c.pitch
      u.onend = () => next(i + 1); u.onerror = () => { if (me === live) quiet() }
      setNow(i); speechSynthesis.speak(u)
    }
    next(0)
  }
  createEffect(on(now, (i) => { if (i >= 0) list?.children[i]?.scrollIntoView({ block: 'nearest', behavior: 'smooth' }) }, { defer: true }))
  const jump = (i) => { if (audio && url()) { audio.currentTime = b().starts[i]; audio.play() } }
  return (
    <div class="pn-listen" data-testid="briefing">
      <b>{b().title}</b>
      <Show when={url()}><audio ref={audio} controls src={url()} aria-label={b().title} onTimeUpdate={(e) => setNow(turnAt(b().starts, e.currentTarget.currentTime))} /></Show>
      <span class="ax-links">
        <Show when={!b().audio && ttsAvailable()}><button type="button" class="ax-btn main" onClick={readAloud}><Icon name={reading() ? 'stop' : 'play'} size={14} />{ta(reading() ? 'st.pn_stop' : 'st.pn_read')}</button></Show>
        <Show when={url()}><a class="ax-btn" href={url()} download={`${b().title}.wav`}><Icon name="download" size={14} />{ta('st.pn_download')}</a></Show>
        <IconBtn icon="trash" label={ta('st.pn_forget')} onClick={p.onForget} />
      </span>
      <Show when={b().stale}><p class="ax-note">{ta('st.pn_stale')}</p></Show>
      <details class="st-guide"><summary>{ta('st.pn_script')}<Show when={b().seconds}> · {clock(b().seconds)}</Show></summary>
        <ol class="pn-turns" ref={list}><For each={b().turns}>{(x, i) => (
          <li classList={{ b: x.who === 'B', on: now() === i() }}><button type="button" disabled={!url()} onClick={() => jump(i())}>{x.text}</button></li>)}</For></ol>
      </details>
    </div>
  )
}

export default function CreatePanel(p) {
  const [info, { mutate }] = createResource(() => p.a.id, (id) => call(at(id, `/panel?lang=${lang()}`)))
  const [step, setStep] = createSignal(null)
  const [doing, setDoing] = createSignal('')
  const [err, setErr] = createSignal('')
  const [notes, setNotes] = createSignal([])
  const [focus, setFocus] = createSignal('')
  const [minutes, setMinutes] = createSignal(3)
  const [target, setTarget] = createSignal('auto')
  const [over, setOver] = createSignal(false)
  let file, ctrl
  onCleanup(() => ctrl?.abort())
  const go = async (what, body) => {
    if (doing()) return
    ctrl = new AbortController(); setDoing(what); setErr(''); setNotes([]); setStep(null)
    try {
      const files = p.files().map(({ name, text, data }) => ({ name, text, data }))
      const ev = await requestPanel(p.a.id, { focus: focus().trim(), lang: lang(), model: forcedModel() || '', files, ...body }, { signal: ctrl.signal, onEvent: (e) => e.type === 'phase' && setStep(e) })
      if (ev.type === 'error') { setErr(panelError(ev, ta)); return }
      const said = panelNotes(ev.notes, ta)
      if (ev.briefing) { mutate({ ...info(), briefing: ev.briefing }); setNotes(said); return }
      toast.success([ev.artifact.title, ...said].join(' · '))
      window.dispatchEvent(new CustomEvent('andromeda:art-open', { detail: { id: ev.artifact.id } }))
    } catch (e) { if (e.name !== 'AbortError') setErr(String(e.message || e)) } finally { setDoing(''); setStep(null) }
  }
  const sketch = async (f) => { if (!f) { setErr(ta('st.clone_type')); return } go('sketch', { action: 'sketch', target: target(), image: await readFile(f) }) }
  const forget = async () => { try { await call(at(p.a.id, '/briefing'), null, { method: 'DELETE' }); mutate({ ...info(), briefing: null }) } catch (e) { setErr(String(e.message || e)) } }
  const Working = () => <p class="pn-step" role="status"><i class="pn-dot" />{phaseText(step(), ta)}<button type="button" class="ax-btn" onClick={() => ctrl?.abort()}>{ta('st.pn_cancel')}</button></p>
  return (
    <aside class="st-side" aria-label={ta('st.pn')} data-testid="create-panel" onKeyDown={(e) => { if (e.key === 'Escape') { e.stopPropagation(); p.close() } }}
      onPaste={(e) => { const f = imageFile(e.clipboardData?.files); if (f && info()?.vision) { e.preventDefault(); sketch(f) } }}>
      <header><h3>{ta('st.pn')}</h3><IconBtn icon="close" label={t('uic.close')} onClick={p.close} /></header>
      <Show when={err()}><p class="ax-note warn" role="alert">{err()}</p></Show>
      <div class="st-body" aria-busy={!!doing()}>
        <textarea class="st-in" rows="2" value={focus()} onInput={(e) => setFocus(e.currentTarget.value)} maxLength="2000" placeholder={ta('st.pn_focus')} aria-label={ta('st.pn_focus')} />
        <h4>{ta('st.pn_audio')}</h4>
        <Show when={info()?.briefing}>{(b) => <Listen b={b()} aid={p.a.id} onForget={forget} onErr={setErr} />}</Show>
        <For each={notes()}>{(n) => <p class="ax-note" role="status">{n}</p>}</For>
        <span class="ax-links">
          <button type="button" class="ax-btn" disabled={!!doing()} onClick={() => go('audio', { action: 'audio', minutes: minutes() })} data-testid="panel-audio"><Icon name="headphones" size={14} />{ta(info()?.briefing ? 'st.pn_audio_again' : 'st.pn_audio_make')}</button>
          <select class="st-in" aria-label={ta('st.pn_minutes')} value={minutes()} onChange={(e) => setMinutes(Number(e.currentTarget.value))}><For each={MINUTES}>{(m) => <option value={m}>{m} min</option>}</For></select>
        </span>
        <Show when={doing() === 'audio'}><Working /></Show>
        <h4>{ta('st.pn_piece')}</h4>
        <div class="pn-pieces"><For each={PIECES}>{([k, ic]) => <button type="button" class="pn-card" classList={{ on: doing() === k }} disabled={!!doing()} onClick={() => go(k, { action: 'interactive', kind: k })} data-testid={`panel-${k}`}><Icon name={ic} size={18} /><span>{ta(`st.pn_${k}`)}</span></button>}</For></div>
        <Show when={PIECES.some(([k]) => k === doing())}><Working /></Show>
        <h4>{ta('st.pn_sketch')}</h4>
        <Show when={info() && !info().vision} fallback={<>
          <button type="button" class="st-drop" classList={{ over: over() }} disabled={!!doing()} onClick={() => file.click()} data-testid="panel-sketch"
            onDragOver={(e) => { e.preventDefault(); setOver(true) }} onDragLeave={() => setOver(false)} onDrop={(e) => { e.preventDefault(); setOver(false); sketch(imageFile(e.dataTransfer?.files)) }}>
            <Icon name="pencil" size={18} /><b>{ta('st.pn_sketch_drop')}</b></button>
          <select class="st-in" aria-label={ta('st.pn_target')} value={target()} onChange={(e) => setTarget(e.currentTarget.value)}><For each={SKETCHES}>{(k) => <option value={k}>{ta(`st.pn_to_${k}`)}</option>}</For></select></>}>
          <p class="ax-note">{ta('st.pn_err_no_vision')}</p></Show>
        <Show when={doing() === 'sketch'}><Working /></Show>
        <input ref={file} type="file" hidden accept={IMAGE_TYPES.join(',')} onChange={(e) => { const f = imageFile(e.currentTarget.files); e.currentTarget.value = ''; if (f) sketch(f) }} />
      </div>
    </aside>
  )
}
