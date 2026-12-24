/**
 * registry.js — UX-011: registro `artifact_types`. Es la ÚNICA lista de tipos y solo sirve para pintar los mosaicos y elegir
 * el entorno: {id, etiqueta, icono, color, ruta, beta, layout, fase, formatos, plantillas}. Añadir un tipo = añadir una
 * entrada aquí + su módulo en `artifacts/<tipo>/` (+ `backend/app/artifacts/kinds/<tipo>.py`). Ningún módulo de tipo
 * importa componentes de otro: lo común vive en `artifacts/shared/`.
 *
 * Layouts (maestro UX-011):
 *  - 'editor'  : editor a pantalla completa, chat plegable («Mostrar chat»)      → Docs, Hoja, Pizarra
 *  - 'split'   : chat a la izquierda, lienzo/resultado a la derecha               → Slides, Design, Data
 */
export const LAYOUTS = ['editor', 'split']

export const ARTIFACT_TYPES = [
  { id: 'docs', labelKey: 'studio.type_docs', icon: 'file', color: 'var(--accent)', route: 'artifacts/docs', beta: false, layout: 'editor', phase: 'F1',
    formats: ['md', 'html', 'docx', 'pdf', 'json'], templates: ['blank', 'informe', 'acta'], load: () => import('./docs/DocsEnv.jsx') },
  { id: 'slides', labelKey: 'studio.type_slides', icon: 'slides', color: 'var(--warn, #e8a33d)', route: 'artifacts/slides', beta: false, layout: 'split', phase: 'F1',
    formats: ['pptx', 'pdf', 'html', 'json'], templates: ['blank', 'propuesta'], load: () => import('./slides/SlidesEnv.jsx') },
  { id: 'sheet', labelKey: 'studio.type_sheet', icon: 'grid', color: 'var(--ok, #3fa66b)', route: 'artifacts/sheet', beta: false, layout: 'editor', phase: 'F1',
    formats: ['xlsx', 'csv', 'json'], templates: ['vacia', 'presupuesto', 'presupuesto3'], load: () => import('./sheet/SheetEnv.jsx') },
  { id: 'data', labelKey: 'studio.type_data', icon: 'chart', color: 'var(--info, #4b8fe2)', route: 'artifacts/data', beta: false, layout: 'split', phase: 'F2',
    formats: ['html', 'csv', 'parquet', 'py', 'json'], templates: ['vacio'], load: () => import('./data/DataEnv.jsx') },
  { id: 'design', labelKey: 'studio.type_design', icon: 'palette', color: 'var(--accent-2, #a46bd6)', route: 'artifacts/design', beta: false, layout: 'split', phase: 'F3',
    formats: ['png', 'png@2x', 'png@3x', 'svg', 'pdf', 'pdf-print', 'zip', 'html', 'json'], templates: ['post', 'historia', 'a4', 'presentacion', 'tarjeta', 'logo'], load: () => import('./design/DesignEnv.jsx') },
  { id: 'whiteboard', labelKey: 'studio.type_whiteboard', icon: 'board', color: 'var(--text-2)', route: 'artifacts/whiteboard', beta: true, layout: 'editor', phase: 'F3',
    formats: ['svg', 'svg-dark', 'png', 'png@2x', 'png@3x', 'png-dark', 'png-dark@2x', 'png-dark@3x', 'excalidraw', 'd2', 'json', 'html'], templates: ['vacia', 'flujo'], load: () => import('./whiteboard/WhiteboardEnv.jsx') },
  { id: 'page', labelKey: 'studio.type_page', icon: 'file', color: 'var(--info, #4b8fe2)', route: 'artifacts/page', beta: true, layout: 'editor', phase: 'F4',
    formats: ['json', 'html'], templates: ['vacia', 'contador'], load: () => import('./page/PageEnv.jsx') },
]

const BY_ID = Object.fromEntries(ARTIFACT_TYPES.map(t => [t.id, t]))

/** Entrada del registro para un tipo; null si el tipo no existe (el estudio lo muestra como «tipo desconocido»). */
export const artifactType = (id) => BY_ID[id] || null

/** Layout del entorno de un tipo ('editor' por defecto). */
export const layoutOf = (id) => BY_ID[id]?.layout || 'editor'

/** Formatos de exportación de un tipo (los valida el backend; aquí solo se pintan los botones). */
export const formatsOf = (id) => BY_ID[id]?.formats || []

/** Texto que se manda al chat para «Preguntar al modelo» sobre un artefacto: id y tipo explícitos para las herramientas artifact_*. */
export function askPrompt(template, art, ask) {
  return String(template || '{ask}')
    .replace('{title}', String(art?.title || ''))
    .replace('{id}', String(art?.id || ''))
    .replace('{type}', String(art?.type || ''))
    .replace('{ask}', String(ask || '').trim())
}
