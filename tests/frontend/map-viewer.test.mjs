import test from "node:test";
import assert from "node:assert/strict";
import {readLocalMap as read} from '../../frontend/mapping/viewer/localMap.js'
import {mapCloud,previewFrame} from '../../frontend/perception/cloud/pcd.js'
import {gridTransform,gridTrack,drawTrack,trackOccupancy} from '../../frontend/mapping/viewer/surface.js'
import {structureContours} from '../../frontend/navigation/map/structure.js'
import {voxelLayer} from '../../frontend/shared/renderers/voxelLayer.js'
import {mapLayer,trajectory} from '../../frontend/shared/renderers/scene.js'

test('a published static map never silently switches to the unfiltered cloud',async t=>{
  const calls=[]
  t.mock.method(globalThis,'fetch',async url=>{
    calls.push(url)
    return new Response(new Float32Array([1,2,3]))
  })
  assert.deepEqual(await mapCloud('room',1),new Float32Array([1,2,3]))
  await assert.rejects(mapCloud('room',2),/不完整/)
  await mapCloud('final')
  assert.deepEqual(calls,['./maps/static?id=room','./maps/static?id=room','./maps/cloud?id=final'])
})

test('Orin PCL 1.10 voxel I-frame decodes independently on both sides of the origin',()=>{
  // Three occupied voxels encoded on the AS2. Expand the cumulative frequency table.
  const frame=Buffer.alloc(1158)
  frame.write('<PCL-OCT-COMPRESSED>')
  frame.writeUInt32LE(1,20)
  frame[24]=frame[25]=1
  frame.writeBigUInt64LE(3n,27)
  frame.writeDoubleLE(.06,35)
  frame.writeDoubleLE(Math.fround(.001),44)
  for(let i=0;i<6;i++)frame.writeDoubleLE((i<3?-1:1)*1966.08,52+8*i)
  frame.writeBigUInt64LE(32n,100)
  for(let i=0;i<=256;i++)frame.writeUInt32LE(i+(i>=2?13:0)+(i>=129?12:0),108+4*i)
  frame.write('8cc73a9dc80bfa8f969dc3ea2940d1510d7986ff51de',1136,'hex')
  const readFrame=data=>previewFrame('pcl:'+data.toString('base64'))?.xyz??null
  const xyz=new Float32Array([-.09,-.15,-.21,.03,.03,.03,.09,.15,.21])
  assert.deepEqual(readFrame(frame),xyz)
  assert.equal(previewFrame('pcl:'+frame.toString('base64')).step,.06)
  assert.equal(readFrame(frame.subarray(0,-1)),null)
  for(const index of [0,24,25,26,34,107,108,1135]){
    const bad=Buffer.from(frame)
    bad[index]^=255
    assert.equal(readFrame(bad),null)
  }
  assert.deepEqual(readFrame(frame),xyz)
  assert.deepEqual(previewFrame('A'.repeat(16)).xyz,new Float32Array(3))
  assert.equal(previewFrame('A'.repeat(16)).step,0)
})

test('measured cells retain resolution and raw XYZ shares the simulation grid',()=>{
  const layer=mapLayer({})
  const objects=layer.scene.children
  const cells=objects.find(o=>o.isMesh)
  const g=cells.geometry,u=cells.material.uniforms
  g.computeBoundingBox()
  assert.deepEqual(g.boundingBox.min.toArray(),[-.5,-.5,-.5])
  assert.deepEqual(g.boundingBox.max.toArray(),[.5,.5,.5])
  let buffer
  layer.cut(1.5)
  for(const [step,x] of [[.06,[-1,0,4]],[.48,[0]],[.12,[-3,-1,0,1]]]){
    const xyz=Float32Array.from(x.flatMap(i=>[i+.5,.5,.5]),v=>v*step)
    layer.paint(xyz,step)
    assert.ok(cells.visible)
    assert.equal(g.instanceCount,x.length)
    buffer ??= g.attributes.cellCenter.array
    assert.equal(g.attributes.cellCenter.array,buffer)
    assert.deepEqual(buffer.subarray(0,g.instanceCount*3),xyz)
    assert.equal(u.cellSize.value,step)
    assert.equal(u.ceiling.value,1.5)
    assert.ok(u.heights.value.y>u.heights.value.x)
  }
  layer.cut(null)
  assert.equal(u.ceiling.value,Infinity)
  const xyz=new Float32Array([0,0,0,.01,.02,.03,-.01,0,0])
  const rgb=new Float32Array([1,0,0,0,0,1,0,1,0])
  layer.paint(xyz,0,rgb)
  assert.ok(cells.visible&&u.useRGB.value)
  assert.equal(u.cellSize.value,.065)
  assert.equal(g.instanceCount,2)
  assert.deepEqual(g.attributes.cellCenter.array.subarray(0,6),
    new Float32Array([.0325,.0325,.0325,-.0325,.0325,.0325]))
  assert.deepEqual(g.attributes.cellRGB.array.subarray(0,6),new Float32Array([1,0,0,0,1,0]))
  layer.paint(xyz,.06)
  assert.equal(u.useRGB.value,false)
  layer.paint()
  assert.ok(!cells.visible)
})

test('voxel uploads include pending scans and rebuild after growth or reset',()=>{
  let g
  const layer=voxelLayer({add:mesh=>{g=mesh.geometry}})
  const cells=Float32Array.from({length:27},(_,i)=>i+1)
  const draw=(n,offset)=>{
    layer.paint(cells.subarray(0,n),.065,offset)
    return g.attributes.cellCenter
  }
  const a=draw(15,0)
  a.onUploadCallback()
  draw(18,15)
  assert.deepEqual(a.updateRanges,[{start:15,count:3}])
  draw(24,18)
  assert.deepEqual(a.updateRanges,[{start:15,count:9}])
  assert.deepEqual(a.array,cells.subarray(0,24))
  const b=draw(27,24)
  assert.notEqual(b,a)
  assert.deepEqual(b.array.subarray(0,27),cells)
  assert.deepEqual(b.updateRanges,[{start:0,count:27}])
  layer.paint(new Float32Array([3,2,1]),.065)
  assert.equal(g.instanceCount,1)
  assert.deepEqual(b.updateRanges,[{start:0,count:3}])
  assert.deepEqual([...b.array.subarray(0,3)],[3,2,1])
})

async function fixture() {
  const header = new TextEncoder().encode("ply\nformat binary_little_endian 1.0\nelement vertex 1\n" +
    "property float x\nproperty float y\nproperty float z\nend_header\n");
  const bytes = new Uint8Array(header.length+12);
  bytes.set(header);
  const map_sha256 = Buffer.from(await crypto.subtle.digest("SHA-256", bytes)).toString("hex");
  const poses = [1,2].map(stamp_ns => ({stamp_ns, stage:"localize", rmse_m:.01, overlap:.98,
    map_T_sensor:[[1,0,0,0],[0,1,0,0],[0,0,1,0],[0,0,0,1]]}));
  return [bytes.buffer, {method:"local_3d_icp", map_points:1, map_scans:0, localized:2, map_sha256, poses}];
}
test("local reference can contain only localization frames", async () => {
  const [buf, meta] = await fixture();
  assert.equal((await read(buf, meta)).points.length, 3);
  await assert.rejects(read(buf.slice(1), meta), /格式/);
  new Uint8Array(buf)[buf.byteLength-1] = 1;
  await assert.rejects(read(buf, meta), /校验/);
});
test("reject duplicate device times and invalid poses", async () => {
  const [buf, meta] = await fixture();
  meta.poses[1].stamp_ns = 1;
  await assert.rejects(read(buf, meta), /设备时间/);
  meta.poses[1].stamp_ns = 2;
  meta.poses[1].map_T_sensor[1][3] = NaN;
  await assert.rejects(read(buf, meta), /定位帧/);
});
test("FAST-LIO mapping frames need no invented ICP residual", async () => {
  const [buf, meta] = await fixture();
  Object.assign(meta,{method:"fast_lio",map_scans:2,localized:0});
  meta.poses.forEach(p=>Object.assign(p,{stage:"map",rmse_m:null,overlap:null}));
  assert.equal((await read(buf, meta)).lio, true);
  meta.poses[1].stage = "localize";
  await assert.rejects(read(buf,meta),/定位帧/);
});
test("hybrid replay separates mapping poses and localized scans", async () => {
  const [buf,meta] = await fixture();
  Object.assign(meta,{method:"fast_lio_icp",map_scans:1,localized:1});
  Object.assign(meta.poses[0],{stage:"map",rmse_m:null,overlap:null});
  assert.equal((await read(buf,meta)).lio,true);
  meta.poses[1].rmse_m = null;
  await assert.rejects(read(buf,meta), /定位帧/);
});

test('rotated map picks and overlays agree at native and zoomed scales',()=>{
  const grid={origin:[3,-2],height:100,resolution:0.1,yaw:Math.PI/2}
  for(const [view,x,y] of [[gridTransform(grid),20,90],[gridTransform(grid,5,70,3),11,67]]){
    const [u,v]=view.toCanvas([2,0])
    assert.ok(Math.hypot(u-x,v-y)<1e-10)
    const [a,b]=view.toMap(x,y)
    assert.ok(Math.hypot(a-2,b)<1e-10)
  }
})

test('measured map trajectory keeps XYZ in point-cloud space and applies grid yaw only in 2D',()=>{
  const track3d=[[2,0,-.5],[1,1,1.25],[1,1,2]]
  const grid={origin:[3,-2],height:100,resolution:.1,yaw:Math.PI/2,
    track:track3d.map(p=>p.slice(0,2)),track3d}
  const lines=[],noop=()=>{}
  const ctx={lineTo:(x,y)=>lines.push([Math.round(x),Math.round(y)]),
    arc:noop,fill:noop,stroke:noop,beginPath:noop}
  drawTrack(ctx,gridTrack(grid,2),gridTransform(grid).toCanvas,'blue')
  assert.deepEqual(lines,[[20,90],[30,80],[30,80]])

  const objects=[]
  const show=trajectory({add:(...items)=>objects.push(...items)},0x57e4ff)
  const [line,marker]=objects
  show(gridTrack(grid,3))
  const xyz=o=>Array.from(o.geometry.attributes.position.array.slice(0,o.geometry.drawRange.count*3))
  assert.deepEqual(xyz(line),track3d.flat())
  assert.deepEqual(xyz(marker),track3d.at(-1))
  show([])
  assert.ok(objects.every(o=>!o.visible))
  show(gridTrack(grid,3))
  assert.deepEqual(xyz(line),track3d.flat())
  show(gridTrack({track:grid.track},3))
  assert.ok(objects.every(o=>!o.visible))
})

test('missing heights or invalid samples do not generate a flat or bridged 3D trajectory',()=>{
  for(const track3d of [null,[[1,2]],[[1,2,null]],[[1,2,3],null,[3,4,5]],[[1,2,NaN]]]){
    const grid={track:[[1,2]],track3d}
    assert.deepEqual(gridTrack(grid,3),[])
    assert.deepEqual(gridTrack(grid,2),grid.track)
  }
})

test('trajectory occupancy uses map yaw, excludes outside points and counts repeat visits',()=>{
  const grid={origin:[2,3],yaw:Math.PI/2,resolution:.5,width:2,height:2,pixels:[254,0,127,254]}
  assert.equal(trackOccupancy(grid),null)
  grid.track=[[1.75,3.75],[1.75,3.75],[1.25,3.25],[1.75,3.25],[2.25,3.25]]
  assert.deepEqual(trackOccupancy(grid),{occupied:2,inside:4})
  assert.equal(trackOccupancy({...grid,pixels:[]}),null)
})

test('structure lines respect rotated grid coordinates and an observed doorway',()=>{
  const grid={width:64,height:12,resolution:.05,origin:[2,-4],yaw:Math.PI/3,pixels:new Uint8Array(64*12).fill(254)}
  const {toMap}=gridTransform(grid)
  const xyz=[]
  for(let x=0;x<64;x++){
    if(x<24||x>=40)grid.pixels[2*64+x]=0
    const xy=toMap(x+.5,9.5)
    for(let h=0;h<12;h++)xyz.push(...xy,h*.2+.05)
  }
  const {lines}=structureContours(grid,xyz)
  assert.ok(lines.some(([x,,u])=>Math.max(x,u)<24))
  assert.ok(lines.some(([x,,u])=>Math.min(x,u)>=40))
  for(const [x,y,u,v] of lines){
    assert.ok(Math.abs(y-9.5)<1 && Math.abs(v-9.5)<1)
    assert.ok(Math.max(x,u)<24||Math.min(x,u)>=40)
  }
})

test('separate raised surfaces survive a dense ceiling without covering the aisle',()=>{
  const width=54,height=32
  const grid={width,height,resolution:.05,origin:[-1,2],yaw:.38,pixels:new Uint8Array(width*height).fill(254)}
  const {toMap}=gridTransform(grid),xyz=[]
  for(let y=0;y<height;y++)for(let x=0;x<width;x++){
    const xy=toMap(x+.5,y+.5)
    xyz.push(...xy,.025,...xy,2.725,...xy,2.775)
    if(y<6||y>=26||x<6||x>=48||(x>=22&&x<32))continue
    grid.pixels[(height-1-y)*width+x]=0
    xyz.push(...xy,x<22?.775:.475)
  }
  const before=grid.pixels.slice()
  const {objects}=structureContours(grid,xyz)
  assert.equal(objects.length,2)
  const [left,right]=objects.sort((a,b)=>a.x-b.x)
  assert.ok(left.x+left.w/2<=22&&right.x-right.w/2>=32)
  assert.ok(Math.abs(left.elevation-.75)<1e-6&&Math.abs(right.elevation-.45)<1e-6)
  assert.deepEqual(grid.pixels,before)
})
