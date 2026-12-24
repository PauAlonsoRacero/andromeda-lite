// Token de sesión (F21): debe ir PRIMERO, antes de cualquier módulo que haga peticiones.
import './services/session.js'
import './fonts.css'
import { render } from 'solid-js/web'
import { lang, loadLang } from './stores/i18n.js'
// Tipografías empaquetadas en la app. Antes venían de Google Fonts: cada
// arranque enviaba la IP del usuario a Google y, sin conexión, no cargaban.
import './styles/index.css'
import './styles/liquid.css'
import './styles/settings-mac.css'
import './styles/settings-27.css'
import './styles/buttons.css'
import './styles/macos.css'
import './styles/ui12.css'
import './styles/ux-n.css'      // UX-004/007/008/012 (lote N)
import './styles/artifacts-env.css'   // UX-011, HAR-A03, HAR-A07
import './styles/code2.css'   // Code como Claude Code: cabecera, paneles internos, fila del compositor
import './styles/pmn-hub.css'   // PMN-025/031/032
import './styles/pmn-a11y.css'   // PMN-027/028: preferencias del sistema, foco visible, forced-colors
import './styles/design12.css'   // VIS-01: diseño 1.2, todo bajo body.design-12
import './styles/andromeda2.css'   // UI2 16-dic: Andromeda Field, cristal líquido, tokens OKLCH
import { initGlassLight } from './services/glass.js'
import { initClientLog } from './services/clientlog.js'
import ErrorBoundary from './components/ErrorBoundary.jsx'

// Andromeda no usa Service Workers. Si una versión antigua registró alguno en
// este origen, sigue sirviendo su interfaz desde la caché del navegador: se
// eliminan al arrancar.
try {
  navigator.serviceWorker?.getRegistrations?.().then(rs => rs.forEach(r => r.unregister()))
  window.caches?.keys?.().then(ks => ks.forEach(k => caches.delete(k)))
} catch { /* navegadores sin soporte */ }

// Montar la aplicación SolidJS en el div#root del index.html
initGlassLight()
initClientLog()
// VIS-11: primero el diccionario del idioma activo (un trozo pequeño) y DESPUÉS la aplicación, cargada con import()
// para que ningún módulo calcule un texto antes de tenerlo. Si el diccionario fallara, la interfaz arranca igual.
// VIS-10: la galería de componentes solo existe en desarrollo o en la compilación de pruebas (VITE_GALLERY=1). En la
// compilación normal la condición es falsa al compilar y ./dev/Gallery.jsx no se genera.
const DOCK_WINDOW = new URLSearchParams(location.search).has('dock')   // ventana externa de un panel (PANE-01)
const GALLERY = (import.meta.env.DEV || import.meta.env.VITE_GALLERY === '1') && location.hash.startsWith('#/__gallery')
loadLang(lang()).catch(() => {}).then(() => (GALLERY ? import('./dev/Gallery.jsx') : DOCK_WINDOW ? import('./components/DockWindow.jsx') : import('./App.jsx'))).then(({ default: View }) => {
  render(() => <ErrorBoundary name="root"><View /></ErrorBoundary>, document.getElementById('root'))
  // El capturador de index.html solo muestra su overlay mientras la app no esta montada.
  window.__andromedaMounted = true
  import("./services/choice.js").then(m => m.installChoices()).catch(() => {})
}).catch((err) => {
  // Fallo real de arranque (chunk que no carga, excepcion al montar): overlay descartable de index.html.
  try { window.__andromedaFatal?.(err) } catch { /* sin overlay */ }
})

import './styles/work17.css'
import './styles/studio19.css'
import './styles/ui7.css'      // UI7 19-dic: chat (pasos, permisos, aparición de la respuesta, tarjetas) y rediseño de páginas
import './styles/workspaces.css'
import './styles/code-clean.css'   // Code 22-dic: panel plegable, fila del compositor y sesiones por carpeta
import './styles/boxes.css'        // un solo estilo de caja; siempre la última hoja
