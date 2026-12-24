// Limpieza de Andromeda Code (22-dic): panel plegado por defecto y pantalla sin adornos.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { paneOpen, paneNews, setPaneNews, paneTab, setPaneVisible, paneMax, togglePaneMax, toggleCodeDock, openCodePane, closeCodePane, resetCodePanels } from '../src/stores/codePane.js'

const src = (p) => readFileSync(new URL(`../src/${p}`, import.meta.url), 'utf8')

test('el panel empieza plegado; que haya contenido no lo abre', () => {
  resetCodePanels()
  assert.equal(paneOpen(), false)
  setPaneVisible(['changes'])
  setPaneNews(true)
  assert.equal(paneOpen(), false)
  toggleCodeDock()
  assert.equal(paneOpen(), true)
  assert.equal(paneNews(), false)             // abrirlo es verlo
  toggleCodeDock()
  assert.equal(paneOpen(), false)
})

test('pedir un panel despliega; cerrar el último pliega; cerrar uno de varios, no', () => {
  resetCodePanels()
  openCodePane('files'); openCodePane('git')
  assert.equal(paneOpen(), true); assert.equal(paneTab(), 'git')
  setPaneVisible(['files', 'git'])
  closeCodePane('git')
  assert.equal(paneOpen(), true)
  setPaneVisible(['files'])
  togglePaneMax()
  closeCodePane('files')
  assert.equal(paneOpen(), false); assert.equal(paneMax(), false)
})

test('cambiar de sesión lo deja plegado', () => {
  openCodePane('terminal'); resetCodePanels()
  assert.equal(paneOpen(), false)
})

test('Code no vuelve a enseñar sugerencias, «Trabajando en…», la rama ni un raíl de iconos', () => {
  assert.doesNotMatch(src('components/CodeStart.jsx'), /start_ready|sug_|desk19\.actions|start-where/)
  assert.doesNotMatch(src('components/CodeComposerBar.jsx'), /branch|chip\.model_auto/)
  assert.doesNotMatch(src('components/CodeView.jsx'), /code-rail19/)
})

test('la duración del plegado en JS y en CSS es la misma: no se desmonta a medias', () => {
  const js = +src('components/CodePanel.jsx').match(/FOLD_MS = (\d+)/)[1]
  const css = +src('styles/code-clean.css').match(/--dock-t: (\d+)ms/)[1]
  assert.equal(js, css)
})
