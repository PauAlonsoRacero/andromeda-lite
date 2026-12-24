import test from 'node:test'
import assert from 'node:assert/strict'
import {topicLines,familyOf} from '../src/services/work17.js'
test('Temas separados y sin duplicados',()=>assert.deepEqual(topicLines('1. Uno\n- Dos; Uno'),['Uno','Dos']))
test('Familias de generación y vectores',()=>{
 assert.equal(familyOf({name:'qwen3:8b'}),familyOf({name:'qwen3:14b'}))
 assert.equal(familyOf({id:'bge-large'}),familyOf({id:'bge-small'}))
 assert.notEqual(familyOf({id:'bge-large'}),familyOf({id:'mxbai-embed-large'}))
})
