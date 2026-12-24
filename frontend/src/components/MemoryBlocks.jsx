// Ajustes → Memoria: bloques con tipo, origen, confianza y «por qué se recuerda» (P15, §11.8).
// NEW-24/19: estado declarado / hipótesis / confirmado, rechazar hipótesis y categorías que se pueden deducir.
// NEW-06: fecha del hecho (o «desconocida») separada de la de registro. NEW-22: la búsqueda dice si no pudo consultar.
import { createSignal, onMount, Show, For } from 'solid-js'
import { t } from '../stores/i18n.js'
import { PromoteButton } from './MemoryScope.jsx'

export default function MemoryBlocks() {
  const [d, setD] = createSignal(null)
  const [msg, setMsg] = createSignal('')
  const [cats, setCats] = createSignal([])
  const [q, setQ] = createSignal('')
  const [res, setRes] = createSignal(null)
  const cargar = async () => {
    try { const r = await fetch('/api/memory/blocks'); setD(r.ok ? await r.json() : null) } catch { setD(null) }
    try { const r = await fetch('/api/memory/personalization'); setCats(r.ok ? (await r.json()).categories : []) } catch { setCats([]) }
  }
  const confirmar = async (id) => { await fetch(`/api/memory/blocks/${encodeURIComponent(id)}/confirm`, { method: 'POST' }); cargar() }
  const rechazar = async (id) => { await fetch(`/api/memory/blocks/${encodeURIComponent(id)}/reject`, { method: 'POST' }); cargar() }
  const categoria = async (c, on) => {
    await fetch(`/api/memory/personalization/${encodeURIComponent(c)}`, {
      method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ enabled: on }) })
    cargar()
  }
  const buscar = async () => {
    if (!q().trim()) return setRes(null)
    try {
      const r = await fetch(`/api/memory/search?q=${encodeURIComponent(q())}&k=5`)
      setRes(await r.json())
    } catch { setRes({ status: 'unavailable', results: [] }) }
  }
  const consolidar = async () => {
    const r = await fetch('/api/memory/consolidate', { method: 'POST' })
    if (r.ok) { const j = await r.json(); setMsg(`${t('mblk.merged')}: ${j.duplicados} · ${t('mblk.contradictions')}: ${j.contradicciones} · ${t('mblk.expired')}: ${j.caducados}`) }
    cargar()
  }
  const estado = (b) => ['declared', 'inferred', 'confirmed'].includes(b.belief) ? b.belief : (b.confirmed ? 'declared' : 'inferred')
  onMount(cargar)
  return (
    <div class="settings-section" style="margin-top:18px">
      <h3>{t('mblk.title')}</h3>
      <Show when={d()} fallback={<div style="color:var(--text-3)">{t('mblk.unavailable')}</div>}>
        <div style="font-size:var(--fs-sm);color:var(--text-3)">
          {t('mblk.index_cost')}: {d().index_tokens} / {d().index_max_tokens} {t('mblk.tokens')}
          <button class="btn btn-glass" style="margin-left:10px;padding:2px 10px;font-size:var(--fs-xs)" onClick={consolidar}>{t('mblk.consolidate')}</button>
        </div>
        <Show when={msg()}><div style="font-size:var(--fs-xs);margin-top:4px">{msg()}</div></Show>
        <div style="margin-top:var(--sp-2);display:flex;gap:var(--sp-2)">
          <input class="g-input" style="flex:1" placeholder={t('mem2.search_ph')} value={q()}
                 onInput={(e) => setQ(e.currentTarget.value)} onKeyDown={(e) => e.key === 'Enter' && buscar()} />
        </div>
        <Show when={res()}>
          <div style="font-size:var(--fs-xs);margin-top:var(--sp-1)" role="status">
            <Show when={res().status !== 'found'}>{t('mem2.st.' + (['no_match', 'unavailable', 'partial', 'skipped'].includes(res().status) ? res().status : 'unavailable'))}</Show>
            <For each={res().results || []}>{(h) => <div>· {h.content}</div>}</For>
          </div>
        </Show>
        <ul style="margin-top:8px;font-size:var(--fs-sm);list-style:none;padding:0">
          <For each={d().blocks}>{(b) => (
            <li style="padding:4px 0;border-bottom:1px solid var(--border-1)">
              <span class="chip" style="font-size:var(--fs-xs)">{b.kind}</span>{' '}
              <span class="chip" style="font-size:var(--fs-xs)">{t('mem2.b.' + estado(b))}</span>{' '}
              <Show when={b.critical}><span class="chip" style="font-size:var(--fs-xs)">{t('mblk.critical')}</span>{' '}</Show>
              {b.value}
              <div style="font-size:var(--fs-xs);color:var(--text-3)">
                {t('mblk.why')}: {t('mblk.origin.' + (['user', 'ai', 'inferred', 'web', 'mcp', 'file'].includes(b.origin) ? b.origin : 'other'))}
                {b.confidence != null ? ` · ${t('mblk.confidence')} ${Math.round(b.confidence * 100)} %` : ''}
                {' · '}{(b.created || '').slice(0, 10)}
                {' · '}{b.event_date ? b.event_date.slice(0, 10) : t('mem2.event_unknown')}
                <Show when={!b.confirmed}>
                  {' · '}<button class="btn btn-glass" style="padding:0 8px;font-size:var(--fs-xs)" onClick={() => confirmar(b.id)}>{t('mblk.confirm')}</button>
                </Show>
                <Show when={String(b.scope || '').startsWith('project:')}>{' '}<PromoteButton id={b.id} onDone={cargar} /></Show>
                <Show when={estado(b) !== 'declared'}>
                  {' '}<button class="btn btn-ghost" style="font-size:var(--fs-xs)" onClick={() => rechazar(b.id)}>{t('mem2.reject')}</button>
                </Show>
              </div>
            </li>)}
          </For>
        </ul>
        <Show when={cats().length}>
          <div style="margin-top:var(--sp-3);font-size:var(--fs-sm)">{t('mem2.cats')}</div>
          <div style="display:flex;flex-wrap:wrap;gap:var(--sp-2);margin-top:var(--sp-1);font-size:var(--fs-xs)">
            <For each={cats()}>{(c) => (
              <label class="chip"><input type="checkbox" checked={c.enabled} onChange={(e) => categoria(c.category, e.currentTarget.checked)} /> {c.category}</label>
            )}</For>
          </div>
        </Show>
      </Show>
    </div>
  )
}
