import test from 'node:test'
import assert from 'node:assert/strict'
import {vrInput} from '../../frontend/control/quest/desktop/vrInput.js'

function fixture() {
  const log=[]
  const input=vrInput({ready:()=>true,move:directions=>log.push(directions),
    action:command=>log.push(command),change:()=>{}})
  const sample=(axes=[0,0],buttons=0)=>input.sample({active:true,videoReady:true,axes,buttons})
  return {log,input,sample}
}
test('Quest requires centered controls and retires each axis on release or tracking loss',()=>{
  const {log,sample,input}=fixture()
  sample([-1,0])
  assert.deepEqual(log,[])
  sample(); sample([-1,1]); sample([-1,0]); input.sample({active:false})
  sample([1,-1])
  assert.deepEqual(log,[['forward','turn-right'],['forward'],[]])
  sample(); sample([1,-1]); sample()
  assert.deepEqual(log.slice(-2),[['back','turn-left'],[]])
  input.reset()
})
test('Quest face buttons fire once and motion packets cannot carry brakes',()=>{
  const {log,sample,input}=fixture()
  for(const bit of [1,4,8,16]) { sample(); sample([0,0],bit); sample([0,0],bit) }
  sample(); sample([0,0],3); sample([0,0],3)
  assert.deepEqual(log,['stand-up','stand-down','recovery-stand','balance-stand'])
  input.reset()
})
test('Quest stops renewing held movement when samples cease',async()=>{
  const {log,sample}=fixture()
  sample(); sample([-1,0])
  await new Promise(resolve=>setTimeout(resolve,370))
  assert.deepEqual(log,[['forward'],[]])
})

test('a missing or stale frame releases input and requires a fresh neutral sample',()=>{
  const {log,sample,input}=fixture()
  sample(); sample([-1,0])
  input.sample({active:true,axes:[-1,0],buttons:0,videoReady:false})
  sample([-1,0])
  assert.deepEqual(log,[['forward'],[]])
  input.reset()
})
