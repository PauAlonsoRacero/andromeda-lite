'use strict'
// Extensión de VS Code de Andromeda Lite. La lógica está en src/ (sin dependencia de `vscode`, probada con node --test).
const vscode = require('vscode')
const path = require('path')
const fs = require('fs')
const { findRuntime } = require('./src/runtime')
const { buildContext } = require('./src/context')
const { ask, health } = require('./src/client')

let out

function cfg() { return vscode.workspace.getConfiguration('andromeda') }

async function run(wholeFile) {
  const ed = vscode.window.activeTextEditor
  if (!ed) return vscode.window.showWarningMessage('Abre un archivo primero.')
  const folder = vscode.workspace.getWorkspaceFolder(ed.document.uri)
  if (!folder) return vscode.window.showWarningMessage('El archivo no pertenece a una carpeta de trabajo.')
  const sel = ed.selection
  const text = wholeFile || sel.isEmpty ? ed.document.getText() : ed.document.getText(sel)
  const question = await vscode.window.showInputBox({ prompt: 'Pregunta para Andromeda', placeHolder: 'Explica este código' })
  if (question === undefined) return
  let gitignore = ''
  try { gitignore = fs.readFileSync(path.join(folder.uri.fsPath, '.gitignore'), 'utf8') } catch { /* sin .gitignore */ }
  const ctx = buildContext({
    relPath: path.relative(folder.uri.fsPath, ed.document.uri.fsPath), text, question,
    filesExclude: vscode.workspace.getConfiguration('files', ed.document.uri).get('exclude'),
    gitignore, maxChars: cfg().get('maxContextChars'), language: ed.document.languageId,
  })
  if (!ctx.ok) return vscode.window.showWarningMessage(ctx.reason)
  try {
    const rt = findRuntime(cfg().get('dataDir') || undefined)
    const answer = await vscode.window.withProgress({ location: vscode.ProgressLocation.Notification, title: 'Andromeda está pensando…' }, () => ask(rt, ctx.prompt))
    out.clear(); out.appendLine(answer); out.show(true)
  } catch (e) { vscode.window.showErrorMessage(`Andromeda: ${e.message}`) }
}

async function doctor() {
  try {
    const rt = findRuntime(cfg().get('dataDir') || undefined)
    const h = await health(rt)
    const o = h.ollama || {}
    vscode.window.showInformationMessage(`Andromeda responde en ${rt.url}. Ollama: ${o.reachable ? `${o.models_available} modelo(s)` : 'no responde'}.`)
  } catch (e) { vscode.window.showErrorMessage(`Andromeda: ${e.message}`) }
}

function activate(ctx) {
  out = vscode.window.createOutputChannel('Andromeda')
  ctx.subscriptions.push(
    out,
    vscode.commands.registerCommand('andromeda.askSelection', () => run(false)),
    vscode.commands.registerCommand('andromeda.askFile', () => run(true)),
    vscode.commands.registerCommand('andromeda.doctor', doctor),
  )
}

module.exports = { activate, deactivate() {} }
