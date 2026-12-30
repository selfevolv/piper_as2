import test from 'node:test'
import assert from 'node:assert/strict'
import {viewGesture,encodeCloud,decodeCloud,localMap,jointSample,driveJoints,rigFeedback,previewMotion,proximity} from '../../frontend/control/quest/cloud.js'
import * as T from 'three'
import {voxelLayer} from '../../frontend/shared/renderers/voxelLayer.js'
import {cellSize,voxelGrid} from '../../frontend/shared/renderers/sceneVoxels.js'
import {orbitCamera,surround,windowDrag} from '../../frontend/control/quest/headset/surround.js'
import {chaseView,followPose,nearField,nearCloud} from '../../frontend/control/quest/headset/chase.js'
import {attachCloud} from '../../frontend/control/quest/desktop/vrCloud.js'

const pose=[0,0,0,0]
const point=Buffer.from(new Int16Array([2000,100,500,1]).buffer).toString('base64')
const packet=(echo,time=1,p=pose,frame)=>encodeCloud(point,p,time,echo,frame)

for (const layout of ['single','dual']) test(layout+' short click, hold, repeat and tracking loss',()=>{
  const read=viewGesture()
  const step=(now,pressed,extra)=>read({layout,visible:true,tracked:true,centered:true,pressed,...extra},now)
  assert.equal(step(0,true),undefined)
  assert.equal(step(1000,false),undefined)
  step(1020,true)
  assert.equal(step(1180,false),'guide')
  step(1200,true)
  assert.equal(step(1849,true),undefined)
  assert.equal(step(1850,true),'view')
  assert.equal(step(2600,true),undefined)
  assert.equal(step(2700,false),undefined)
  for (const interrupted of [{tracked:false},{visible:false},{centered:false},{layout:'other'}]) {
    step(3000,true)
    step(3300,true,interrupted)
    assert.equal(step(3800,true),undefined)
    assert.equal(step(4000,false),undefined)
  }
  step(4100,true)
  assert.equal(step(4750,false),'view')
})

test('a fixed map keeps rear observations, known colours, and the moving footprint',()=>{
  const map=localMap(), xyz=new Float32Array(18), rgb=new Uint8Array(18)
  const frame=new Uint8ClampedArray(320*180*4)
  const first=decodeCloud(packet(10,1,pose,frame),10)
  assert.ok(map.put(first))
  assert.deepEqual(map.fill(xyz,rgb),{n:1,colored:1})
  assert.deepEqual([...rgb.slice(0,3)],[0,0,0])
  assert.equal(map.put(first),false)
  assert.equal(map.put(decodeCloud(packet(20,.9),21)),false)
  for (let i=1;i<=12;i++) {
    const t=10+i*500
    map.put(decodeCloud(packet(t,1+i*.5),t))
  }
  assert.deepEqual(map.fill(xyz,rgb),{n:1,colored:1})
  assert.ok(map.put(decodeCloud(packet(6300,7.3,[.5,0,0,Math.PI/2]),6302)))
  assert.deepEqual(map.fill(xyz,rgb),{n:2,colored:1})
  assert.deepEqual(map.pose,[.5,0,0,Math.PI/2])
  assert.ok(Math.abs(map.center[0]-.18)<.001)
  assert.equal(map.path.length,2)
  assert.equal(xyz[0],2)
  assert.ok(Math.abs(xyz[3]-.4)<1e-5 && Math.abs(xyz[4]-2)<1e-5)
  assert.ok(map.put(decodeCloud(packet(6800,7.8,[.5,0,0,Math.PI]),6802)))
  assert.equal(map.fill(xyz,rgb).n,3)
  assert.ok(xyz[0]>map.pose[0] && xyz[6]<map.pose[0])
  assert.equal(decodeCloud(packet(1),900),undefined)
  assert.equal(decodeCloud(packet(10),9),undefined)
  assert.equal(decodeCloud(new ArrayBuffer(65),1),undefined)
  assert.equal(encodeCloud(point,null,1,1),undefined)
  map.put(decodeCloud(packet(7000,8,[4,0,0,0]),7000))
  assert.equal(map.fill(xyz,rgb).n,1)
  assert.equal(map.path.length,1)
})

test('map starts at the first odometry heading, pans after the margin, and expires unobserved voxels',()=>{
  const map=localMap()
  for(let i=0;i<=100;i++){
    const time=i*1000+1
    map.put(decodeCloud(packet(time,i+1,[10,8+i*.1,.4,Math.PI/2]),time))
  }
  assert.ok(Math.abs(map.pose[0]-10)<.001 && Math.abs(map.pose[1])<.001)
  assert.ok(Math.abs(map.center[0]-9.68)<.001)
  assert.equal(map.count,90)
  map.clear()
  assert.equal(map.count,0)
  assert.equal(map.pose,undefined)
})

test('near field follows the robot at a low angle and clips display only, including after turns',()=>{
  const map=localMap()
  const step=(t,pose)=>assert.ok(map.put(decodeCloud(packet(t,t,pose),t)))
  step(1,[0,0,0,0])
  const xyz=new Float32Array(9)
  const first=nearField(map)
  assert.ok(first.eye[2]>1 && first.eye[2]<1.8)
  assert.ok(first.eye[0]<-1 && first.eye[1]<0 && first.target[0]>0)
  assert.equal(first.visible(3.6,0,.5),false)
  assert.equal(first.visible(1,2.2,.4),false)
  assert.equal(first.visible(-1,-.7,.9),false)
  assert.equal(first.visible(-1,-.7,.02),true)
  assert.equal(first.visible(-.4,-.3,.8),true)
  assert.equal(map.fill(xyz,null,first.visible).n,1)
  step(2,[0,0,0,Math.PI])
  const reverse=nearField(map)
  assert.ok(reverse.eye[0]>1 && reverse.eye[1]>0 && reverse.target[0]<0)
  assert.equal(map.fill(xyz,null,reverse.visible).n,1)
  assert.equal(map.count,2)
  assert.equal(map.fill(xyz,new Uint8Array(9)).n,2)
  step(3,[.4,.2,.1,Math.PI/2])
  const turn=nearField(map)
  assert.ok(turn.eye[1]<-.9 && turn.eye[0]>1 && turn.target[1]>.2)
  assert.equal(turn.visible(.4,3.6,.6),true)
  assert.equal(turn.visible(.4,3.9,.6),false)
})

test('oblique camera follows behind the robot through a turn and looks ahead of it',()=>{
  for(const a of [0,Math.PI/2,-Math.PI/2,Math.PI]) {
    const {eye,target}=followPose({pose:[5,-8,1,a],center:[5,-8]})
    const along=([x,y])=>(x-5)*Math.cos(a)+(y+8)*Math.sin(a)
    assert.ok(along(eye)<-2 && eye[2]>3)
    assert.ok(along(target)>.4 && target[2]<1.3)
  }
})

test('Quest can use in-tab motor frames without a poll and respects SDK suspension and expiry',()=>{
  const q=Array(12).fill(.25)
  const frame={time:900,q}
  assert.deepEqual(driveJoints(null,0,frame,1000).joints,{q,age:100})
  assert.equal(driveJoints({paused:true},0,frame,1000).joints,null)
  assert.equal(driveJoints(null,0,frame,3900).joints,null)
  const low={fresh:true,age_ms:750,joints_rad:q}
  assert.equal(driveJoints(low,110,{...frame,q:[1,2]},1000).joints.age,860)
  assert.equal(driveJoints(low,110,frame,1000).joints.age,100)
  assert.equal(rigFeedback({legacy:true}).notice,'请刷新电脑驾驶页')
})

test('live rig accepts only twelve fresh joint angles and does not synthesize missing posture',()=>{
  const q=Array(4).fill([0,.71,-1.56]).flat()
  const low={joints_rad:q,fresh:true,age_ms:200}
  const joints=jointSample(low,150)
  assert.deepEqual(joints,{q,age:350})
  assert.equal(jointSample({...low,paused:true},10),null)
  assert.equal(jointSample({...low,joints_rad:q.slice(1)},10),null)
  assert.equal(jointSample(low,2800),null)
  const info={connected:true,age_ms:80,rpy_deg:[10,-15,167],joints}
  assert.deepEqual(rigFeedback(info).q,q)
  assert.ok(Math.abs(rigFeedback(info).rpy[0]-Math.PI/18)<1e-6)
  assert.ok(Math.abs(rigFeedback(info).rpy[2]-167*Math.PI/180)<1e-6)
  assert.equal(rigFeedback({...info,age_ms:900}).rpy,null)
  assert.equal(rigFeedback({...info,joints:{q,age:3010}}).q,null)
  assert.equal(rigFeedback({...info,connected:false}).q,null)
})

function observed(rows,lag=0,frame=new Uint8ClampedArray(320*180*4)) {
  const bytes=Buffer.from(new Int16Array(rows.flat()).buffer).toString('base64')
  return decodeCloud(encodeCloud(bytes,pose,1,100,frame,lag),110)
}

test('at capacity, a scan can refresh the next oldest cell between evictions without losing RGB',()=>{
  const map=localMap(), frame=new Uint8ClampedArray(320*180*4)
  frame.set([12,89,240,255])
  const row=i=>[1010+i%100*50,10+Math.floor(i/100)%100*50,10+Math.floor(i/10000)*50,i===1?0:-1]
  let stamp=0
  const put=rows=>map.put({...observed(rows,0,frame),stamp:++stamp,echo:stamp*200})
  for (let i=0;i<map.capacity;i+=1500) {
    put(Array.from({length:Math.min(map.capacity-i,1500)},(_,j)=>row(i+j)))
  }
  assert.equal(map.count,map.capacity)
  put([row(map.capacity),[...row(1).slice(0,3),-1],row(map.capacity+1)])
  assert.equal(map.count,map.capacity)
  const first=[]
  map.forEachVisible((x,y,z)=>x<1.2 && y<.05 && z<.05,p=>first.push([Math.round(p.x*1000),p.r,p.g,p.b]))
  assert.deepEqual(first,[[1160,0,0,0],[1060,12,89,240]])
  // A dense display index must resolve collisions without merging distinct cells.
  const xyz=new Float32Array(map.capacity*3), reference=voxelGrid()
  reference.accumulate(xyz.subarray(0,map.fill(xyz).n*3))
  const paint=nearCloud(T,map,xyz,voxelLayer(new T.Scene()),cellSize)
  assert.deepEqual(paint(null),{n:reference.length/3,colored:1})
  assert.deepEqual(xyz.subarray(0,reference.length),reference.xyz)
})

test('near voxels keep the original grid and fuse only valid camera samples in linear light',()=>{
  const map=localMap(), scene=new T.Scene(), xyz=new Float32Array(map.capacity*3)
  const paint=nearCloud(T,map,xyz,voxelLayer(scene),cellSize)
  const mesh=scene.children[0], uniforms=mesh.material.uniforms
  const frame=new Uint8ClampedArray(320*180*4)
  frame.set([255,0,0,255, 0,0,255,255, 128,128,128,255])
  // Different 5 cm cells share the first 6.5 cm voxel. Missing samples
  // must not suppress a later colour, and black is distinct from missing.
  const rows=[[1960,10,30,-1],[2005,10,30,0],[2005,10,30,0],[1960,55,30,1],
    [2130,10,30,3],[2240,10,30,-1],[-600,10,30,2],[3600,10,30,0]]
  assert.ok(map.put(observed(rows,0,frame)))
  const {visible}=nearField(map)
  const plain=voxelGrid(), count=map.fill(xyz,null,visible).n
  plain.accumulate(xyz.subarray(0,3*count))
  assert.deepEqual(paint(visible),{n:4,colored:3})
  const {cellRGB,cellCenter}=mesh.geometry.attributes
  assert.equal(uniforms.useRGB.value,true)
  assert.deepEqual(cellCenter.array.subarray(0,12),plain.xyz)
  assert.deepEqual(cellRGB.array.subarray(0,6),new Float32Array([2/3,0,1/3,0,0,0]))
  assert.equal(cellRGB.array[6],-1)
  assert.ok(Math.abs(cellRGB.array[9]-.21586)<.00001)
  // The wider camera reuses the positions buffer, but never changes history.
  map.fill(xyz,new Uint8Array(xyz.length))
  assert.deepEqual(paint(visible),{n:4,colored:3})
  assert.deepEqual(cellCenter.array.subarray(0,12),plain.xyz)
  assert.equal(map.count,7)
  map.clear()
  assert.ok(map.put(observed([[1960,10,30,-1]])))
  assert.deepEqual(paint(visible),{n:1,colored:0})
  assert.equal(uniforms.useRGB.value,false)
  assert.equal(mesh.geometry.instanceCount,1)
  map.clear()
  assert.ok(map.put(observed([[1960,10,30,-1],[2100,10,30,3]])))
  assert.deepEqual(paint(visible),{n:2,colored:1})
  assert.equal(cellRGB.array[0],-1)
  assert.deepEqual(cellRGB.array.subarray(3,6),new Float32Array(3))
})

test('latest returns measure from the body shell and keep the exact nearest video pixel',()=>{
  const scan=observed([[680,0,40,1],[300,0,430,5],[820,0,1350,5],[1825,0,420,81],
    [1125,0,310,57301],[0,500,600,-1],[0,-1350,310,-1],[-625,0,220,-1]])
  const {hits,nearest,conflict}=proximity(scan,null,220)
  assert.equal(hits.length,5)
  assert.ok(Math.abs(nearest.front.d-.6)<1e-5)
  assert.equal(nearest.front.pixel,57301)
  assert.deepEqual(['front','left','right','rear'].map(k=>nearest[k].level),[2,3,1,3])
  assert.equal(conflict,false)
  assert.equal(nearest.rear.pixel,undefined)
  const hidden=observed([[720,0,420,-1],[915,0,330,131]])
  assert.equal(proximity(hidden,null,115).nearest.front.pixel,undefined)
  assert.deepEqual(proximity(observed([[540,0,0,2]]),null,110).nearest,{})
})

test('sweeps follow accepted jog speed and direction, including reverse and rotating tips',()=>{
  const jog={vr:true,command:'forward+turn-left',speeds:[.48,.1,.85]}
  const left=previewMotion(jog)
  assert.deepEqual(left,[.48,.85])
  for(const extra of [{vr:false},{stopping:true},{command:'stop'},{speeds:null}])
    assert.equal(previewMotion({...jog,...extra}),null)
  const turn=observed([[630,540,440,1]])
  assert.equal(proximity(turn,left,110).conflict,true)
  assert.equal(proximity(turn,[.48,-.85],110).conflict,false)
  assert.equal(proximity(turn,[.48,0],110).conflict,false)
  const rear=observed([[-980,0,290,-1]])
  assert.equal(proximity(rear,[-.48,0],110).conflict,true)
  assert.equal(proximity(rear,[-.12,0],110).conflict,false)
  assert.equal(proximity(observed([[270,385,420,-1]]),[0,.85],110).conflict,true)
})

test('no proximity indication from expired or old-format packets, even with a dense map',()=>{
  const scan=observed([[580,0,400,9]],300)
  assert.ok(proximity(scan,[.12,0],799).conflict)
  assert.equal(proximity(scan,[.12,0],800),null)
  scan.data.setUint16(48,0,true)
  assert.equal(proximity(decodeCloud(scan.data.buffer,101),null,102),null)
})

test('immersive mode draws a live spatial scene and releases it when the scan expires',async t=>{
  let now=100
  t.mock.method(performance,'now',()=>now)
  const channel={readyState:'open',send(){}}, info={connected:true}
  const view=chaseView(async()=> (_,xr)=>xr?{world:'3d',n:1}:{canvas:'flat',n:1})
  view.attach(channel)
  view.toggle(true)
  await Promise.resolve()
  channel.onmessage({data:packet(100)})
  assert.equal(view.canvas,'flat')
  view.update(info,{environmentBlendMode:'alpha-blend'})
  assert.equal(view.spatial.world,'3d')
  assert.equal(view.canvas,undefined)
  now=1700
  view.tick(true)
  assert.equal(view.spatial,null)
  assert.equal(view.risk,undefined)
  channel.onmessage({data:packet(now,2)})
  assert.equal(view.spatial.world,'3d')
  view.update(info,null)
  assert.equal(view.canvas,'flat')
})

test('orbit keeps the moving robot centered through 260 degrees, with native stereo separation',()=>{
  const orbit=orbitCamera(T), frame=new T.Matrix4(), head=new T.Matrix4()
  const pose=[4,5,.1,Math.PI/2]
  const path=[[0,30],[45,75],[130,130],[155,130],[154,129],[90,65],[0,-25],
    [-90,-115],[-130,-130],[-160,-130],[-170,-130],[-169,-129]]
  for (const [angle,expected] of path) {
    head.makeRotationFromEuler(new T.Euler(.16,.7+angle*Math.PI/180,.12,'YXZ')).setPosition(1,1.6,2)
    const {yaw,radius}=orbit.place(frame,head,pose)
    assert.equal(Math.round(yaw),expected)
    const world=frame.clone().multiply(head)
    const aim=new T.Vector3(0,0,-radius).applyMatrix4(world)
    assert.ok(aim.distanceTo(new T.Vector3(pose[0],pose[1],pose[2]+.27))<1e-6)
    const eyes=[-.033,.033].map(x=>new T.Vector3(x,0,0).applyMatrix4(world))
    assert.ok(Math.abs(eyes[0].distanceTo(eyes[1])-.066)<1e-6)
    pose[0]+=.2
    pose[3]+=.3
  }
})

test('turning back after a full turn or an overextended grip moves the camera immediately',()=>{
  const orbit=orbitCamera(T), frame=new T.Matrix4(), head=new T.Matrix4()
  const at=(deg,x=0,pressed=false)=>orbit.place(frame,head.makeRotationY(deg*Math.PI/180),pose,{x,y:0,z:0},pressed).yaw
  for (const sign of [1,-1]) {
    orbit.reset()
    for (const a of [0,80,160,240,320,360,440,520,600,680,720]) at(a*sign)
    assert.equal(Math.round(at(719*sign)),129*sign)
    orbit.reset()
    at(0)
    at(0,0,true)
    assert.equal(at(0,.8*sign,true),130*sign)
    assert.equal(Math.round(at(0,.75*sign,true)),118*sign)
    assert.equal(Math.round(at(0)),118*sign)
  }
})

test('right grip adjusts angle and range without a view switch, reset restores an external camera',()=>{
  const orbit=orbitCamera(T), frame=new T.Matrix4(), head=new T.Matrix4()
  const at=(pressed,x=0,y=0,z=0)=>orbit.place(frame,head,pose,{x,y,z},pressed)
  const start=at(false)
  assert.ok(orbit.eye.x<0 && orbit.eye.z>1 && start.radius>1)
  at(true)
  const drag=at(true,.25,.1,-.15)
  assert.equal(drag.yaw,90)
  assert.ok(drag.pitch>start.pitch && drag.radius<start.radius && drag.radius>1)
  assert.deepEqual(at(false),{...drag,adjusting:false})
  orbit.release()
  assert.deepEqual(at(true,.5,.3,.1),{...drag,adjusting:false})
  head.makeRotationY(.92).setPosition(.5,1,2)
  orbit.reset()
  assert.deepEqual(at(false),start)
})

test('orbiting and recentering retain accumulated voxels behind the robot and earlier RGB',()=>{
  const map=localMap(), scene=new T.Scene(), orbit=orbitCamera(T)
  const paint=nearCloud(T,map,new Float32Array(map.capacity*3),voxelLayer(scene,orbit),cellSize)
  const sample=observed([[-2400,0,350,0]])
  assert.ok(map.put(sample))
  assert.ok(map.put({...observed([[1700,0,500,-1]]),stamp:2,echo:200}))
  const shape=scene.children[0].geometry
  const frame=new T.Matrix4(), head=new T.Matrix4()
  for (const angle of [0,1.8,-.2]) {
    orbit.place(frame,head.makeRotationY(angle),map.pose)
    assert.deepEqual(paint(null),{n:2,colored:1})
    assert.ok(shape.attributes.cellCenter.array[0]<-2)
    assert.equal(map.count,2)
  }
  orbit.reset()
  assert.deepEqual(paint(null),{n:2,colored:1})
})

test('right pointer independently moves both windows, ignores lost tracking and saves only on release',()=>{
  const ray=(x,y)=>new T.Matrix4().makeTranslation(x,y,0).elements
  let saved, count=0
  const drag=windowDrag(null,p=>{saved=structuredClone(p);count++})
  for (const sign of [-1,1]) {
    const start=ray(sign*.59,-.29)
    drag.sample(start,false)
    drag.sample(start,true)
    drag.sample(ray(sign*.52,.23),true)
    drag.sample(ray(sign*.52,.23),false)
  }
  assert.equal(count,2)
  assert.deepEqual(windowDrag(saved).places,saved)
  assert.ok(saved.every(p=>p.y>.22))
  drag.sample(ray(.52,.23),true)
  drag.sample(ray(-.52,.23),true)
  assert.deepEqual(drag.places,saved)
  drag.sample(null,true)
  drag.sample(ray(-.52,.23),true)
  drag.sample(ray(0,0),false)
  assert.deepEqual(drag.places,saved)
  assert.equal(count,2)
  assert.equal(drag.sample(ray(.52,.23),false).active,1)
  drag.sample(ray(.52,.23),true)
  drag.sample(ray(.5,-.23),true)
  drag.sample(ray(.5,-.23),false)
  assert.ok(drag.places[1].y<0)
  assert.equal(count,3)
})

test('headset window survives opaque VR and the bottom guide follows the active layout',t=>{
  const old=globalThis.document
  t.after(()=>{if (old) globalThis.document=old; else delete globalThis.document})
  globalThis.document={createElement(){
    const labels=[]
    const ctx={fillRect(){},beginPath(){},roundRect(){},fill(){},
      fillText(text){labels.push(text)},clearRect(x,y){if (x && y) labels.push('[transparent]')}}
    return {labels,getContext:()=>ctx}
  }}
  const vr=surround(T)
  function render(room,layout,help=true,tracking={},input={}) {
    vr.scene.traverse(o=>{
      const canvas=o.material?.map?.image
      if (canvas) canvas.labels.length=0
    })
    vr.update({pose:{transform:{matrix:new T.Matrix4().elements}},
      view:{map:{},spatial:{n:10,world:new T.Group(),sight:{eye:new T.Vector3(),target:new T.Vector3()}},
        risk:{conflict:true}},live:true,leftTracked:true,rightTracked:true,...tracking,
      control:{layout,snapshot:()=>({label:'未启用',brakeReady:true,triggerUp:true,...input})},room,help})
    const texts=[]
    vr.scene.traverseVisible(o=>{
      const canvas=o.material?.map?.image
      if (canvas) texts.push(...canvas.labels)
    })
    return texts.join(' ')
  }
  const opaque=render(false,'single')
  assert.match(opaque,/头显实景.*头显透视未开启/)
  assert.match(opaque,/左杆 ↔ 转向 Y 起立 X 趴下 左扳机 制动/)
  const ar=render(true,'dual')
  assert.ok(ar.includes('头显实景 [transparent]'))
  assert.doesNotMatch(ar,/未开启/)
  assert.match(ar,/右杆 ↔ 转向 A 起立 X 趴下 右手 B 制动/)
  assert.match(render(true,'dual',false),/短按右杆 展开按键/)
  const lost={rightTracked:false}
  const backup=render(true,'dual',false,lost)
  assert.match(backup,/右手丢失.*左扳机制动.*预测路径有障碍/)
  assert.match(backup,/预测路径有障碍.*左扳机制动.*松键回中/)
  assert.doesNotMatch(backup,/B 制动|短按右杆/)
  assert.match(render(true,'dual',true,lost),/左扳机制动/)
  assert.match(render(true,'dual',true,lost,{triggerUp:false}),/先松开左扳机/)
  assert.match(render(true,'dual',true,lost,{brakeReady:false}),/电脑停止/)
  assert.match(render(true,'dual',true,{leftTracked:false,rightTracked:false}),/双手丢失.*电脑停止/)
  assert.match(render(true,'dual',true,{leftTracked:false}),/左手丢失.*右手 B 制动/)
  assert.match(render(true,'dual'),/右手 B 制动/)
})

test('a short outage hides the stale scan and resumes with the same map on a fresh echo',async t=>{
  let now=100
  t.mock.method(performance,'now',()=>now)
  const sent=[], channel={readyState:'open',send:v=>sent.push(v)}
  const view=chaseView(async()=>()=>({canvas:'render',n:4,colored:1}))
  view.attach(channel)
  view.toggle(false)
  assert.equal(sent.length,0)
  view.toggle(true)
  await Promise.resolve()
  assert.ok(view.requested)
  assert.equal(view.canvas,undefined)
  channel.onmessage({data:packet(90)})
  assert.equal(view.canvas,undefined)
  channel.onmessage({data:packet(100)})
  assert.equal(view.canvas,'render')
  assert.ok(view.risk.nearest.front)
  assert.ok(view.nearby)
  assert.match(view.label,/RGB 覆盖 25%/)
  assert.match(view.label,/航向 0°/)
  view.toggleMap()
  assert.match(view.label,/RGB/)
  view.toggleMap()
  assert.match(view.label,/航向 0°/)
  assert.equal(view.map.count,1)
  now=245
  view.update({connected:true,age_ms:22,motion:[.12,0]})
  now=300
  view.tick(true)
  assert.deepEqual(sent,['100','300'])
  now=1100
  view.update({connected:true,age_ms:22})
  assert.equal(view.risk,null)
  assert.equal(view.canvas,'render')
  now=1650
  view.tick(true)
  assert.equal(sent.at(-1),'1650')
  assert.ok(view.requested && view.recovering)
  assert.match(view.label,/自动重连/)
  assert.equal(view.canvas,undefined)
  assert.equal(view.risk,undefined)
  assert.equal(view.map.count,1)
  channel.onmessage({data:packet(1649,2)})
  channel.onmessage({data:packet(1650,1)})
  assert.equal(view.canvas,undefined)
  channel.onmessage({data:packet(1650,2,[.5,0,0,0])})
  assert.equal(view.canvas,'render')
  assert.equal(view.recovering,false)
  assert.equal(view.map.count,2)
  assert.equal(view.map.pose[0],.5)
  assert.ok(view.risk.nearest.front)
})

test('silent reader gets one restart, then only new requests in the new map are valid',async t=>{
  let now=100
  t.mock.method(performance,'now',()=>now)
  const sent=[], channel={readyState:'open',send:v=>sent.push(v)}
  const view=chaseView(async()=>()=>({canvas:'render'}))
  view.attach(channel)
  view.toggle(true)
  await Promise.resolve()
  channel.onmessage({data:packet(100,50)})
  now=1700
  view.tick(true)
  now=3100
  view.tick(true)
  assert.deepEqual(sent,['100','1700','off'])
  assert.equal(view.map.count,0)
  now=4300
  view.tick(true)
  assert.equal(sent.at(-1),'off')
  now=4500
  view.tick(true)
  channel.onmessage({data:packet(4400,52)})
  assert.equal(view.canvas,undefined)
  assert.equal(sent.at(-1),'4500')
  channel.onmessage({data:packet(4500,1)})
  assert.equal(view.canvas,'render')
  assert.equal(view.recovering,false)
})

test('reader errors back off without extending the deadline, including on initial connection',async t=>{
  let now=100
  t.mock.method(performance,'now',()=>now)
  const sent=[], channel={readyState:'open',send:v=>sent.push(v)}
  const view=chaseView(async()=>()=>({canvas:'render'}))
  view.attach(channel)
  view.toggle(true)
  await Promise.resolve()
  for (const delay of [1000,2000,4000,4000]) {
    channel.onmessage({data:'unavailable'})
    assert.ok(view.recovering)
    const n=sent.length
    now+=delay-1
    view.tick(true)
    channel.onmessage({data:'unavailable'})
    assert.equal(sent.length,n)
    now++
    view.tick(true)
    assert.equal(sent.at(-1),String(now))
  }
  channel.onmessage({data:'unavailable'})
  now=14101
  view.tick(true)
  assert.equal(sent.at(-1),'off')
  assert.equal(view.requested,false)
  assert.equal(view.recovering,false)
  channel.onmessage({data:packet(now)})
  assert.equal(view.canvas,undefined)
})

test('cancel, video loss, disconnect or a channel change ends recovery even with late packets',async t=>{
  let now=100
  t.mock.method(performance,'now',()=>now)
  for(const end of [v=>v.toggle(true),v=>v.tick(false),v=>v.update({connected:false}),v=>v.attach(null),v=>v.cancel()]){
    const sent=[], channel={readyState:'open',send:v=>sent.push(v)}
    const view=chaseView(async()=>()=>({canvas:'render'}))
    view.attach(channel)
    view.toggle(true)
    await Promise.resolve()
    channel.onmessage({data:packet(now)})
    channel.onmessage({data:'unavailable'})
    assert.ok(view.recovering)
    assert.equal(view.canvas,undefined)
    assert.equal(view.risk,undefined)
    end(view)
    assert.equal(sent.at(-1),'off')
    const n=sent.length
    now+=2500
    view.tick(true)
    channel.onmessage?.({data:packet(now,2)})
    assert.equal(view.requested,false)
    assert.equal(view.canvas,undefined)
    assert.equal(sent.length,n)
    view.attach(null)
    assert.equal(channel.onmessage,null)
  }
})

test('desktop starts on demand, avoids congestion and reopens the preview for the headset',async t=>{
  const sends=[], channel={readyState:'open',send:v=>sends.push(v)}
  const pc={createDataChannel(label,options){
    assert.equal(label,'as2-cloud-v1')
    assert.equal(options.maxRetransmits,0)
    return channel
  }}
  let ws, closed=0, busy=true, now=10, callback
  const video={play:async()=>{},requestVideoFrameCallback:fn=>{callback=fn},videoWidth:1280,videoHeight:720}
  const pixels=new Uint8ClampedArray(320*180*4)
  pixels.set([8,120,250],4)
  const context={drawImage(){},getImageData(){return {data:pixels}}}
  const stream={}
  t.mock.method(performance,'now',()=>now)
  const globals={
    document:{createElement:tag=>tag==='video'?video:{getContext:()=>context}},
    location:new URL('http://127.0.0.1:8765/real'),
    WebSocket:class {
      constructor(url){assert.equal(url.href,'ws://127.0.0.1:8765/api/vr/cloud');ws=this}
      send(s){assert.equal(s,'next')}
      close(){closed++}
    },
  }
  for (const [key,value] of Object.entries(globals)){
    const old=Object.getOwnPropertyDescriptor(globalThis,key)
    Object.defineProperty(globalThis,key,{value,configurable:true})
    t.after(()=>old?Object.defineProperty(globalThis,key,old):delete globalThis[key])
  }
  const cleanup=attachCloud(pc,()=>stream,()=>busy)
  t.after(cleanup)
  assert.equal(ws,undefined)
  channel.onmessage({data:'10'})
  ws.onopen()
  const data=JSON.stringify({calibrated:true,projected:point,pose,stamp:'1000000000'})
  ws.onmessage({data})
  assert.equal(sends.length,0)
  now=310
  callback(260)
  busy=false
  ws.onmessage({data})
  assert.equal(sends.length,1)
  const history=localMap(), rgb=new Uint8Array(3)
  history.put(decodeCloud(sends[0],20))
  assert.equal(history.fill(new Float32Array(3),rgb).colored,1)
  assert.deepEqual([...rgb],[8,120,250])
  channel.onmessage({data:'off'})
  assert.equal(closed,1)
  assert.equal(video.srcObject,null)

  const view=chaseView(async()=>()=>({canvas:'render'}))
  const headset={readyState:'open',send:data=>channel.onmessage({data})}
  channel.send=data=>headset.onmessage({data})
  view.attach(headset)
  view.toggle(true)
  await Promise.resolve()
  ws.onopen()
  ws.onmessage({data})
  assert.equal(view.canvas,'render')
  const original=ws
  now+=2000
  view.tick(true)
  assert.equal(ws,original)
  assert.ok(view.recovering)
  now+=1100
  view.tick(true)
  assert.equal(closed,2)
  now+=1500
  view.tick(true)
  assert.notEqual(ws,original)
  ws.onopen()
  ws.onmessage({data})
  assert.equal(view.canvas,'render')
  ws.onclose()
  assert.ok(view.recovering)
  now+=1000
  view.tick(true)
  ws.onopen()
  ws.onmessage({data})
  assert.equal(view.canvas,'render')
  view.cancel()
  assert.equal(video.srcObject,null)
})
