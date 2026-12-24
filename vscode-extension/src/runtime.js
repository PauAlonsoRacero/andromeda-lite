'use strict'
// Descubre el backend de Andromeda por runtime.json (F69). Sin token no hay conexión: nunca se «adivina» un puerto.
const fs = require('fs')
const os = require('os')
const path = require('path')

function dataDir(override) {
  return override || process.env.ANDROMEDA_DATA_DIR || path.join(os.homedir(), '.andromeda')
}

function pidAlive(pid) {
  if (!Number.isInteger(pid) || pid <= 0) return false
  try { process.kill(pid, 0); return true } catch (e) { return e.code === 'EPERM' }
}

/** @returns {{url:string, token:string, pid:number}} o lanza Error con un mensaje para el usuario. */
function findRuntime(dir) {
  const file = path.join(dataDir(dir), 'runtime.json')
  let info
  try { info = JSON.parse(fs.readFileSync(file, 'utf8')) } catch { throw new Error('Andromeda no está en marcha (no hay runtime.json). Ábrelo o ejecuta `andromeda serve`.') }
  if (!info || typeof info !== 'object' || !pidAlive(info.pid)) throw new Error('El runtime.json es de un Andromeda que ya no existe. Ábrelo de nuevo.')
  if (typeof info.token !== 'string' || !info.token) throw new Error('Andromeda no ha publicado un token de sesión: se rechaza la conexión.')
  let u
  try { u = new URL(info.url) } catch { throw new Error('URL del backend no válida.') }
  if (u.protocol !== 'http:' || !['127.0.0.1', 'localhost', '[::1]'].includes(u.hostname)) throw new Error('El backend debe estar en esta misma máquina (127.0.0.1).')
  return { url: u.origin, token: info.token, pid: info.pid }
}

module.exports = { findRuntime, dataDir, pidAlive }
