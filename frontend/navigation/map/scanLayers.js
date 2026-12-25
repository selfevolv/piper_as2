import * as THREE from 'three'
import {Line2} from 'three/addons/lines/Line2.js'
import {LineGeometry} from 'three/addons/lines/LineGeometry.js'
import {LineMaterial} from 'three/addons/lines/LineMaterial.js'

// The accumulated cloud stays in odom. Move the object, not every point,
// when a new robot pose arrives. A live scan is already in base_footprint.
export function placeCloud(object,[tx,ty,tz,yaw]=[0,0,0,0],[x,y,z]=[0,0,0]){
 object.rotation.y=yaw
 object.position.set(-y,z,-x).applyQuaternion(object.quaternion)
 object.position.x-=ty
 object.position.y+=tz
 object.position.z-=tx
}

// The bridge encodes the first point followed by signed centimetre deltas.
// Convert ROS forward/left/up to Three.js -Z/-X/+Y.
export function scanXYZ(data){
 if(!data)return new Float32Array()
 const raw=atob(data)
 if(raw.length%6)throw Error('Invalid SCAN XYZ payload')
 const xyz=new Float32Array(raw.length/2),p=new Int16Array(3)
 for(let i=0,j=0;i<raw.length;i+=6,j+=3){
  for(let k=0;k<3;k++)p[k]+=raw.charCodeAt(i+2*k)|(raw.charCodeAt(i+2*k+1)<<8)
  xyz[j]=-p[1]/100;xyz[j+1]=p[2]/100;xyz[j+2]=-p[0]/100
 }
 return xyz
}

export function scanScene(scene){
 const groups={}
 for(const key of ['occupied','inflated','search','trials','cylinders']){
  groups[key]=new THREE.Group()
  scene.add(groups[key])
 }
 function clear(group){
  for(const child of group.children){
   child.geometry.dispose()
   child.material.dispose()
   child.dispose?.()
  }
  group.clear()
 }
 function draw(group,xyz,color,opacity,size){
  if(xyz.length<(size?3:6))return
  const style={color,transparent:true,opacity,depthWrite:false,depthTest:false}
  const obj=size?new THREE.Points(
   new THREE.BufferGeometry().setAttribute('position',new THREE.BufferAttribute(xyz,3)),
   new THREE.PointsMaterial({...style,size})):
   new Line2(new LineGeometry().setPositions(xyz),new LineMaterial({...style,linewidth:2.5}))
  obj.renderOrder=size?1:2
  group.add(obj)
 }
 return {
  toggle(key,on){groups[key].visible=on},
  dispose(){Object.values(groups).forEach(clear)},
  cylinders(model){
   const group=groups.cylinders
   clear(group)
   if(!model)return
   const {radius,up,down,probes,hits}=model
   // SCAN self_inflation marker extends from probe Z - down to Z + up.
   // Occupancy comes only from the two native buffer queries at probe Z.
   probes.forEach(([x,y,z],i)=>{
    const color=hits[i]===1?0xff3455:hits[i]===0?0x52fbd5:0xffb03d
    const shell=new THREE.Mesh(new THREE.CylinderGeometry(radius,radius,up+down,64),
     new THREE.MeshBasicMaterial({color,transparent:true,opacity:.12,depthWrite:false,side:THREE.DoubleSide}))
    shell.position.set(-y,z+(up-down)/2,-x)
    group.add(shell)
    const lines=[]
    for(let j=0;j<64;j++){
     const point=(k,h)=>[-y+radius*Math.cos(k*Math.PI/32),h,-x+radius*Math.sin(k*Math.PI/32)]
     for(const h of [z-down,z+up])lines.push(...point(j,h),...point(j+1,h))
     if(j%8===0)lines.push(...point(j,z-down),...point(j,z+up))
    }
    const edge=new THREE.LineSegments(new THREE.BufferGeometry().setAttribute('position',
     new THREE.Float32BufferAttribute(lines,3)),new THREE.LineBasicMaterial({color,transparent:true,opacity:.9,depthTest:false}))
    edge.renderOrder=4
    group.add(edge)
    const probe=new THREE.Mesh(new THREE.SphereGeometry(.035,16,12),
     new THREE.MeshBasicMaterial({color,transparent:true,depthTest:false}))
    probe.position.set(-y,z,-x)
    probe.renderOrder=5
    group.add(probe)
   })
  },
  voxels(key,data){
   const group=groups[key]
   clear(group)
   const xyz=scanXYZ(data)
   if(!xyz.length)return 0
   if(key==='inflated')draw(group,xyz,0xff953e,.13,.042)
   else{
    // SCAN's AS2 profile uses 5 cm voxels. Leave a small gap between them.
    const mesh=new THREE.InstancedMesh(new THREE.BoxGeometry(.044,.044,.044),
     new THREE.MeshBasicMaterial({transparent:true,opacity:.5,depthWrite:false}),xyz.length/3)
    const m=new THREE.Matrix4(),color=new THREE.Color()
    const low=new THREE.Color(0x9f4666),high=new THREE.Color(0xff7583)
    // SCAN also marks ground returns occupied. Height is a colour scale only.
    for(let i=0;i<xyz.length;i+=3){
     mesh.setMatrixAt(i/3,m.makeTranslation(xyz[i],xyz[i+1],xyz[i+2]))
     color.lerpColors(low,high,THREE.MathUtils.clamp(xyz[i+1]/.6,0,1))
     mesh.setColorAt(i/3,color)
    }
    group.add(mesh)
   }
   return xyz.length/3
  },
  attempts(records){
   clear(groups.search);clear(groups.trials)
   let nodes=0,branches=0,candidates=0,rejected=0
   for(const [index,record] of records.entries()){
    const opacity=.52+.48*(index+1)/records.length
    for(const [key,data] of Object.entries(record.stages)){
     const stage=Number(key),xyz=scanXYZ(data)
     if(stage===0){
      nodes+=xyz.length/3
      draw(groups.search,xyz,0xc175ff,opacity,.05)
     }else if(stage>=4){
      branches++
      draw(groups.search,xyz,0x27edff,opacity)
     }else if(stage===1){
      draw(groups.trials,xyz,0xffdc50,opacity)
     }else if(stage===2||stage===3){
      candidates++
      if(stage===3)rejected++
      draw(groups.trials,xyz,stage===3?0xff598c:0x4cf494,opacity)
     }
    }
   }
   return {nodes,branches,candidates,rejected}
  }
 }
}
