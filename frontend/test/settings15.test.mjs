import test from 'node:test'
import assert from 'node:assert/strict'
import { commitSetting } from '../src/services/settingsCommit.js'
const p = {key:'permissions.mode',value:'ask'}
test('security commits only acknowledged values', async () => {
  for (const [status, payload, expected] of [
    [200,{...p,saved:true}, true], [403,{...p,saved:true}, false],
    [200,{...p,saved:false}, false], [200,{...p,saved:true,value:'plan'}, false],
    [200,{...p,saved:true,key:'another'}, false],
  ]) {
    const result = await commitSetting(p, async (url, opts) => {
      assert.equal(url, '/api/security/settings')
      assert.equal(opts.method, 'PUT')
      assert.deepEqual(JSON.parse(opts.body),p)
      return new Response(JSON.stringify(payload),{status})
    })
    assert.equal(result, expected)
  }
})
test('network failure and invalid response cannot acknowledge a change', async () => {
  await assert.rejects(commitSetting(p, async () => { throw Error('offline') }))
  await assert.rejects(commitSetting(p, async () => new Response('')))
})
