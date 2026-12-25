import test from 'node:test'
import {cellSize,sceneCloud} from '../../frontend/shared/renderers/sceneVoxels.js'
import assert from 'node:assert/strict'
import {layoutPins} from '../../frontend/navigation/map/pinLayout.js'
import {knownArea,fitMap} from '../../frontend/shared/renderers/mapView.js'

test('dense station labels keep their real anchors, heading grip and toolbar clearance',()=>{
  const points=Array.from({length:9},(_,i)=>Object.freeze({x:130+i*6,y:190+i%3*8,yaw:i*10}))
  const labels=layoutPins(points,380,300,{bottom:82,fixed:2,ring:40})
  assert.equal(labels[2],points[2])
  labels.forEach((p,i)=>{
    assert.equal(p.anchor??p,points[i])
    assert.equal(p.yaw,points[i].yaw)
    // The editing handle remains on the point even when the robot is near the edge.
    if(i!==2){
      assert.ok(p.y+16<=300-82)
      assert.ok(Math.hypot(p.x-labels[2].x,p.y-labels[2].y)>=40+16)
    }
    for(const q of labels.slice(0,i))assert.ok(Math.hypot(q.x-p.x,q.y-p.y)>=32)
  })
})

test('frame uses the open floor, ignoring unknown borders and isolated obstacle returns',()=>{
  const cells=[0,127,127,127,127,127,254,254,127,127,254,254]
  const area=knownArea(4,3,.5,[-1,2],0,i=>cells[i]===254)
  assert.deepEqual(area,{cx:.5,cy:3,width:1,height:1})
  assert.equal(knownArea(4,3,.5,[0,0],0,()=>false),null)
})

test('rotated cells stay inside the viewport after resizing',()=>{
  const area=knownArea(4,2,1,[2,4],Math.PI/2,i=>i===1||i===2)
  assert.ok(Math.abs(area.cx-1.5)<1e-6&&Math.abs(area.cy-6)<1e-6)
  assert.ok(Math.abs(area.width-1)<1e-6&&Math.abs(area.height-2)<1e-6)
  for(const [w,h] of [[450,720],[1300,600],[610,420]]){
    const {x,y,scale}=fitMap(w,h,area)
    assert.ok(x-area.width*scale/2>=24&&x+area.width*scale/2<=w-64)
    assert.ok(y-area.height*scale/2>=59&&y+area.height*scale/2<=h-59)
  }
})

test('simulation voxels stay on the grid when new hits move the point centroid',()=>{
  const paint=sceneCloud()
  const scene={cloud:new Float32Array([-.001,.002,.003, .004,.005,.006]),lidarHeight:0}
  const expected=new Float32Array([-.5,.5,.5, .5,.5,.5].map(v=>v*cellSize))
  assert.deepEqual(paint(scene,true),{xyz:expected,offset:0})
  const scan=new Float32Array([.063,.062,.061,-.06,.05,.04])
  scene.previewXYZ={seq:1,data:Buffer.from(scan.buffer).toString('base64')}
  assert.equal(paint(scene,true),undefined) // no new cells to upload
  scene.previewXYZ={seq:2,data:Buffer.from(new Float32Array([.08,.01,.02]).buffer).toString('base64')}
  const xyz=new Float32Array([...expected,1.5*cellSize,.5*cellSize,.5*cellSize])
  assert.deepEqual(paint(scene,true),{xyz,offset:expected.length})
  assert.deepEqual(paint({...scene,run:2},true),{xyz,offset:0})
  assert.deepEqual(paint({},false),{xyz:new Float32Array(),offset:0})
})

test('missing scans and layer switches keep history, seeking and scene changes discard it',()=>{
  const paint=sceneCloud()
  const frame=(seq,version=1)=>({scene:'arena',sceneVersion:version,run:1,t:seq,
    previewXYZ:{seq,data:Buffer.from(new Float32Array([seq,0,0]).buffer).toString('base64')}})
  paint(frame(1),true)
  assert.equal(paint(frame(2),true).xyz.length,6)
  assert.equal(paint({...frame(3),previewXYZ:undefined},true),undefined)
  assert.equal(paint(frame(4),false).xyz.length,3)
  const restored=paint(frame(4),true)
  assert.equal(restored.xyz.length,9)
  assert.equal(restored.offset,0)
  assert.equal(paint(frame(2),true).xyz.length,3)
  assert.equal(paint(frame(3,2),true).xyz.length,3)
})
