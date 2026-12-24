/** Thumb.jsx — miniatura de una muestra a partir de su contenido real (documento, hoja, datos, pizarra y página). */
import { For, Show, Switch, Match } from 'solid-js'

const plain = (s) => String(s ?? '').replace(/[*_`#>]/g, '').slice(0, 90)

function Doc(p) {
  return <span class="th-doc"><For each={(p.c.blocks || []).slice(0, 9)}>{(b) => (
    <Switch fallback={<i>{plain(b.text)}</i>}>
      <Match when={b.type === 'heading'}><b data-l={b.level}>{plain(b.text)}</b></Match>
      <Match when={b.type === 'table'}><span class="th-rows"><For each={(b.rows || []).slice(0, 4)}>{() => <span />}</For></span></Match>
      <Match when={b.type === 'list'}><For each={(b.items || []).slice(0, 3)}>{(x) => <i>· {plain(x?.text ?? x)}</i>}</For></Match>
    </Switch>)}</For></span>
}
function Sheet(p) {
  const s = () => (p.c.sheets || [p.c])[0]
  const show = (v) => (typeof v === 'string' && v.startsWith('=') ? 'ƒ' : v)
  return <span class="th-sheet"><For each={s().rows.slice(0, 7)}>{(r) => <span><For each={r.slice(0, 4)}>{(v) => <i>{show(v)}</i>}</For></span>}</For></span>
}
const BARS = [34, 22, 44, 30, 52]
function Data(p) {
  return <span class="th-data"><For each={(p.c.widgets || []).slice(0, 4)}>{(w) => (
    <span data-kind={w.kind}><small>{w.title}</small>
      <Switch fallback={<svg viewBox="0 0 80 40"><For each={[6, 16, 26, 36]}>{(y) => <path d={`M2 ${y}H78`} stroke="currentColor" opacity=".35" />}</For></svg>}>
        <Match when={w.kind === 'stat'}><b>{w.id === 'w1' ? '1.248' : '184'}</b></Match>
        <Match when={w.kind === 'bar'}><svg viewBox="0 0 80 40"><For each={BARS}>{(h, i) => <rect x={4 + i() * 15} y={40 - h * 0.72} width="10" height={h * 0.72} rx="2" fill="var(--env-accent)" />}</For></svg></Match>
        <Match when={w.kind === 'line'}><svg viewBox="0 0 80 40"><path d="M3 32 18 26 34 29 50 15 64 18 77 6" fill="none" stroke="var(--env-accent)" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" /></svg></Match>
        <Match when={w.kind === 'pie'}><svg viewBox="0 0 80 40"><circle cx="40" cy="20" r="13" fill="none" stroke="currentColor" opacity=".3" stroke-width="9" /><circle cx="40" cy="20" r="13" fill="none" stroke="var(--env-accent)" stroke-width="9" stroke-dasharray="48 82" transform="rotate(-90 40 20)" /></svg></Match>
      </Switch></span>)}</For></span>
}
function Board(p) {
  const n = () => p.c.nodes || []
  const by = (id) => n().find((x) => x.id === id)
  const box = () => {
    const x0 = Math.min(...n().map((a) => a.x)), y0 = Math.min(...n().map((a) => a.y))
    return `${x0 - 30} ${y0 - 30} ${Math.max(...n().map((a) => a.x + a.w)) - x0 + 60} ${Math.max(...n().map((a) => a.y + a.h)) - y0 + 60}`
  }
  const mid = (a) => [a.x + a.w / 2, a.y + a.h / 2]
  return <svg class="th-board" viewBox={box()} preserveAspectRatio="xMidYMid meet">
    <For each={p.c.edges || []}>{(e) => { const [x1, y1] = mid(by(e.from)), [x2, y2] = mid(by(e.to)); return <path d={`M${x1} ${y1}L${x2} ${y2}`} stroke="currentColor" stroke-width="5" opacity=".45" /> }}</For>
    <For each={n()}>{(a) => (a.shape === 'diamond'
      ? <path d={`M${a.x + a.w / 2} ${a.y}l${a.w / 2} ${a.h / 2}-${a.w / 2} ${a.h / 2}-${a.w / 2}-${a.h / 2}z`} fill={a.color} />
      : <rect x={a.x} y={a.y} width={a.w} height={a.h} rx={a.shape === 'ellipse' ? a.h / 2 : 12} fill={a.color || '#fff3bf'} />)}</For>
  </svg>
}
function Page(p) {
  const doc = new DOMParser().parseFromString(p.c.html || '', 'text/html')           // solo se lee el texto: no se ejecuta ni se inserta
  const take = (q, n) => [...doc.querySelectorAll(q)].slice(0, n).map((x) => x.textContent.trim()).filter(Boolean)
  return <span class="th-page"><span class="th-dots"><i /><i /><i /></span><b>{take('h1', 1)[0]}</b>
    <Show when={doc.querySelector('[role=timer]')}><strong>{take('[role=timer]', 1)[0]}</strong></Show>
    <For each={take('main > p, label', 3)}>{(x) => <em classList={{ field: !!doc.querySelector('label') }}>{x}</em>}</For>
    <span class="th-cards"><For each={take('h2', 3)}>{(x) => <i>{x}</i>}</For></span>
    <Show when={take('.b, button', 1)[0]}>{(x) => <u>{x()}</u>}</Show></span>
}
const BY = { docs: Doc, sheet: Sheet, data: Data, whiteboard: Board, page: Page }
export default function Thumb(p) { const C = BY[p.type]; return C ? <C c={p.content} /> : null }
