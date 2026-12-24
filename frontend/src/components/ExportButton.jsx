import ItemMenu from './ItemMenu.jsx'
import { toast } from './Toaster.jsx'
import { lang } from '../stores/i18n.js'
/**
 * ExportButton.jsx — Exportar conversación en múltiples formatos.
 * Formatos: Markdown, JSON, texto plano.
 */
import { createSignal, Show } from 'solid-js'
import { chatState } from '../stores/chat.js'
import { t } from '../stores/i18n.js'
import { saveTextFile } from '../services/download.js'

function toMarkdown(messages) {
  const lines = ['# Andromeda', `*${t('ui13.exported')}: ${new Date().toLocaleString(lang())}*`, '']
  for (const m of messages) {
    if (m.streaming) continue
    const role = m.role === 'user' ? '**'+t('ui13.user')+'**' : '**Andromeda**'
    const time = new Date(m.timestamp).toLocaleTimeString(lang(), {hour:'2-digit',minute:'2-digit'})
    lines.push(`### ${role} — ${time}`)
    lines.push(m.content || '')
    if (m.metadata?.strategy_used) lines.push(`*${t('ui13.strategy')}: ${m.metadata.strategy_used} · ${Math.round(m.metadata.latency_ms || 0)}ms*`)
    lines.push('')
  }
  return lines.join('\n')
}

function toPlainText(messages) {
  return messages
    .filter(m => !m.streaming)
    .map(m => `[${m.role === 'user' ? t('ui13.user') : 'Andromeda'}] ${m.content}`)
    .join('\n\n')
}

// La descarga por blob deja la ventana de escritorio navegando al contenido
// (pantalla de texto plano sin vuelta atrás). saveTextFile lo escribe en disco.

export default function ExportButton(props) {
  const [open, setOpen] = createSignal(false)
  const messages = () => chatState.messages.filter(m => !m.streaming && m.content)
  const disabled = () => messages().length === 0

  const ts = () => new Date().toISOString().slice(0,10)

  let anchor, compact
  async function exportAs(format) {
    const msgs = messages()
    let content, filename, mime
    if (format === 'md') {
      content = toMarkdown(msgs); filename = `andromeda-chat-${ts()}.md`; mime = 'text/markdown'
    } else if (format === 'json') {
      content = JSON.stringify({ exported: new Date().toISOString(), messages: msgs }, null, 2)
      filename = `andromeda-chat-${ts()}.json`; mime = 'application/json'
    } else {
      content = toPlainText(msgs); filename = `andromeda-chat-${ts()}.txt`; mime = 'text/plain'
    }
    setOpen(false)
    try {
      const r = await saveTextFile(filename, content, mime)
      if (r.ok) toast.success(t('mb.saved_to_downloads'))
      else toast.error(t('mb.save_error'))
    } catch { toast.error(t('mb.save_error')) }
  }

  const formats = () => [{id:'md',label:'Markdown (.md)'},{id:'json',label:'JSON (.json)'},{id:'txt',label:t('ui13.plain')+' (.txt)'}]
  const available = () => chatState.messages.length && !chatState.isStreaming
  return <>
    <button class="ui-icon-btn overflow13" ref={compact} aria-label={t('chat.more')}
      aria-haspopup="menu" aria-expanded={open()==='more'} onClick={()=>setOpen('more')}>•••</button>
    <Show when={available()}>
    <button class="ui-icon-btn export-conv" ref={anchor} aria-label={t('exp.export_conv')}
      aria-haspopup="menu" aria-expanded={open()===true} disabled={disabled()} onClick={()=>setOpen(v=>!v)}>
      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true">
        <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4M7 10l5 5 5-5M12 15V3"/>
      </svg>
    </button>
    </Show>
    <Show when={open()==='more'}>
      <ItemMenu anchor={compact} kind="more" placement="top-end" label={t('chat.more')}
        items={[{id:'library',label:t('chat.m_prompts')},...(available()?[{id:'export',label:t('exp.export_conv'),sub:formats(),disabled:disabled()}]:[])]}
        onClose={()=>setOpen(false)} onPick={(id,fmt)=>{compact.focus();if(id==='library')props.library();else if(fmt)exportAs(fmt)}}/>
    </Show>
    <Show when={open()===true && available()}>
      <ItemMenu anchor={anchor} kind="export" placement="top-end" label={t('exp.export_conv')}
        items={formats()}
        onClose={()=>setOpen(false)} onPick={fmt=>{ anchor.focus(); exportAs(fmt) }}/>
    </Show>
  </>
}
