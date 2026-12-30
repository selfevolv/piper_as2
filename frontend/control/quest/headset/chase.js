import {localMap,decodeCloud,rigFeedback,proximity,colors,shell} from '../cloud.js'

// The flat preview shares one canvas for the map and the posture inset.
export const mapWidth=810, mapHeight=540, sideWidth=620, sideHeight=273
export const atlasWidth=mapWidth, atlasHeight=mapHeight+sideHeight

export function followPose({pose:[,,z,a],center:[x,y]}) {
  const c=Math.cos(a), s=Math.sin(a)
  return {eye:[x-2.22*c+.96*s,y-2.22*s-.96*c,z+2.18],target:[x+.43*c,y+.43*s,z+.16]}
}

// Clip only the displayed cloud. Keep world-space history for turns and
// the full current scan for proximity, even outside the camera frustum.
export function nearField({pose:[x,y,z,a]}) {
  const c=Math.cos(a), s=Math.sin(a)
  return {
    eye:[x-1.55*c+1.08*s,y-1.55*s-1.08*c,z+1.55],
    target:[x+.32*c,y+.32*s,z+.14],
    visible(X,Y,Z) {
      const dx=X-x, dy=Y-y, h=Z-z
      const forward=c*dx+s*dy, left=c*dy-s*dx
      if (forward< -1.45 || forward>3.5 || Math.abs(left)>2.1 || h>1.1) return false
      // Cut back tall returns between the eye and the robot, but retain
      // the floor and close returns beside the feet.
      const back=-.82*forward-.57*left
      return back<.65 || Math.abs(.57*forward-.82*left)>.64 || h<.38
    },
  }
}

// All overlays share the actual per-eye camera and the latest body frame.
// The accumulated RGB geometry is never used as obstacle evidence.
function proximityLayer(T) {
  const group=new T.Group()
  const xyz=new T.BufferAttribute(new Float32Array(1500*3),3)
  const rgb=new T.BufferAttribute(new Float32Array(1500*3),3)
  const geometry=new T.BufferGeometry()
  geometry.setAttribute('position',xyz)
  geometry.setAttribute('color',rgb)
  const dots=new T.Points(geometry,new T.PointsMaterial({
    size:10,sizeAttenuation:false,vertexColors:true,depthTest:false,depthWrite:false,
  }))
  dots.frustumCulled=false
  dots.renderOrder=2
  const palette=colors.map(c=>new T.Color(c))
  const strokes=new T.BufferAttribute(new Float32Array(3*512),3)
  const lines=new T.BufferGeometry()
  lines.setAttribute('position',strokes)
  const outline=new T.LineSegments(lines,new T.LineBasicMaterial({depthTest:false,depthWrite:false}))
  outline.frustumCulled=false
  outline.renderOrder=1
  const canvas=document.createElement('canvas')
  canvas.width=256
  canvas.height=80
  const ctx=canvas.getContext('2d'), tag=new T.CanvasTexture(canvas)
  tag.colorSpace=T.SRGBColorSpace
  const label=new T.Sprite(new T.SpriteMaterial({map:tag,depthTest:false,depthWrite:false}))
  label.scale.set(.23,.072,1)
  label.material.sizeAttenuation=false
  label.renderOrder=3
  group.add(dots,outline,label)
  let previous, wasNearby
  function update(risk,[x,y,z,a],nearby) {
    group.visible=Boolean(risk)
    if (!risk) {previous=null;return}
    group.position.set(x,y,z)
    group.rotation.z=a
    if (previous===risk && wasNearby===nearby) return
    previous=risk
    wasNearby=nearby
    dots.material.size=nearby?6:10
    let count=0
    for (const p of risk.hits) {
      if (nearby && p.level===1) continue
      xyz.setXYZ(count,p.x,p.y,p.z)
      palette[p.level].toArray(rgb.array,3*count++)
    }
    xyz.needsUpdate=rgb.needsUpdate=true
    geometry.setDrawRange(0,count)
    const {path,focus,conflict}=risk
    let n=0
    function line(x1,y1,x2,y2) {
      strokes.setXYZ(n++,x1,y1,.075)
      strokes.setXYZ(n++,x2,y2,.075)
    }
    // Draw the swept side boundaries and a few full capsule sections.
    // Without a jog, dashed lines indicate only the forward search strip.
    const {half:h,radius:r}=shell
    outline.material.color.set(conflict?'#ff505e':path.length?'#69d6ff':'#91aac2')
    if (path.length) {
      for (let i=0;i<path.length;i++) {
        const {x,y,c,s}=path[i]
        if (i) {
          const prev=path[i-1]
          for (const side of [-r,r]) line(prev.x-prev.s*side,prev.y+prev.c*side,x-s*side,y+c*side)
        }
        if (i%4) continue
        let first,last
        for (const sign of [1,-1]) for (let j=0;j<=12;j++) {
          const t=Math.PI*(j/12-.5)
          const u=sign*(h+r*Math.cos(t)), v=sign*r*Math.sin(t)
          const p=[x+c*u-s*v,y+s*u+c*v]
          if (last) line(...last,...p)
          first??=p
          last=p
        }
        line(...last,...first)
      }
    } else if (!nearby) {
      for (const side of [-r,r]) for (let i=0;i<10;i++) line(.53+i*.25,side,.66+i*.25,side)
    }
    lines.setDrawRange(0,n)
    strokes.needsUpdate=true
    label.visible=!!focus && (!nearby || focus.level>=2)
    if (label.visible) {
      const {x,y,z,d,level}=focus
      label.position.set(x,y,z+.21)
      ctx.fillStyle='#08101ef5'
      ctx.fillRect(0,0,256,80)
      ctx.fillStyle=colors[level]
      ctx.fillRect(0,0,7,80)
      ctx.font='bold 49px system-ui'
      ctx.textAlign='center'
      ctx.fillText('≈ '+d.toFixed(2)+' m',130,56,232)
      tag.needsUpdate=true
    }
  }
  return {group,update}
}

// Fuse the 5 cm history into the coarser display grid before either eye draws.
// Follow-view brightness and its synthetic blue tint must not enter the averages.
export function nearCloud(T,map,xyz,cells,step) {
  // At most one display cell per input voxel. Reuse a half-full or
  // sparser index instead of rebuilding a large Map for every scan.
  const bits=Math.ceil(Math.log2(map.capacity*2))
  const slots=new Uint32Array(2**bits), keys=new Uint32Array(map.capacity)
  const weights=new Uint16Array(map.capacity), rgb=new Float32Array(xyz.length)
  const color=new T.Color()
  const linear=Float32Array.from({length:256},(_,i)=>color.setRGB(i/255,0,0,T.SRGBColorSpace).r)
  let colored, count
  function collect(p) {
    // Match voxelGrid's Float32 input. The 18 m local window fits within
    // 1024 cells per axis, so low bits are unique even far from the origin.
    const x=Math.floor(Math.fround(p.x)/step), y=Math.floor(Math.fround(p.y)/step), z=Math.floor(Math.fround(p.z)/step)
    const key=((x&1023)<<20)|((y&1023)<<10)|(z&1023)
    // Fibonacci hashing with linear probing. Zero denotes an empty slot.
    let slot=Math.imul(key,0x9e3779b9) >>> (32-bits)
    while (slots[slot] && keys[slots[slot]-1]!==key) slot=(slot+1)&(slots.length-1)
    let k=slots[slot]-1
    if (k<0) {
      k=count++
      keys[k]=key
      slots[slot]=k+1
      xyz[3*k]=(x+.5)*step
      xyz[3*k+1]=(y+.5)*step
      xyz[3*k+2]=(z+.5)*step
      weights[k]=0
      rgb[3*k]=-1
    }
    if (!p.samples) return
    const i=3*k, r=linear[Math.round(p.r)], g=linear[Math.round(p.g)], b=linear[Math.round(p.b)]
    if (!weights[k]) {
      rgb[i]=r
      rgb[i+1]=g
      rgb[i+2]=b
      colored++
    } else {
      const fraction=p.samples/(weights[k]+p.samples)
      rgb[i]+=(r-rgb[i])*fraction
      rgb[i+1]+=(g-rgb[i+1])*fraction
      rgb[i+2]+=(b-rgb[i+2])*fraction
    }
    weights[k]+=p.samples
  }
  return (visible,layer=cells)=>{
    slots.fill(0)
    count=colored=0
    map.forEachVisible(visible,collect)
    const z=map.pose[2], end=3*count
    layer.paint(xyz.subarray(0,end),step,0,colored?rgb.subarray(0,end):undefined,[z-.1,z+1.8])
    layer.cut(visible?z+1.1:Infinity)
    return {n:count,colored}
  }
}

async function sceneFor(map) {
  const [T,{assembleRig,driveModel,driveCamera,driveFov},config,compressed,{voxelLayer,voxelColors},{cellSize},{cloudPass}]=await Promise.all([
    import('/three.module.min.js'),import('/rig.js'),
    fetch('/as2/rig.json').then(r=>r.json()),fetch('/as2/model.bin.gz'),
    import('/voxelLayer.js'),import('/sceneVoxels.js'),import('/potree.js'),
  ])
  const buffer=await new Response(compressed.body.pipeThrough(new DecompressionStream('gzip'))).arrayBuffer()
  const rig=assembleRig(T,config.links,buffer)
  const body=new T.Scene(), twin=driveModel(T,body,rig)
  const {model,floor}=twin
  // The workbench uses dark calves on its reference plane. Lift only
  // their map contrast, then restore the original materials for the inset.
  const shin=rig.drives.find(({node})=>node.name.endsWith('_calf')).node.material.color
  const sole=rig.feet[0].material.color
  const darkShin=shin.clone(), darkSole=sole.clone()
  // Both views use AS2 axes (forward, left, up) in metres.
  const camera=new T.PerspectiveCamera(56,mapWidth/mapHeight,.08,22)
  camera.up.set(0,0,1)
  const side=new T.PerspectiveCamera(driveFov,sideWidth/sideHeight,.02,12)
  driveCamera(side)
  const scene=new T.Scene(), grid=new T.GridHelper(20,20,0x395e75,0x294860)
  grid.rotation.x=Math.PI/2
  scene.add(grid)
  const geometry=new T.BufferGeometry()
  const pos=new T.BufferAttribute(new Float32Array(3*map.capacity),3).setUsage(T.DynamicDrawUsage)
  const rgb=new T.BufferAttribute(new Uint8Array(3*map.capacity),3,true).setUsage(T.DynamicDrawUsage)
  geometry.setAttribute('position',pos)
  geometry.setAttribute('rgb',rgb)
  // Video bytes are already display RGB. A splat is just over one voxel wide.
  const points=new T.Points(geometry,new T.ShaderMaterial({
    vertexShader:'attribute vec3 rgb; varying vec3 tint; void main(){'+
      'vec4 p=modelViewMatrix*vec4(position,1.); gl_Position=projectionMatrix*p;'+
      // Reduce high foreground returns between the camera and the robot,
      // retaining the rear floor. Scale the splats by perspective depth.
      'float nearFade=smoothstep(1.2,2.55,-p.z);'+
      'gl_PointSize=clamp(39./max(.2,-p.z),3.,16.)*mix(.18,1.,nearFade);'+
      'tint=rgb*mix(.42,1.,nearFade)*mix(1.,.60,smoothstep(4.,10.,-p.z));}',
    fragmentShader:'varying vec3 tint; void main(){'+
      'if(distance(gl_PointCoord,vec2(.5))>.5)discard; gl_FragColor=vec4(tint,1.);}',
  }))
  points.frustumCulled=false
  const overlay=proximityLayer(T)
  scene.add(points,overlay.group)
  const trail=new T.Line(new T.BufferGeometry(),new T.LineBasicMaterial({color:0x69eed4,depthTest:false,depthWrite:false}))
  const route=new T.BufferAttribute(new Float32Array(600*3),3).setUsage(T.DynamicDrawUsage)
  trail.geometry.setAttribute('position',route)
  trail.frustumCulled=false
  const steps=new T.Points(trail.geometry,new T.PointsMaterial({
    color:0x6dffee,size:5,sizeAttenuation:false,depthTest:false,depthWrite:false,
  }))
  steps.frustumCulled=false
  scene.add(trail,steps)
  const marker=new T.Group()
  const ring=new T.Mesh(new T.RingGeometry(.51,.525,64),new T.MeshBasicMaterial({color:0x69fbd7}))
  const arrow=new T.Shape()
  arrow.moveTo(.59,-.115)
  arrow.lineTo(.78,0)
  arrow.lineTo(.59,.115)
  arrow.lineTo(.63,0)
  const pointer=new T.Mesh(new T.ShapeGeometry(arrow),ring.material)
  marker.add(ring,pointer)
  body.add(marker)
  // Native XR cameras render the same metre-scale geometry directly.
  const world=new T.Group()
  world.add(scene,body)
  const renderer=new T.WebGLRenderer({antialias:false,preserveDrawingBuffer:true})
  renderer.setPixelRatio(4/3)
  renderer.setSize(atlasWidth,atlasHeight,false)
  renderer.autoClear=false
  renderer.setScissorTest(true)
  // The flat preview uses the workbench's cumulative cloud renderer.
  const voxelScene=new T.Scene(), cells=voxelLayer(voxelScene)
  // Reuse the same accumulated voxel fusion. XR and the flat preview own
  // separate GPU buffers because they render in different WebGL contexts.
  const sight={eye:new T.Vector3(),target:new T.Vector3()}
  const spatialCells=voxelLayer(world,sight)
  const paintNear=nearCloud(T,map,pos.array,cells,cellSize)
  const pass=cloudPass(renderer,voxelScene), tile=new T.Vector2(mapWidth,mapHeight)
  function viewport(x,y,w,h,color) {
    renderer.setViewport(x,y,w,h)
    renderer.setScissor(x,y,w,h)
    renderer.setClearColor(color)
    renderer.clear()
  }
  const footprint=new T.Mesh(new T.CircleGeometry(.44,48),
    new T.MeshBasicMaterial({color:0x081829,transparent:true,opacity:.74,depthWrite:false}))
  footprint.renderOrder=-1
  body.add(footprint)
  // Compile and upload the rig before the first camera frame if possible.
  // Never relax the input/video freshness gate to cover a shader stall.
  geometry.setDrawRange(0,0)
  await renderer.compileAsync(scene,camera)
  await renderer.compileAsync(body,side)
  viewport(0,0,sideWidth,sideHeight,0x171e29)
  renderer.render(body,side)
  // Compile the instanced material and depth pass offscreen before live use.
  cells.paint(new Float32Array([0,0,-2]),cellSize)
  viewport(0,sideHeight,mapWidth,mapHeight,0x11171f)
  pass.draw(camera,true,tile)
  cells.show(false)
  // Issue the first actual draws too. compileAsync alone leaves some
  // drivers compiling the overlay and rig variants during the first scan.
  viewport(0,sideHeight,mapWidth,mapHeight,0x11171f)
  renderer.render(scene,camera)
  renderer.render(body,camera)
  renderer.getContext().flush()
  let drawn, stats, lastMode
  return (feedback,xr,risk,nearby)=>{
    if (!xr && renderer.getContext().isContextLost()) throw Error('WebGL')
    const close=xr || nearby
    const mode=xr?'immersive':nearby?'near':'follow'
    if (lastMode!==mode) {
      points.visible=!close
      spatialCells.show(xr)
      steps.visible=close
      pointer.scale.set(close?1.22:1,close?1.35:1,1)
      pointer.position.set(close?-.05:0,0,close ? .08:0)
      camera.fov=close?57:56
      camera.updateProjectionMatrix()
      ring.material.color.setHex(close?0x92eaff:0x69fbd7)
      footprint.material.opacity=close ? .24:.74
      drawn=undefined
      lastMode=mode
    }
    if(drawn!==map.stamp) {
      // Orbit limits apply to the observer only. Keep history behind the dog.
      if (xr) stats=paintNear(null,spatialCells)
      else if (nearby) stats=paintNear(nearField(map).visible)
      else stats=map.fill(pos.array,rgb.array)
      drawn=map.stamp
      if (!close) {
        for(const attribute of [pos,rgb]) {
          attribute.clearUpdateRanges()
          attribute.addUpdateRange(0,stats.n*3)
          attribute.needsUpdate=true
        }
        geometry.setDrawRange(0,stats.n)
      }
      map.path.forEach(([x,y,z],i)=>route.setXYZ(i,x,y,z+.035))
      route.needsUpdate=true
      trail.geometry.setDrawRange(0,map.path.length)
    }
    if (!stats.n && (!map.count || !close)) return
    const [x,y,z,heading]=map.pose, [cx,cy]=map.center
    // The inset shows absolute IMU yaw like the desktop. Map heading is
    // relative to the first scan. Apply only the difference to the parent.
    model.position.set(0,0,0)
    model.rotation.z=0
    const ground=twin.update(feedback.rpy,feedback.q)
    model.position.set(x,y,z-ground)
    model.rotation.z=heading-(feedback.rpy?.[2]??0)
    shin.setHex(0x758da7)
    sole.setHex(0x9fc1d8)
    overlay.update(risk,map.pose,close)
    grid.position.set(Math.round(cx),Math.round(cy),z-(close ? .09:.035))
    marker.position.set(x,y,z+.01)
    marker.rotation.z=heading
    footprint.position.set(x,y,z)
    marker.visible=footprint.visible=true
    floor.visible=false
    if (xr) return {world,sight,...stats}
    const {eye,target}=nearby?nearField(map):followPose(map)
    camera.position.set(...eye)
    camera.lookAt(...target)
    camera.updateMatrixWorld()
    viewport(0,sideHeight,mapWidth,mapHeight,nearby?0x11171f:0x091625)
    if (nearby && stats.n) pass.draw(camera,true,tile)
    renderer.render(scene,camera)
    renderer.clearDepth()
    renderer.render(body,camera)
    model.position.set(0,0,0)
    model.rotation.z=0
    viewport(0,0,sideWidth,sideHeight,0x171e29)
    shin.copy(darkShin)
    sole.copy(darkSole)
    marker.visible=footprint.visible=false
    floor.visible=true
    renderer.render(body,side)
    return {canvas:renderer.domElement,palette:nearby && stats.colored<stats.n?voxelColors:null,...stats}
  }
}

// Map updates and joint/tilt changes are independent of the 200 ms request
// timer. Only the first-person stream is ever used by the input gate.
export function chaseView(prepare=sceneFor) {
  const map=localMap()
  let nearby=true, xr=false, channel, render, requestFrom, received, image, notice='', until=0, revision=0
  const waitMs=14000, staleMs=1500, restartMs=3000
  let latest, risk, motion=null, deadline, retry
  let feedback=rigFeedback(null), lastDraw=-Infinity, lastPose=''
  function cancel(message='',keepMap=false) {
    if (requestFrom!=null && channel?.readyState==='open') channel.send('off')
    requestFrom=received=image=latest=risk=retry=undefined
    motion=null
    if (!keepMap) map.clear()
    notice=message
    until=performance.now()+3800
  }
  // A gap in a lossy preview is not a user request to leave third person.
  // Hide geometry and ranges immediately. Keep the old odometry only while
  // waiting for the same reader, never across a reader restart.
  function recover(now,closed) {
    if (received!=null) deadline=Math.min(now,received+staleMs)+waitMs
    retry ??= {restartAt:received==null ? Infinity : received+restartMs,attempts:0}
    received=image=latest=risk=undefined
    requestFrom=now
    if (!closed && now<retry.restartAt) return
    // 'off' can itself be lost. Wait out the desktop's 1200 ms watchdog
    // before requesting a new reader. A closed socket needs no stop.
    if (!closed) channel.send('off')
    map.clear()
    retry.restartAt=Infinity
    requestFrom+=closed ? Math.min(4000,1000*2**retry.attempts) : 1400
    retry.attempts++
  }
  function canRequest(now) {
    if ((received!=null && now-received>staleMs) || (retry && now>=retry.restartAt)) recover(now,false)
    if (received==null && now>deadline) {
      cancel(retry?'点云重连超时，请检查机载连接':'未收到点云或同步位姿')
      return false
    }
    return now>=requestFrom
  }
  function draw() {
    try {
      const result=render(feedback,xr,risk,nearby)
      if (!result) return cancel('当前范围内没有有效点云')
      image=result
      revision++
      lastDraw=performance.now()
      lastPose=JSON.stringify([feedback.rpy,feedback.q])
    } catch {
      render=null
      cancel('三维画面不可用')
    }
  }
  function update(info,session) {
    xr=!!session
    if (!info?.connected) {
      if (map.pose || requestFrom!=null) cancel()
      return
    }
    if (requestFrom==null) return
    const hadJoints=!!feedback.q, hadPose=!!feedback.rpy
    feedback=rigFeedback(info)
    const next=info.motion??null
    const changed=motion?.[0]!==next?.[0] || motion?.[1]!==next?.[1]
    motion=next
    const expired=risk && performance.now()-latest.echo+latest.delay>=1000
    if (changed || expired) risk=proximity(latest,motion,performance.now())
    if (image && (changed || expired || !!image.world!==xr || hadJoints!==!!feedback.q || hadPose!==!!feedback.rpy ||
        (performance.now()-lastDraw>=350 && JSON.stringify([feedback.rpy,feedback.q])!==lastPose))) draw()
  }
  function attach(next) {
    cancel()
    if (channel) channel.onmessage=channel.onclose=null
    channel=next
    if (!channel) return
    channel.binaryType='arraybuffer'
    channel.onclose=()=>cancel('点云连接中断')
    channel.onmessage=({data})=>{
      const now=performance.now()
      if (requestFrom==null || channel.readyState!=='open' || !canRequest(now)) return
      if (data==='unavailable') return recover(now,true)
      const scan=decodeCloud(data,now)
      if (!scan || scan.echo<requestFrom || !map.put(scan) || !render) return
      retry=undefined
      latest=scan
      risk=proximity(scan,motion,now)
      received=scan.echo
      draw()
    }
  }
  function tick(ready) {
    if (requestFrom==null) return
    const now=performance.now()
    if (!ready) return cancel('等待实时前视')
    if (channel?.readyState!=='open') return cancel('点云连接中断')
    // Pose redraws must not suppress the 200 ms preview heartbeat.
    if (canRequest(now) && !channel.bufferedAmount) channel.send(String(now))
  }
  let preparing=false
  function preload() {
    if (render || preparing) return
    preparing=true
    prepare(map).then(draw=>{render=draw;preparing=false},()=>{
      preparing=false
      if (requestFrom!=null) cancel('三维资源加载失败')
    })
  }
  function toggle(ready) {
    if (requestFrom!=null) return cancel('',true)
    if (!ready) return cancel('请先连接实时前视')
    if (channel?.readyState!=='open') return cancel('请更新电脑端 VR 页面')
    requestFrom=performance.now()
    deadline=requestFrom+waitMs
    preload()
    tick(ready)
  }
  return {attach,toggle,tick,cancel,update,preload,map,
    get nearby(){return nearby},
    toggleMap(){
      nearby=!nearby
      if (image) draw()
    },
    get requested(){return requestFrom!=null},
    get recovering(){return !!retry},
    get risk(){return image && risk},
    get legacy(){return latest?.delay===Infinity},
    get palette(){return image?.palette},
    get colored(){return !!image?.colored},
    get empty(){return image?.n===0},
    get spatial(){return image?.world ? image : null},
    get available(){return channel?.readyState==='open'},
    get canvas(){return image?.canvas},
    get revision(){return revision},
    get joints(){
      return (feedback.q?'12 关节 · '+(feedback.age/1000).toFixed(1)+' s':feedback.notice)+
        (feedback.rpy?'':' · 姿态待更新')
    },
    get label(){
      const now=performance.now()
      if (image) {
        const age=(Math.max(0,now-received)/1000).toFixed(1)+' s'
        if (nearby) {
          const color=image.colored?'RGB 覆盖 '+Math.round(100*image.colored/image.n)+'%':'高度着色'
          return color+'  ·  相对航向 '+Math.round(map.pose[3]*180/Math.PI)+'°  ·  '+age
        }
        return (image.colored?'RGB 估算投影':'仅点云')+' · '+image.n+' 点 · '+age
      }
      if (retry) return xr?'点云自动重连中':'点云自动重连中 · 再按可取消'
      if (requestFrom!=null) return xr?'正在连接累计点云':'正在连接点云 · 再按可取消'
      return now<until ? notice : ''
    },
  }
}
