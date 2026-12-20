import {mock} from 'node:test'
import assert from 'node:assert/strict'
import Scheduler from './scheduler.mjs'
mock.timers.enable({apis:['setTimeout','Date'],now:10000})
const cases=[];
for (const a of ['due','cancel','replace']){
  let calls=[];
  let s=new Scheduler(()=>calls.push('original'),300000)
  s.plan()
  mock.timers.tick(240000)
  assert.equal(s.timeLeft,60000)
  if(a!=='due')s.cancel()
  if(a==='replace'){s=new Scheduler(()=>calls.push('replacement'),300000);s.plan()}
  mock.timers.tick(60000)
  const first=[...calls]
  mock.timers.tick(400000)
  assert.deepEqual(first,a==='due'?['original']:[])
  assert.deepEqual(calls,a==='due'?['original']:a==='cancel'?[]:['replacement'])
  cases.push({action:a,at_300s:first,after_700s:calls})
}
mock.timers.reset()
console.log(JSON.stringify(cases))
