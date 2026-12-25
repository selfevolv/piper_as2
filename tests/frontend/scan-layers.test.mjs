import test from 'node:test'
import assert from 'node:assert/strict'
import {Scene,Vector3} from 'three'
import {effectScope,nextTick,shallowRef} from 'vue'
import {placeCloud,scanScene,scanXYZ} from '../../frontend/navigation/map/scanLayers.js'
import {useAccumulatedCloud} from '../../frontend/navigation/map/useAccumulatedCloud.js'

test('patrol history reuses one snapshot across poses and rejects late data from another session',async t=>{
 const scope=effectScope(),view=shallowRef(null)
 t.after(()=>scope.stop())
 const requests=[]
 t.mock.method(globalThis,'fetch',url=>new Promise(resolve=>requests.push(session=>resolve({
  ok:true,json:()=>({session,data:url,age:1,origin:[0,0,0]})
 }))))
 const {cloud}=scope.run(()=>useAccumulatedCloud(()=>view.value))
 const report=async (session,id,x=0)=>{
  view.value={odomSession:session,accumulation:id,odomToBase:[x,0,0,0]}
  await nextTick()
 }
 await report('first','a')
 await report('second','b')
 assert.equal(requests.length,1)
 requests[0]('first')
 await new Promise(setImmediate)
 assert.equal(cloud.value,null)
 await report('second','b')
 requests[1]('second')
 await new Promise(setImmediate)
 await report('second','b',1)
 assert.equal(requests.length,2)
 assert.deepEqual(cloud.value.odomToBase,[1,0,0,0])
 await report('third','c')
 assert.equal(cloud.value,null)
})

test('accumulated point origin rotates with odom and switching to live clears that transform',()=>{
 const cloud=new Scene()
 // (1,2,3) + (4,5,6) in odom, turned left 90 degrees and translated by (8,9,10).
 placeCloud(cloud,[8,9,10,Math.PI/2],[4,5,6])
 const point=new Vector3(-2,3,-1)
 assert.ok(cloud.localToWorld(point.clone()).distanceTo(new Vector3(-14,19,-1))<1e-6)
 placeCloud(cloud)
 assert.deepEqual(cloud.localToWorld(point.clone()),point)
})

test('SCAN marker is asymmetric about query height and contact comes from the probe',()=>{
 const scene=new Scene(),trace=scanScene(scene)
 trace.cylinders({radius:.39044,up:.1,down:.4,probes:[[.2425,0,.4],[-.2425,0,.4]],hits:[1,0]})
 const group=scene.children.find(g=>g.children.length)
 const [front,,point,rear]=group.children
 assert.equal(front.position.z,-.2425)
 assert.equal(rear.position.z,.2425)
 assert.equal(front.position.y,.25)
 assert.equal(front.geometry.parameters.height,.5)
 assert.equal(point.position.y,.4)
 assert.notEqual(front.material.color.getHex(),rear.material.color.getHex())
 trace.toggle('cylinders',false)
 assert.equal(group.visible,false)
 trace.cylinders(null)
 assert.equal(group.children.length,0)
})

test('decode signed centimetre differences and rotate body coordinates into Three.js',()=>{
 const bytes=Buffer.alloc(12)
 ;[300,-100,50,-400,200,-50].forEach((v,i)=>bytes.writeInt16LE(v,2*i))
 assert.deepEqual([...scanXYZ(bytes.toString('base64'))],[1,.5,-3,-1,0,1])
 assert.throws(()=>scanXYZ('AQ=='))
})

test('failed attempts and A* branches are separate from final tracking',()=>{
 const scene=new Scene(),trace=scanScene(scene)
 const path=Buffer.from([0,0,0,0,0,0,100,0,0,0,0,0]).toString('base64')
 assert.equal(trace.voxels('occupied',path),2)
 assert.equal(trace.voxels('inflated',path),2)
 assert.deepEqual(trace.attempts([{stages:{0:path,1:path,3:path,4:path}}]),
  {nodes:2,branches:1,candidates:1,rejected:1})
 assert.deepEqual(trace.attempts([]),{nodes:0,branches:0,candidates:0,rejected:0})
 trace.dispose()
 assert.ok(scene.children.every(group=>!group.children.length))
})
