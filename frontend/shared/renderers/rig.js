export function assembleRig(T,links,buffer){
  const nodes={},drives=[],feet=[],legs=[]
  const corners=[]
  const materials={}
  for(const [key,color] of Object.entries({base:0xc5d1df,hip:0x445469,thigh:0x8d9fb2,calf:0x334659,foot:0x192738})){
    materials[key]=new T.MeshStandardMaterial({color,metalness:.26,roughness:.58,flatShading:true})
  }
  for(const [name,part] of Object.entries(links)){
    const g=new T.BufferGeometry()
    g.setAttribute('position',new T.BufferAttribute(new Float32Array(buffer,part.offset,part.vertices*3),3))
    g.setIndex(new T.BufferAttribute(new Uint32Array(buffer,part.offset+part.vertices*12,part.indices),1))
    g.computeBoundingSphere()
    g.computeBoundingBox()
    const type=name==='base_link'?'base':name.split('_')[1]
    const node=nodes[name]=new T.Mesh(g,materials[type])
    node.name=name
    const {min,max}=g.boundingBox
    for(const x of [min.x,max.x])for(const y of [min.y,max.y])for(const z of [min.z,max.z]){
      corners.push({node,local:new T.Vector3(x,y,z),world:new T.Vector3()})
    }
    if(type==='foot')feet.push(node)
    if(part.parent)legs.push(node)
    if(part.axis)drives[part.motor]={node,axis:new T.Vector3(...part.axis)}
  }
  for(const [name,part] of Object.entries(links)){
    if(!part.parent)continue
    nodes[part.parent].add(nodes[name])
    nodes[name].position.fromArray(part.xyz)
  }
  const root=nodes.base_link
  function pose(q,angles,position){
    if(position)root.position.fromArray(position)
    else root.position.set(0,0,0)
    root.visible=!!q||!!angles
    if(q)root.quaternion.set(q[1],q[2],q[3],q[0]).normalize()
    else root.quaternion.identity()
    for(const node of legs)node.visible=!!angles
    if(angles)drives.forEach(({node,axis},i)=>node.quaternion.setFromAxisAngle(axis,angles[i]))
    root.updateMatrixWorld(true)
    for(const p of corners)p.world.copy(p.local).applyMatrix4(p.node.matrixWorld)
  }
  // Fit the projected link bounds, including the nearer legs in the perspective view.
  function fit(camera,target,aspect){
    const inv=camera.quaternion.clone().invert(),v=new T.Vector3()
    const scale=.90*Math.tan(T.MathUtils.degToRad(camera.fov/2))
    let r=.82
    for(const p of corners){
      if(!p.node.visible)continue
      v.copy(p.world).sub(target).applyQuaternion(inv)
      r=Math.max(r,v.z+Math.max(Math.abs(v.x)/aspect,Math.abs(v.y))/scale)
    }
    return r
  }
  return {root,drives,feet,pose,fit}
}

export function rigFloor(T,scene,{dark=false}={}){
  const grid=new T.GridHelper(4,40,0xb0c4d6,0xcbdbe8)
  grid.rotation.x=Math.PI/2
  scene.add(grid)
  grid.material.transparent=true
  const canvas=document.createElement('canvas')
  canvas.width=canvas.height=128
  const ctx=canvas.getContext('2d'),radial=ctx.createRadialGradient(64,64,0,64,64,64)
  const shade='#111f32'
  radial.addColorStop(0,shade);radial.addColorStop(1,shade+'00')
  ctx.fillStyle=radial;ctx.fillRect(0,0,128,128)
  const texture=new T.CanvasTexture(canvas)
  function shadow(w,h,opacity){
    const obj=new T.Mesh(new T.PlaneGeometry(w,h),new T.MeshBasicMaterial({
      map:texture,transparent:true,opacity,depthWrite:false
    }))
    scene.add(obj)
    return obj
  }
  const main=shadow(.88,.54,dark ? .85 : .23),pads=Array.from({length:4},()=>shadow(.16,.12,.48))
  function setDark(on){
    grid.material.opacity=on ? .25 : .56
    grid.material.color.setScalar(on ? .32 : 1)
    main.material.opacity=on ? .85 : .23
    main.material.color.setScalar(on ? .12 : 1)
  }
  setDark(dark)
  function place(feet,active,position){
    const xyz=feet.map(node=>node.getWorldPosition(new T.Vector3()))
    // Display reference plane at lowest sole. This is not measured terrain or odometry.
    const z=position?0:active?Math.min(...xyz.map(p=>p.z))-.027:-.32
    grid.position.z=z
    main.visible=!!active;main.position.set(position?.[0]??0,position?.[1]??0,z+.001)
    pads.forEach((p,i)=>{
      p.visible=!!active
      p.position.set(xyz[i].x,xyz[i].y,z+.002)
      p.material.opacity=.52*Math.exp(-Math.max(0,xyz[i].z-z-.027)*25)
    })
    return z
  }
  return Object.assign(place,{setDark})
}

// The desktop drive panel and Quest share the same Z-up camera and
// articulated model. A parent transform can place it on a local map.
export const driveHome=[-1,.33,1]
export const driveFov=32
export function driveCamera(camera,[azimuth,elevation,zoom]=driveHome){
  const r=1.63*zoom*Math.max(1,1.3/camera.aspect), h=r*Math.cos(elevation)
  camera.up.set(0,0,1)
  camera.position.set(h*Math.cos(azimuth),h*Math.sin(azimuth),r*Math.sin(elevation)-.1)
  camera.lookAt(0,0,-.1)
}

export function driveModel(T,scene,rig){
  const key=new T.DirectionalLight(0xfffbf5,2.1), rim=new T.DirectionalLight(0x83baff,3.3)
  key.position.set(2,-3,5)
  rim.position.set(2,3,1.5)
  const floor=new T.Group(), model=new T.Group()
  const place=rigFloor(T,floor,{dark:true})
  model.add(rig.root)
  scene.add(key,rim,new T.HemisphereLight(0xe1eeff,0x8198bc,1.75),floor,model)
  const euler=new T.Euler(), q=new T.Quaternion()
  function update(rpy,joints){
    const [roll,pitch,yaw]=rpy||[0,0,0]
    q.setFromEuler(euler.set(roll,pitch,yaw,'ZYX'))
    rig.pose([q.w,q.x,q.y,q.z],joints)
    return place(rig.feet,!!joints)
  }
  return {update,model,floor,setDark:place.setDark}
}
