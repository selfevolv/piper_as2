import test from 'node:test'
import assert from 'node:assert/strict'
import {offlinePlan,alignFloor,overlayFloor} from '../../frontend/mapping/viewer/offlinePlan.js'

test('level an inclined plane without mutating the native PCD or filling an unseen hole',()=>{
  const rows=[]
  for(let i=-20;i<=20;i++)for(let j=-20;j<=20;j++){
    if(Math.abs(i)<5&&Math.abs(j)<5)continue
    rows.push(i/10,-.4+i*.01+j*.005,-j/10)
  }
  const raw=new Float32Array(rows),copy=raw.slice()
  const {xyz,grid,tilt}=offlinePlan(raw)
  assert.deepEqual(raw,copy)
  assert.ok(Math.abs(tilt-6.379)<.01)
  assert.ok(xyz.every((v,i)=>i%3!==2||Math.abs(v)<1e-5))
  assert.equal(grid.pixels[Math.round(-grid.origin[1]*10)*grid.width+Math.round(-grid.origin[0]*10)],127)
  assert.equal(offlinePlan(new Float32Array(900)),null)
})
test('align asymmetric structures and reject ambiguous rooms',()=>{
  function room(symmetric){
    const pixels=new Uint8Array(1600).fill(127)
    for(let i=2;i<38;i++){
      pixels[i+80]=pixels[i*40+2]=0
      if(symmetric)pixels[i+1480]=pixels[i*40+37]=0
    }
    pixels[400]=254
    return {width:40,height:40,pixels,ground:pixels.slice(),resolution:.1}
  }
  const base=room(false),other=room(false)
  const result=alignFloor(base,other)
  assert.equal(result.matches,71)
  assert.equal(result.ground[400],1)
  assert.throws(()=>alignFloor(room(true),room(true)),/对齐/)
})
test('mark shared missing floor, preserve obstacles and suppress contradictory evidence',()=>{
  const base={pixels:Uint8Array.of(0,127,127,254,64),ground:Uint8Array.of(127,127,127,254,127)}
  const a={ground:[0,1,1,0,1],blocked:[1,0,0,0,0]}
  const b={ground:[0,0,0,0,0],blocked:[1,1,0,0,0]}
  const result=overlayFloor(base,[a,b])
  assert.deepEqual([...result.pixels],[0,127,192,254,64])
  assert.deepEqual([...result.ground],[96,127,192,254,127])
  assert.equal(result.common,1)
  assert.equal(result.added,1)
  assert.equal(base.pixels[2],127)
})
