// Ajustes → Modelos: «¿Por qué este modelo?» (P25/P34) y «Por qué cambié de nivel» (P35).
import { createSignal, onMount, Show, For } from 'solid-js'
import { t } from '../stores/i18n.js'

export default function RoutingExplain() {
  const [q, setQ] = createSignal('')
  const [r, setR] = createSignal(null)
  const [fb, setFb] = createSignal(null)
  const explicar = async () => {
    if (!q().trim()) return
    const res = await fetch('/api/routing/explain?q=' + encodeURIComponent(q()))
    setR(res.ok ? await res.json() : null)
  }
  const cargarFb = async () => { try { setFb(await (await fetch('/api/routing/feedback')).json()) } catch { /* sin datos */ } }
  const borrar = async () => { await fetch('/api/routing/feedback', { method: 'DELETE' }); cargarFb() }
  onMount(cargarFb)
  return (
    <div class="settings-section" style="margin-top:18px">
      <h3>{t('route.title')}</h3>
      <div style="display:flex;gap:8px">
        <input class="input" style="flex:1" value={q()} placeholder={t('route.placeholder')}
               onInput={(e) => setQ(e.currentTarget.value)} onKeyDown={(e) => e.key === 'Enter' && explicar()} />
        <button class="btn btn-primary" onClick={explicar}>{t('route.explain')}</button>
      </div>
      <Show when={r()}>
        <div style="margin-top:10px;font-size:var(--fs-sm)">
          <div><b>{t('route.level')}:</b> {r().level} · {r().score}</div>
          <div style="color:var(--text-3)">{r().reason}</div>
          <Show when={r().recipe}><div>{t('route.recipe')}: {r().recipe.name}</div></Show>
          <Show when={r().routes_matched?.length}><div>{t('route.routes')}: {r().routes_matched.join(', ')}</div></Show>
          <Show when={r().warnings?.length}><ul style="color:var(--amber,#fbbf24)"><For each={r().warnings}>{(w) => <li>{w}</li>}</For></ul></Show>
          <Show when={!r().v2_activo}><div style="color:var(--text-3);font-size:var(--fs-xs)">{t('route.v1')}</div></Show>
        </div>
      </Show>
      <Show when={fb()}>
        <div style="margin-top:14px;font-size:var(--fs-sm)">
          <b>{t('route.learning')}</b> · {fb().events} {t('route.events')} · {fb().overrides} {t('route.overrides')}
          <button class="btn btn-glass" style="margin-left:10px;padding:2px 10px;font-size:var(--fs-xs)" onClick={borrar}>{t('route.clear')}</button>
        </div>
      </Show>
    </div>
  )
}
