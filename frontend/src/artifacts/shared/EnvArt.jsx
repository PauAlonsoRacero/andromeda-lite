/** EnvArt.jsx — ilustración de línea de cada entorno: la misma mano para todos (trazo fino, un solo acento). */
import { Dynamic } from 'solid-js/web'

const L = { fill: 'none', stroke: 'currentColor', 'stroke-width': 1.5, 'stroke-linecap': 'round', 'stroke-linejoin': 'round' }
const A = { fill: 'var(--env-accent)', stroke: 'none' }
const ART = {
  docs: () => <><path {...L} d="M44 14h44l18 18v66H44z" /><path {...L} d="M88 14v18h18M56 48h36M56 60h38M56 72h24" /><rect {...A} x="56" y="32" width="20" height="5" rx="2.5" /></>,
  slides: () => <><rect {...L} x="40" y="16" width="78" height="48" rx="5" opacity=".45" /><rect {...L} x="28" y="34" width="86" height="54" rx="5" style={{ fill: 'var(--env-paper)' }} /><path {...L} d="M42 66h34M42 75h22" /><rect {...A} x="42" y="48" width="42" height="7" rx="3.5" /></>,
  sheet: () => <><rect {...L} x="30" y="18" width="90" height="76" rx="6" /><path {...L} d="M30 36h90M30 56h90M30 75h90M58 18v76M89 18v76" /><rect {...A} x="60" y="38" width="27" height="16" rx="2" opacity=".85" /></>,
  data: () => <><path {...L} d="M30 18v76h92" /><path {...L} d="M42 66l20-16 18 9 32-32" /><circle {...A} cx="112" cy="27" r="5" /><path {...L} d="M46 94V82M64 94V74M82 94V78M100 94V60" opacity=".5" /></>,
  design: () => <><rect {...L} x="34" y="20" width="58" height="72" rx="6" /><circle {...A} cx="63" cy="48" r="14" /><path {...L} d="M46 74h34M52 82h22" /><path {...L} d="M118 24l-24 40-4 12 10-8 24-40z" style={{ fill: 'var(--env-paper)' }} /></>,
  whiteboard: () => <><rect {...L} x="24" y="22" width="38" height="28" rx="5" /><rect {...L} x="88" y="22" width="38" height="28" rx="5" /><rect {...A} x="56" y="68" width="38" height="28" rx="5" /><path {...L} d="M43 50v18q0 8 13 12M107 50v18q0 8-13 12M62 36h26" /></>,
  page: () => <><rect {...L} x="26" y="18" width="98" height="76" rx="7" /><path {...L} d="M26 34h98M36 26h.01M43 26h.01M50 26h.01" /><rect {...A} x="38" y="46" width="44" height="7" rx="3.5" /><path {...L} d="M38 62h30M38 70h24M92 46h20v30H92z" /></>,
}
export default function EnvArt(p) {
  return <svg class="ax-art" viewBox="0 0 150 110" width="150" height="110" aria-hidden="true"><Dynamic component={ART[p.type] || ART.docs} /></svg>
}
