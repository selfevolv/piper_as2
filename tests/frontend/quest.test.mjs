import test from 'node:test'
import assert from 'node:assert/strict'
import {createVrControl} from '../../frontend/control/quest/headset/vr-peer.js'

async function fixture(t, layout='single') {
  let now=1000, peer, frame, report, visible=true
  const events=[], brakes=[]
  const video={paused:false, readyState:2,requestVideoFrameCallback:fn=>{frame=fn}}
  const track={kind:'video',readyState:'live',muted:false}
  class Peer {
    constructor(){peer=this}
    iceGatheringState='complete'
    setRemoteDescription(){}
    createAnswer(){return {sdp:'answer'}}
    setLocalDescription(data){this.localDescription=data}
    close(){}
  }
  const original = Object.getOwnPropertyDescriptors(globalThis)
  const mocks={document:{createElement:()=>video,addEventListener(){},getElementById:()=>({dataset:{}})},
    RTCPeerConnection:Peer,MediaStream:class {getVideoTracks(){return [track]}},
    performance:{now:()=>now},fetch:async()=>({ok:true,json:async()=>({id:'test',sdp:'offer'})})}
  for(const [k,value] of Object.entries(mocks))Object.defineProperty(globalThis,k,{value,configurable:true})
  t.after(()=>{for(const k in mocks)if(original[k])Object.defineProperty(globalThis,k,original[k]);else delete globalThis[k]})
  const xr=createVrControl({canInteract:()=>visible,onChange(){}})
  function attach(){
    const channel={label:'as2-drive-v2',readyState:'open',send:s=>events.push(JSON.parse(s))}
    const stop={label:'as2-stop',readyState:'open',bufferedAmount:0,send:s=>brakes.push(JSON.parse(s))}
    peer.ondatachannel({channel})
    peer.ondatachannel({channel:stop})
    peer.ontrack({track})
    report=(extra={})=>channel.onmessage({data:JSON.stringify({connected:true,armed:true,target:'dog',layout,time:now,age_ms:20,...extra})})
  }
  await xr.poll()
  attach()
  const buttons=()=>Array.from({length:6},()=>({pressed:false}))
  const l=buttons(),r=buttons()
  function step(y=0,options={}) {
    now+=50
    if(options.video!==false)frame?.()
    report(options.report)
    xr.sample({tracked:true,left:[0,0,0,y],right:[0,0,0,0],leftButtons:l,rightButtons:r,...options})
  }
  const center=options=>{for(let i=0;i<5;i++)step(0,options)}
  return {xr,events,brakes,step,center,l,r,track,attach,get peer(){return peer},
    wait:ms=>{now+=ms},visible:v=>{visible=v},report:extra=>report(extra)}
}

test('no movement before video, on freeze or until re-centered after recovery',async t=>{
  const {xr,events,step,center,track}=await fixture(t)
  center({video:false});step(-1,{video:false})
  assert.equal(events.length,0)
  center();step(-1)
  assert.deepEqual(events.at(-1).axes,[-1,0])
  for(let i=0;i<24;i++)step(-1,{video:false})
  assert.equal(events.at(-1).active,false)
  assert.equal(xr.snapshot().enabled,false)
  step(-1)
  assert.equal(events.at(-1).active,false)
  center();step(1)
  assert.deepEqual(events.at(-1).axes,[1,0])
  track.muted=true;step(1)
  assert.equal(events.at(-1).active,false)
})

test('dual mode accepts B with left tracking lost and retries a lost brake until a matching receipt',async t=>{
  const {xr,events,brakes,r,step,center,report}=await fixture(t,'dual')
  center();step(-1)
  step(0,{tracked:false,leftTracked:false,rightTracked:true,leftButtons:null})
  assert.equal(events.at(-1).active,false)
  r[5].pressed=true
  step(0,{tracked:false,leftTracked:false,rightTracked:true,leftButtons:null})
  r[5].pressed=false
  assert.equal(brakes.length,1)
  const {id}=brakes[0]
  step()
  assert.equal(brakes[1].id,id)
  report({brake:{id,status:'received'}})
  assert.match(xr.snapshot().label,/电脑已收到/)
  report({brake:{id,status:'acknowledged'}})
  assert.match(xr.snapshot().label,/设备已响应/)
  center();step(-1)
  assert.equal(events.at(-1).active,false)
  assert.equal(brakes.length,2)
})

test('left trigger can stop in dual mode when right tracking is lost, no automatic stop on held trigger at entry',async t=>{
  const {xr,brakes,l,step,center}=await fixture(t,'dual')
  l[0].pressed=true
  center()
  const lost={tracked:false,rightTracked:false,leftTracked:true,rightButtons:null}
  step(0,lost)
  assert.equal(brakes.length,0)
  assert.equal(xr.snapshot().brakeReady,true)
  assert.equal(xr.snapshot().triggerUp,false)
  l[0].pressed=false;step(0,lost)
  assert.equal(xr.snapshot().triggerUp,true)
  l[0].pressed=true;step(0,lost)
  assert.equal(brakes.length,1)
})

async function stopped(t,layout='single') {
  const f=await fixture(t,layout)
  f.center()
  f.step(-1)
  const key=layout==='dual'?f.r[5]:f.l[0]
  key.pressed=true
  f.step(-1)
  assert.equal(f.brakes.length,1)
  assert.equal(f.events.at(-1).active,false)
  key.pressed=false
  const receipt={id:f.brakes[0].id,status:'acknowledged'}
  const ack={report:{brake:receipt}}
  const release=()=>{
    f.l[1].pressed=true
    f.step(0,ack)
    f.l[1].pressed=false
    f.center(ack)
  }
  return {...f,key,receipt,ack,release}
}

for (const layout of ['single','dual']) test(layout+' can resume after an acknowledged brake without leaving XR',async t=>{
  const f=await stopped(t,layout)
  const before=f.events.length
  f.key.pressed=true
  f.center(f.ack)
  f.key.pressed=false
  for(let i=0;i<12;i++)f.step(-1,f.ack)
  assert.equal(f.events.length,before)
  f.center(f.ack)
  assert.match(f.xr.snapshot().label,/侧握/)
  assert.equal(f.events.length,before)
  f.release()
  assert.equal(f.xr.snapshot().enabled,true)
  assert.ok(f.events.slice(before).every(e=>e.buttons===0 && e.axes.every(v=>v===0)))
  f.step(1,f.ack)
  assert.deepEqual(f.events.at(-1).axes,[1,0])
  f.key.pressed=true
  f.step(1,f.ack)
  assert.equal(f.events.at(-1).active,false)
  assert.equal(f.brakes.length,2)
  assert.ok(f.brakes.at(-1).id>f.receipt.id)
  f.key.pressed=false
  f.center(f.ack)
  f.release()
  assert.equal(f.xr.snapshot().enabled,false)
})

test('no recovery from missing, stale or unconfirmed brake receipts',async t=>{
  const f=await stopped(t)
  for(const status of ['received','pending','unconfirmed','failed']){
    f.receipt.status=status
    f.center(f.ack)
    f.release()
    f.step(1,f.ack)
    assert.equal(f.events.at(-1).active,false)
    assert.equal(f.xr.snapshot().enabled,false)
  }
})

test('holding a modifier, fallback trigger, posture key or stick cannot confirm a brake',async t=>{
  const f=await stopped(t,'dual')
  const n=f.events.length
  for(const key of [f.l[1],f.l[0],f.r[4],f.l[3],f.r[3],f.l[4],f.l[5]]) {
    key.pressed=true
    f.center(f.ack)
    f.release()
    key.pressed=false
    f.step(-1,f.ack)
    assert.equal(f.events.length,n)
  }
  f.center(f.ack)
  f.release()
  assert.equal(f.xr.snapshot().enabled,true)
})

test('interrupted confirmation requires another deliberate grip after fresh neutral',async t=>{
  const f=await stopped(t)
  const n=f.events.length
  for (const lost of [{tracked:false},{report:{armed:false,brake:f.receipt}},{report:{}},
    {report:{brake:{id:f.receipt.id+1,status:'acknowledged'}}},{left:[0,0,.8,0]}]) {
    f.center(f.ack)
    f.l[1].pressed=true
    f.step(0,f.ack)
    f.step(0,{...f.ack,...lost})
    f.l[1].pressed=false
    f.center(f.ack)
    f.step(1,f.ack)
    assert.equal(f.events.length,n)
  }
  f.center(f.ack)
  f.l[1].pressed=true
  f.step(0,f.ack)
  f.wait(350)
  f.l[1].pressed=false
  f.center(f.ack)
  f.step(1,f.ack)
  assert.equal(f.events.length,n)
  f.center(f.ack)
  f.release()
  assert.equal(f.xr.snapshot().enabled,true)
})

test('elapsed age is measured from the actual report, silence expires the sample',async t=>{
  const {xr,report,wait}=await fixture(t)
  report()
  for(let i=1;i<=7;i++){wait(350);assert.equal(xr.telemetry.age_ms,20+i*350)}
  wait(100)
  assert.equal(xr.telemetry,null)
})

test('short network interruption releases axes and recovers on the same peer only after fresh video and neutral',async t=>{
  const f=await fixture(t)
  f.center();f.step(-1)
  const old=f.peer
  old.connectionState='disconnected';old.onconnectionstatechange()
  assert.equal(f.events.at(-1).active,false)
  f.wait(15000);await f.xr.poll()
  assert.equal(f.peer,old)
  f.center();f.step(-1)
  assert.equal(f.events.at(-1).active,false)
  old.connectionState='connected';old.onconnectionstatechange()
  f.center({video:false});f.step(-1,{video:false})
  f.step(-1)
  assert.equal(f.events.at(-1).active,false)
  f.center();f.step(1)
  assert.deepEqual(f.events.at(-1).axes,[1,0])
})

test('sleep and reconnection clear held axes, stale callbacks and old video',async t=>{
  const f=await fixture(t)
  f.center();f.step(-1)
  f.visible(false);f.xr.pause()
  assert.equal(f.events.at(-1).active,false)
  const old=f.peer
  old.connectionState='disconnected';old.onconnectionstatechange()
  f.wait(36000);f.visible(true)
  await f.xr.poll()
  assert.notEqual(f.peer,old)
  f.attach()
  old.onconnectionstatechange()
  f.center({video:false});f.step(-1,{video:false})
  f.step(-1)
  assert.equal(f.events.at(-1).active,false)
  f.center();f.step(1)
  assert.deepEqual(f.events.at(-1).axes,[1,0])
})

test('single and dual posture mapping, grip latch and release before re-entry',async t=>{
  const {xr,l,r,step,center,events,brakes}=await fixture(t)
  l[0].pressed=true;center()
  assert.equal(brakes.length,0)
  l[0].pressed=false;center()
  for (const [index,grip,bit] of [[4,false,4],[5,false,1],[4,true,16],[5,true,8]]) {
    l[1].pressed=grip;l[index].pressed=true;step()
    l[1].pressed=!grip;step()
    assert.equal(events.at(-1).buttons,bit)
    l[1].pressed=l[index].pressed=false;step()
  }
  step(-1,{left:[0,0,.7,-1],right:[0,0,-.9,0]})
  assert.deepEqual(events.at(-1).axes,[-1,.7])
  l[0].pressed=true;step()
  assert.equal(brakes.length,1)
  l[0].pressed=false;xr.endSession()
  const dual={report:{layout:'dual'}}
  center(dual)
  step(-1,{...dual,right:[0,0,-.8,0]})
  assert.deepEqual(events.at(-1).axes,[-1,-.8])
  for (const [pad,index,bit] of [[l,4,4],[l,5,8],[l,3,16],[r,4,1]]) {
    pad[index].pressed=true;step(0,dual)
    assert.equal(events.at(-1).buttons,bit)
    pad[index].pressed=false;step(0,dual)
  }
})

test('resuming after a brief hide requires a newly presented frame before centering',async t=>{
  const f=await fixture(t)
  f.center();f.step(-1)
  f.visible(false);f.xr.pause();f.visible(true)
  for(let i=0;i<4;i++) f.step(0,{video:false})
  f.step(-1,{video:false})
  assert.equal(f.events.at(-1).active,false)
  f.step(-1)
  assert.equal(f.events.at(-1).active,false)
  f.center();f.step(-1)
  assert.deepEqual(f.events.at(-1).axes,[-1,0])
})
