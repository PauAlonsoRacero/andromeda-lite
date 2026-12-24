import test from 'node:test'
import assert from 'node:assert/strict'
import { restoreIntent } from '../src/services/restoreIntent.js'
test('restauración solo mediante órdenes explícitas en los seis idiomas',()=>{
  for (const text of ['/restaurar','/undo','/restore','Recupera la versión anterior','vuelve a como estaba','retoma lo de antes','restore the previous version','restaura la versió anterior','rétablis la version précédente','Stelle die vorherige Version wieder her','恢复上一个版本'])assert.ok(restoreIntent(text),text)
  for(const text of ['no recuperes lo de antes','no, restaura la versión anterior','no restaurar','¿cómo vuelvo a la versión anterior?','dijo «/restaurar»','/restaurar todo','no /undo','restore the previous version and delete it','restaura la versión anterior de mi web'])assert.ok(!restoreIntent(text),text)
})
