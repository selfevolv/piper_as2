import {colors} from '../cloud.js'

// The orbit is relative to the robot heading. Head and grip motion only
// change the observer, never the odometry frame or the control axes.
export function orbitCamera(T) {
  const {clamp,degToRad,radToDeg}=T.MathUtils
  const target=new T.Vector3(), eye=new T.Vector3(), up=new T.Vector3(0,0,1)
  const neutral=new T.Vector3(), delta=new T.Vector3(), hand=new T.Vector3()
  const angles=new T.Euler(), inverse=new T.Matrix4(), roll=new T.Matrix4()
  let basePitch, previousYaw, previousLean, azimuth, elevation, distance, grip, released
  function reset() {
    previousYaw=grip=undefined
    released=false
    previousLean=0
    azimuth=30
    elevation=32
    distance=2.2
  }
  reset()
  function adjust(position,pressed) {
    if (!position || pressed==null || !pressed) {
      released=!!position && pressed===false
      grip=undefined
      return
    }
    if (released) {
      released=false
      grip={position,lastX:0,elevation,distance,yaw:angles.y}
    }
    if (!grip) return
    // Measure the displacement along the axes at grab time, in metres.
    hand.set(position.x-grip.position.x,position.y-grip.position.y,position.z-grip.position.z)
      .applyAxisAngle(vertical,-grip.yaw)
    const dx=hand.x-grip.lastX
    grip.lastX=hand.x
    elevation=clamp(grip.elevation+hand.y*120,12,75)
    distance=clamp(grip.distance+hand.z*5,1.25,4.5)
    return dx*240
  }
  const vertical=new T.Vector3(0,1,0)
  function place(matrix,head,[x,y,z,heading],position,pressed) {
    angles.setFromRotationMatrix(head,'YXZ')
    if (previousYaw==null) {
      previousYaw=angles.y
      basePitch=angles.x
      neutral.setFromMatrixPosition(head)
    }
    const change=angles.y-previousYaw
    previousYaw=angles.y
    const drag=adjust(position,pressed)??0
    delta.setFromMatrixPosition(head).sub(neutral).applyAxisAngle(vertical,-angles.y)
    const radius=clamp(distance+delta.z,1.25,4.5)
    // Clamp the camera itself. Discard excess motion at either stop so
    // reversing the head or grip moves the camera on the very next frame.
    const turn=Math.atan2(Math.sin(change),Math.cos(change))
    const lean=Math.atan2(delta.x,radius)
    azimuth=clamp(azimuth+radToDeg(turn+lean-previousLean)+drag,-130,130)
    previousLean=lean
    const yaw=azimuth
    const pitch=clamp(elevation+radToDeg(basePitch-angles.x+Math.atan2(delta.y,radius)),12,75)
    const a=heading+degToRad(yaw), tilt=degToRad(pitch), back=radius*Math.cos(tilt)
    target.set(x,y,z+.27)
    eye.set(x-back*Math.cos(a),y-back*Math.sin(a),target.z+radius*Math.sin(tilt))
    // WebXR supplies head * per-eye offset. Replace the head transform once
    // so both eyes share the focus point and keep their actual separation.
    matrix.lookAt(eye,target,up).setPosition(eye).multiply(roll.makeRotationZ(angles.z))
      .multiply(inverse.copy(head).invert())
    return {yaw,pitch,radius,adjusting:!!grip}
  }
  return {place,reset,eye,target,release(){adjust(null)}}
}

const depth=1.32, width=.56, height=.35
const inside=(x,y)=>Number.isFinite(x) && Number.isFinite(y) && Math.abs(x)<=.62 && Math.abs(y)<=.31
const apart=(a,b)=>Math.abs(a.x-b.x)>=width+.012 || Math.abs(a.y-b.y)>=height+.012

// A single viewer-relative plane keeps hit testing independent of the map and IPD.
export function windowDrag(saved,save) {
  const places=[{x:-.59,y:-.29},{x:.59,y:-.29}]
  if (Array.isArray(saved) && saved.length===2 && saved.every(p=>inside(p?.x,p?.y)) &&
      apart(...saved)) places.splice(0,2,...saved)
  let held, wasDown
  function reset(){
    held=wasDown=undefined
  }
  return {places,reset,
    sample(m,down) {
      if (!m || down==null) return reset()
      const t=(m[14]+depth)/m[10]
      const x=m[12]-t*m[8], y=m[13]-t*m[9]
      if (m[10]<=0 || t<=0 || !Number.isFinite(x+y)) {
        held=undefined
        wasDown=down
        return
      }
      const hover=places.findIndex(p=>
        Math.abs(x-p.x)<=width/2 && Math.abs(y-p.y)<=height/2)
      if (down && wasDown===false && hover>=0) {
        held={i:hover,dx:x-places[hover].x,dy:y-places[hover].y}
      }
      wasDown=down
      if (!down && held) {
        save(places)
        held=undefined
      }
      if (held) {
        const next={x:Math.max(-.62,Math.min(.62,x-held.dx)),y:Math.max(-.31,Math.min(.31,y-held.dy))}
        if (apart(next,places[1-held.i])) places[held.i]=next
      }
      return {x,y,active:held?.i??hover,dragging:!!held}
    },
  }
}

function surface(T,parent,w,h,pixels,order,cutout=false) {
  const canvas=document.createElement('canvas')
  canvas.width=pixels
  canvas.height=Math.round(pixels*h/w)
  const ctx=canvas.getContext('2d'), map=new T.CanvasTexture(canvas)
  map.colorSpace=T.SRGBColorSpace
  map.generateMipmaps=false
  map.minFilter=T.LinearFilter
  const mesh=new T.Mesh(new T.PlaneGeometry(w,h),new T.MeshBasicMaterial({
    map,transparent:true,depthTest:false,depthWrite:false,
    blending:cutout?T.NoBlending:T.NormalBlending,
  }))
  mesh.frustumCulled=false
  mesh.renderOrder=order
  parent.add(mesh)
  function text(value,x,y,size,color,max,align='left') {
    ctx.textAlign=align
    ctx.fillStyle=color
    ctx.font='600 '+size+'px system-ui'
    ctx.fillText(value,x,y,max)
  }
  return {mesh,ctx,text,refresh(){map.needsUpdate=true}}
}

function cameraWindow(T,parent,room) {
  // Replace RGBA only in the passthrough window. Its transparent interior
  // reveals the system compositor even with opaque geometry behind it.
  const {mesh,ctx,text,refresh}=surface(T,parent,width,height,768,11,room)
  let lastFrame, lastState
  return {mesh,draw(active,video,frame,front,passthrough) {
    const distance=front?'约 '+front.d.toFixed(2)+' m':'距离未知'
    const state=active+' '+(room?passthrough:distance+' '+!!video+' '+front?.level)
    if (state===lastState && (room || !video || frame===lastFrame)) return
    lastState=state
    lastFrame=frame
    const accent=active?'#f5fffb':room && passthrough?'#56dcca':'#7e9cb8'
    ctx.fillStyle=accent
    ctx.fillRect(0,0,768,480)
    ctx.fillStyle='#0c1a28'
    ctx.fillRect(4,4,760,472)
    text(room?'头显实景':'机载前视',20,38,29,'#f5f9ff',220)
    if (!room) text(distance,746,38,26,colors[front?.level||0],225,'right')
    ctx.fillStyle=accent
    ctx.fillRect(336,23,96,6)
    if (room && passthrough) ctx.clearRect(4,52,760,424)
    else if (room) {
      text('头显透视未开启',384,241,40,'#ffcf89',690,'center')
      text('退出后检查混合现实权限，重试实景',384,310,32,'#c3d7e9',705,'center')
    } else if (video) {
      const w=video.videoWidth||video.width, h=video.videoHeight||video.height
      const scale=Math.min(760/w,424/h)
      ctx.drawImage(video,384-w*scale/2,264-h*scale/2,w*scale,h*scale)
    } else text('等待实时前视',384,277,34,'#f6c082',680,'center')
    refresh()
  }}
}

// Both the preview and the immersive guide use the active drive layout.
const single={turn:'左杆',stand:'Y',balance:'左侧握 + X',recover:'左侧握 + Y',brake:'左扳机',stick:'左杆'}
const paired={turn:'右杆',stand:'A',balance:'按左杆',recover:'Y',brake:'右手 B',stick:'右杆'}
export function bindings(dual) {
  return dual?paired:single
}

// A tracking fault must not compete with obstacle or connection warnings.
function brakeHint(dual,left,right,input) {
  if (left && (!dual || right)) return ''
  const lost=!dual || right?'左手丢失':left?'右手丢失':'双手丢失'
  let action='请用电脑停止'
  if (input.brakeReady) {
    if (dual && right) action='右手 B 制动'
    else if (left) action=input.triggerUp?'左扳机制动':'先松开左扳机'
  }
  return lost+' · '+action
}

function controllerGuide(T,head) {
  const panel=surface(T,head,1.78,.25,1920,12)
  const {mesh,ctx,text}=panel
  // Leave room for either camera at the bottom of its drag range.
  mesh.position.set(0,-.63,-depth)
  let previous
  function background(x,y,w,h) {
    ctx.fillStyle='#071420ec'
    ctx.beginPath()
    ctx.roundRect(x,y,w,h,36)
    ctx.fill()
  }
  function key(x,y,button,action,danger=false) {
    text(button,x-10,y,42,danger?'#ffb4a6':'#78efda',236,'right')
    text(action,x+10,y,42,danger?'#ffb4a6':'#f0f6ff',210)
  }
  return (dual,expanded,tip,alert)=>{
    const state=[dual,expanded,tip,alert].join('|')
    if (state===previous) return
    previous=state
    const {turn,stand,balance,recover,brake,stick}=bindings(dual)
    ctx.clearRect(0,0,1920,270)
    if (expanded) {
      background(0,0,1920,270)
      key(210,66,'左杆 ↕','前后')
      key(620,66,turn+' ↔','转向')
      key(977,66,stand,'起立')
      key(1300,66,'X','趴下')
      if (alert) text(alert,1670,66,39,'#ffb4a6',458,'center')
      else key(1700,66,brake,'制动',true)
      key(270,148,balance,'平衡站立')
      key(775,148,recover,'恢复站立')
      if (alert) text('恢复跟踪后松键回中',1480,148,41,'#ffcf89',795,'center')
      else {
        key(1260,148,'短按'+stick,'收起提示')
        key(1700,148,'长按'+stick,'复位镜头')
      }
      ctx.fillStyle='#315063'
      ctx.fillRect(42,181,1836,2)
    } else background(245,0,1430,96)
    const y=expanded?243:65
    if (!expanded && alert) text(alert+'      ·      恢复跟踪后松键回中',960,y,41,'#ffb4a6',1360,'center')
    else if (tip) text(tip,960,y,41,'#9ef0df',1400,'center')
    else if (expanded) {
      text('右侧握',212,y,41,'#78efda',160,'right')
      text('左右旋转  ·  上下俯仰  ·  前后缩放',242,y,41,'#f0f6ff',795)
      key(1290,y,'右扳机','拖动小窗')
      text(dual?'双臂':'单臂',1810,y,40,'#adc8dc',140,'right')
    } else text('短按'+stick+' 展开按键      ·      长按复位镜头      ·      '+brake+' 制动',960,y,41,'#eff7ff',1360,'center')
    panel.refresh()
  }
}

export function surround(T) {
  const scene=new T.Scene(), eye=new T.PerspectiveCamera(60,1,.045,32)
  const rig=new T.Group(), head=new T.Group(), orbit=orbitCamera(T)
  rig.matrixAutoUpdate=head.matrixAutoUpdate=false
  scene.add(rig)
  rig.add(eye,head)
  const windows=[cameraWindow(T,head,false),cameraWindow(T,head,true)]
  const key='as2.xrWindows'
  let saved
  try {saved=JSON.parse(localStorage.getItem(key))} catch {}
  const drag=windowDrag(saved,places=>{
    try {localStorage.setItem(key,JSON.stringify(places))} catch {}
  })
  const cursor=new T.Mesh(new T.RingGeometry(.007,.012,32),new T.MeshBasicMaterial({
    transparent:true,depthTest:false,depthWrite:false,
  }))
  cursor.renderOrder=15
  head.add(cursor)
  const status=surface(T,head,1.04,.115,1248,12)
  status.mesh.position.set(0,.56,-depth)
  const guide=controllerGuide(T,head)
  let lastStatus, world
  function reset() {
    orbit.reset()
    drag.reset()
    if (world) world.visible=false
  }
  function update({pose,ray,trigger,room,grip,squeeze,view,control,live,leftTracked,rightTracked,help}) {
    if (!pose) {
      orbit.release()
      drag.reset()
      return
    }
    head.matrix.fromArray(pose.transform.matrix)
    head.matrixWorldNeedsUpdate=true
    const image=view.spatial
    if (world!==image?.world) {
      if (world) scene.remove(world)
      world=image?.world
      if (world) scene.add(world)
    }
    const hit=drag.sample(ray?.transform.matrix,trigger)
    const {yaw,pitch,radius,adjusting}=orbit.place(rig.matrix,head.matrix,view.map.pose||[0,0,0,0],
      grip?.transform.position,trigger?undefined:squeeze)
    rig.matrixWorldNeedsUpdate=true
    if (image) {
      world.visible=true
      image.sight.eye.copy(orbit.eye)
      image.sight.target.copy(orbit.target)
    }
    cursor.visible=!!hit && (Math.abs(hit.y)<.5 || hit.dragging)
    if (hit) {
      cursor.position.set(hit.x,hit.y,-depth+.002)
      cursor.material.color.setHex(hit.active<0?0xffffff:0x5dffcf)
    }
    const risk=view.risk, near=risk?.nearest
    windows.forEach((win,i)=>{
      const {x,y}=drag.places[i]
      win.mesh.position.set(x,y,-depth)
      win.draw(hit?.active===i,live?control.video:null,control.imageAt,near?.front,room)
    })

    const input=control.snapshot(), dual=control.layout==='dual'
    const alert=brakeHint(dual,leftTracked,rightTracked,input)
    const hands=alert?'手柄跟踪中断':dual?'双手柄 · 跟踪中':'左手柄 · 跟踪中'
    const bearing=Math.round(Math.abs(yaw))
    const direction=bearing<1?'正后方':(yaw>0?'右 ':'左 ')+bearing+'°'
    const warning=!live?'等待实时前视':!image?view.label||(view.available?'长按摇杆连接点云':'等待点云通道'):
      risk?.conflict?'预测路径有障碍':risk?.focus?.level===3?'近处有障碍':
      !risk?'距离未知':
      image.n===0?'当前范围未观测':hands
    const ranges=['front','left','right','rear'].map(k=>near?.[k])
    const values=ranges.map(p=>p?p.d.toFixed(2)+' m':'未知')
    const label=[input.label,input.enabled,direction,warning,dual,alert,...values,...ranges.map(p=>p?.level)].join('|')
    if (lastStatus!==label) {
      lastStatus=label
      const {ctx,text}=status
      ctx.clearRect(0,0,1248,138)
      ctx.fillStyle='#071420df'
      ctx.beginPath()
      ctx.roundRect(0,0,1248,138,34)
      ctx.fill()
      text('第三人称   '+direction,34,54,37,'#ecf7ff',310)
      text(input.label,620,54,39,input.enabled?'#60f5ca':'#ffbd78',510,'center')
      text(alert || (dual?'B 制动':'左扳机制动'),1210,54,35,'#ffad9d',320,'right')
      text(warning,34,111,32,warning===hands?'#b6cddc':'#ffcf89',455)
      values.forEach((v,i)=>text('前左右后'[i]+' '+v,500+180*i,111,31,colors[ranges[i]?.level||0],165))
      status.refresh()
    }
    const tip=hit?.dragging?'松开右扳机放置':adjusting?
      '俯视 '+Math.round(pitch)+'°    ·    距离 '+radius.toFixed(2)+' m    ·    松开侧握固定视角':''
    guide(dual,help,tip,alert)
  }
  return {scene,eye,reset,update,recenter:orbit.reset}
}
