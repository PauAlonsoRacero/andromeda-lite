// NEW-52: el mismo flujo de tests/fixtures/new52_flujo_texto.json construido como lo haría una persona en el editor visual
// (añadir nodos de la paleta, rellenar campos, reordenar). Lo usan frontend/test/workflows_new52.test.mjs y
// tests/test_new52_constructor_visual.py (que ejecuta el resultado con el motor real).
import { blankStep, allIds, insertAt, move, toDefinition } from '../../src/services/workflows.js'

export function construirVisual() {
  let nodes = []
  const add = (type) => { const n = blankStep(type, allIds(nodes)); nodes = insertAt(nodes, nodes.length, n); return n }
  const escribir = add('tool')                   // t1 (se renombra y se mueve al final)
  const leer = add('tool')                       // t2
  const resumen = add('agent')                   // a1
  const cond = add('condition')                  // c1
  escribir.id = 't2'; escribir.tool = 'write_file'
  escribir.args = [{ k: 'path', v: '{{inputs.destino}}' }, { k: 'content', v: '{{steps.a1}}' }]
  leer.id = 't1'; leer.tool = 'read_file'; leer.args = [{ k: 'path', v: '{{inputs.nota}}' }]
  resumen.prompt = 'Resume en una linea:\n{{steps.t1}}'; resumen.timeout_s = '120'
  cond.cond = { left: '{{inputs.urgente}}', op: 'eq', right: 'true' }
  const ap = blankStep('approval', allIds(nodes))
  ap.id = 'ap1'; ap.message = 'Publicar ya el resumen de {{inputs.nota}}'
  cond.then = [ap]
  // orden en pantalla: [t2, t1, a1, c1] → arrastrar hasta [t1, c1, a1, t2]
  nodes = move(nodes, 0, 1)        // t1, t2, a1, c1
  nodes = move(nodes, 3, -1)       // t1, t2, c1, a1
  nodes = move(nodes, 2, -1)       // t1, c1, t2, a1
  nodes = move(nodes, 2, 1)        // t1, c1, a1, t2
  const inputs = [{ name: 'nota', type: 'string', required: true }, { name: 'destino', type: 'string', required: true },
    { name: 'urgente', type: 'boolean', required: false }]
  return toDefinition({ id: 'publicar-resumen', name: 'Publicar resumen', outputs: { type: 'object', properties: {} } }, inputs, nodes,
    [{ k: 'resumen', v: '{{steps.a1}}' }])
}
