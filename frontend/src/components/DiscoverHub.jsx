/**
 * DiscoverHub.jsx — UX-004: «Descubrir» de Personalizar.
 * Inicio: Para ti (6) · Nuevas (6 + Ver todo) · Destacadas (6 + Ver todo; sin cifras de instalaciones) · categorías.
 * «Ver todo» y cada categoría abren una página propia (ruta profunda en el hash) con «← Skills», búsqueda, orden y páginas.
 * Los datos vienen de /api/customize/discover y /api/customize/list; «Para ti» usa los últimos mensajes locales y nunca en
 * incógnito.
 */
import { createSignal, createResource, createMemo, For, Show, onMount, onCleanup } from 'solid-js'
import axios from 'axios'
import { t } from '../stores/i18n.js'
import { chatState } from '../stores/chat.js'
import Icon from './Icon.jsx'
import { StateLoading, StateEmpty, StateError } from './State.jsx'
import { recentContext, parseRoute, formatRoute, sectionKey, listParams } from '../services/discover.js'
import { CatalogReview, isoLabel } from './MCPPanel.jsx'

const incognito = () => typeof document !== 'undefined' && document.body.classList.contains('incognito')

function Tile(props) {
  const it = () => props.item
  return (
    <div class="cust-card disc-card" tabindex="0" role="button" onClick={() => props.onOpen(it())}
      onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); props.onOpen(it()) } }}>
      <span class="cust-ico" aria-hidden="true">{props.icon}</span>
      <div class="cust-body">
        <div class="cust-name">{it().name}</div>
        <div class="cust-desc disc-2l">{it().description}</div>
        <div class="cust-meta">{[it().origin, props.catLabel(it().category)].filter(Boolean).join(' · ')}</div>
      </div>
      <button class={`cust-act${it().installed ? ' on' : ''}`} disabled={it().installed}
        aria-label={it().installed ? t('ux.discover.added') : t('ux.discover.add')} title={it().installed ? t('ux.discover.added') : t('ux.discover.add')}
        onClick={(e) => { e.stopPropagation(); if (!it().installed) props.onAdd(it()) }}><Icon name={it().installed ? 'check' : 'plus'} size={14} /></button>
    </div>
  )
}

export default function DiscoverHub(props) {
  const kind = () => props.kind || 'skills'
  const inicial = parseRoute(typeof location !== 'undefined' ? location.hash : '')
  const [view, setView] = createSignal(inicial && inicial.kind === kind() ? inicial.view : { type: 'home' })
  const [q, setQ] = createSignal('')
  const [sort, setSort] = createSignal('name')
  const [page, setPage] = createSignal(1)
  const ctx = () => recentContext(chatState.messages, { incognito: incognito() })

  const go = (v) => {
    setView(v); setPage(1); setQ('')
    try { history.replaceState(null, '', formatRoute(kind(), v)) } catch { /* sin history (tests) */ }
  }
  const onHash = () => { const r = parseRoute(location.hash); if (r && r.kind === kind()) setView(r.view) }
  onMount(() => window.addEventListener('hashchange', onHash))
  onCleanup(() => window.removeEventListener('hashchange', onHash))

  const [home, { refetch }] = createResource(() => view().type === 'home' && kind(), async (k) =>
    (await axios.get('/api/customize/discover', { params: { kind: k, context: incognito() ? '' : ctx(), incognito: incognito() } })).data)
  const [list] = createResource(() => view().type !== 'home' && { kind: kind(), view: view(), q: q(), sort: sort(), page: page() },
    async (p) => (await axios.get('/api/customize/list', { params: listParams({ ...p, context: ctx(), incognito: incognito() }) })).data)

  const labels = createMemo(() => Object.fromEntries(((home() || {}).categories || []).map(c => [c.slug, c.label])))
  const catLabel = (slug) => labels()[slug] || (list() || {}).category_label || slug
  const title = () => view().type === 'section' ? t(sectionKey(view().id, (home() || {}).popular_label || 'featured'))
    : (list() || {}).category_label || view().id

  const Section = (sp) => (
    <Show when={(sp.items || []).length}>
      <div class="cust-sec disc-head">
        <span>{t(sectionKey(sp.id, (home() || {}).popular_label))}</span>
        <Show when={sp.id !== 'for-you'}>
          <button class="cust-clear" onClick={() => go({ type: 'section', id: sp.id })}>{t('ux.discover.see_all')} →</button>
        </Show>
      </div>
      <div class="cust-grid disc-grid">
        <For each={sp.items.slice(0, 6)}>{(it) => <Tile item={it} icon={props.icon} catLabel={catLabel} onOpen={props.onOpen} onAdd={props.onAdd} />}</For>
      </div>
    </Show>
  )

  return (
    <div class="disc" data-kind={kind()}>
      <Show when={view().type === 'home'} fallback={
        <div class="disc-page">
          <div class="disc-bar">
            <button class="cust-clear" onClick={() => go({ type: 'home' })}>← {kind() === 'plugins' ? t('cust.tab_plugins') : t('ux.discover.skills')}</button>
            <h3 class="disc-title">{title()}</h3>
          </div>
          <div class="disc-tools">
            <input class="cust-search" type="search" value={q()} placeholder={t('ux.discover.search')} aria-label={t('ux.discover.search')}
              onInput={(e) => { setQ(e.currentTarget.value); setPage(1) }} />
            <select aria-label={t('ux.discover.sort')} value={sort()} onChange={(e) => { setSort(e.currentTarget.value); setPage(1) }}>
              <option value="name">{t('ux.discover.sort_name')}</option>
              <option value="new">{t('ux.discover.sort_new')}</option>
            </select>
          </div>
          <Show when={!list.loading} fallback={<StateLoading />}>
            <Show when={!list.error} fallback={<StateError title={t('ux.discover.error')} />}>
              <Show when={((list() || {}).items || []).length} fallback={<StateEmpty title={t('ux.discover.empty')} />}>
                <div class="disc-rows" role="list">
                  <For each={list().items}>{(it) => (
                    <div class="disc-row" role="listitem">
                      <button class="disc-row-main" onClick={() => props.onOpen(it)}>
                        <span class="cust-name">{it.name}</span>
                        <span class="cust-meta">{[catLabel(it.category), it.origin].filter(Boolean).join(' · ')}</span>
                      </button>
                      <button class="cust-add" disabled={it.installed} onClick={() => props.onAdd(it)}>
                        {it.installed ? t('ux.discover.added') : t('ux.discover.add')}</button>
                    </div>
                  )}</For>
                </div>
                <Show when={list().pages > 1}>
                  <div class="disc-pages">
                    <button disabled={page() <= 1} onClick={() => setPage(page() - 1)} aria-label={t('ux.discover.prev')}>‹</button>
                    <span>{list().page} / {list().pages}</span>
                    <button disabled={page() >= list().pages} onClick={() => setPage(page() + 1)} aria-label={t('ux.discover.next')}>›</button>
                  </div>
                </Show>
              </Show>
            </Show>
          </Show>
        </div>
      }>
        <Show when={!home.loading} fallback={<StateLoading />}>
          <Show when={!home.error} fallback={<StateError title={t('ux.discover.error')} action={{ label: t('ux.discover.retry'), onClick: refetch }} />}>
            <Section id="for-you" items={(home() || {}).for_you} />
            <Section id="new" items={(home() || {}).new} />
            <Section id="popular" items={(home() || {}).popular} />
            <Show when={((home() || {}).categories || []).length}>
              <div class="cust-sec">{t('ux.discover.categories')}</div>
              <div class="cat-grid">
                <For each={home().categories}>{(c) => (
                  <button class="cat-tile" onClick={() => go({ type: 'category', id: c.slug })}>
                    <span class="cat-name">{c.label}</span><span class="cat-n">{c.count}</span>
                  </button>
                )}</For>
              </div>
            </Show>
          </Show>
        </Show>
      </Show>
    </div>
  )
}


/* ── NEW-64: búsqueda unificada (skills, plugins y servidores MCP; instalados primero y disponibles aparte) ───────────
 * Datos: GET /api/customize/search (índice LOCAL: ver un resultado no descarga nada). Las descripciones de terceros se
 * muestran como texto no verificado y no influyen en el orden. Instalar: MCP → ficha de revisión del catálogo (NEW-61);
 * plugin → flujo de instalación con revisión de plugins (props.onInstallPlugin). */
export const UNIFIED_TYPES = ['', 'skill', 'plugin', 'mcp']
export const UNIFIED_PERMS = ['', 'network:none', 'network:allowlist', 'network:open', 'keys', 'tools']
export const UNIFIED_ORIGINS = ['', 'builtin', 'user', 'plugin', 'marketplace', 'local', 'catalog', 'importado']

export function UnifiedSearch(props) {
  const [type, setType] = createSignal('')
  const [perm, setPerm] = createSignal('')
  const [origin, setOrigin] = createSignal('')
  const [review, setReview] = createSignal(null)
  const [res, { refetch }] = createResource(() => ({ q: props.q || '', type: type(), perm: perm(), origin: origin() }),
    async (p) => (await axios.get('/api/customize/search', { params: p })).data)
  // Etiquetas: se reutilizan claves existentes; las procedencias técnicas sin traducción (marketplace, local, importado) se
  // muestran tal cual, porque son identificadores que también aparecen en la ficha.
  const typeLabel = (x) => ({ '': t('art.f_all'), skill: t('cust.tab_skills'), plugin: t('cust.tab_plugins'), mcp: 'MCP' })[x] || x
  const permLabel = (x) => !x ? t('code.permission') : x === 'network:none' ? t('iso.p_sin_red') : x.startsWith('network:') ? t(`cat.net_${x.slice(8)}`)
    : x === 'keys' ? t('cat.keys') : t('side.tools')
  const originLabel = (x) => ({ '': t('ag.card_source'), builtin: t('cust.by_andromeda'), user: t('cust.by_you'),
    plugin: t('cust.tab_plugins'), catalog: t('cat.title') })[x] || x
  const meta = (it) => [typeLabel(it.type), it.origin, it.version,
    it.permissions && it.permissions.isolation ? isoLabel(it.permissions.isolation === 'nativo' ? '' : it.permissions.isolation) : '',
    it.signature && it.signature !== 'unknown' ? it.signature : ''].filter(Boolean).join(' · ')
  const open = (it) => {
    if (it.type === 'mcp' && !it.installed && it.install) { setReview({ source: it.install.source, id: it.install.id }); return }
    props.onOpen && props.onOpen(it)
  }
  const Row = (rp) => (
    <div class="disc-row" role="listitem">
      <button class="disc-row-main" onClick={() => open(rp.it)}>
        <span class="cust-name">{rp.it.name}</span>
        <span class="cust-meta">{meta(rp.it)}</span>
        <Show when={rp.it.description}><span class="cust-desc disc-2l" title={t('cat.untrusted')}>{rp.it.description}</span></Show>
        <Show when={(rp.it.lookalike_of || []).length}><span class="mcp-badge mcp-badge-risk">{t('cat.lookalike')}: {rp.it.lookalike_of.join(', ')}</span></Show>
      </button>
      <Show when={!rp.it.installed}>
        <button class="cust-add" onClick={() => rp.it.type === 'plugin' ? props.onInstallPlugin && props.onInstallPlugin(rp.it) : open(rp.it)}>{t('sec.review')}</button>
      </Show>
    </div>
  )
  const Filter = (fp) => (
    <select aria-label={fp.label} value={fp.value()} onChange={(e) => fp.set(e.currentTarget.value)}>
      <For each={fp.options}>{(o) => <option value={o}>{fp.text(o)}</option>}</For>
    </select>
  )
  return (
    <div class="disc unified-search" data-testid="unified-search">
      <div class="disc-tools">
        <div class="cust-chips" role="group" aria-label={t('imp.col_kind')}>
          <For each={UNIFIED_TYPES}>{(x) => (
            <button class={`cust-chip${type() === x ? ' on' : ''}`} aria-pressed={type() === x} onClick={() => setType(x)}>{typeLabel(x)}</button>
          )}</For>
        </div>
        <Filter label={t('code.permission')} value={perm} set={setPerm} options={UNIFIED_PERMS} text={permLabel} />
        <Filter label={t('ag.card_source')} value={origin} set={setOrigin} options={UNIFIED_ORIGINS} text={originLabel} />
      </div>
      <Show when={review()}>
        <CatalogReview source={review().source} id={review().id} onClose={() => setReview(null)}
          onInstalled={() => { setReview(null); refetch(); props.onChanged && props.onChanged() }} />
      </Show>
      <Show when={!res.loading} fallback={<StateLoading />}>
        <Show when={!res.error} fallback={<StateError title={t('ux.discover.error')} />}>
          <div class="cust-sec">{t('emb.f_installed')} <span class="cust-count">{((res() || {}).installed || []).length}</span></div>
          <Show when={((res() || {}).installed || []).length} fallback={<StateEmpty title={t('cust.empty_search')} />}>
            <div class="disc-rows" role="list"><For each={res().installed}>{(it) => <Row it={it} />}</For></div>
          </Show>
          <div class="cust-sec">{t('cat.available')} <span class="cust-count">{((res() || {}).available || []).length}</span></div>
          <div class="cust-meta">{t('cat.hint')}</div>
          <Show when={((res() || {}).available || []).length} fallback={<StateEmpty title={t('cust.empty_search')} />}>
            <div class="disc-rows" role="list"><For each={res().available}>{(it) => <Row it={it} />}</For></div>
          </Show>
        </Show>
      </Show>
    </div>
  )
}
