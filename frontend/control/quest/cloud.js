// Odom axes are forward, left, up. The preview is an aid, never a motion input.
export const CLOUD = 'as2-cloud-v1'
const HEADER=64, MAX_POINTS=1500, STRIDE=10
export const HOLD_MS=650
export function viewGesture() {
  let down, ready=false, fired=false, previous
  return ({layout,tracked,visible,pressed,centered},now)=>{
    if (previous!==layout || !visible || !tracked || !centered) {
      previous=layout
      ready=false
      down=undefined
      fired=false
      return
    }
    if (!pressed) {
      const action=ready && down!=null && !fired ? (now-down>=HOLD_MS?'view':'guide') : undefined
      ready=true
      down=undefined
      fired=false
      return action
    } else if (ready) {
      down ??= now
      if (!fired && now-down>=HOLD_MS) {
        fired=true
        return 'view'
      }
    }
  }
}

// OpenCV returns little-endian XYZ millimetres and a uint16 pixel index.
// Sample on the driving tab, where the original camera track is decoded.
export function encodeCloud(projected,pose,stamp,echo,frame,delay=0) {
  if (typeof projected!=='string' || !projected.length || projected.length>16000 ||
      !Array.isArray(pose) || pose.length!==4 || !pose.every(Number.isFinite) ||
      !Number.isFinite(stamp) || stamp<=0 || !Number.isFinite(echo)) return
  let bytes
  try {bytes=Uint8Array.from(atob(projected),c=>c.charCodeAt(0))} catch {return}
  if (!bytes.length || bytes.length%8) return
  const count=bytes.length/8, pixels=new DataView(bytes.buffer)
  const buffer=new ArrayBuffer(HEADER+count*STRIDE), data=new DataView(buffer)
  const output=new Uint8Array(buffer)
  ;[echo,stamp,...pose].forEach((v,i)=>data.setFloat64(i*8,v,true))
  for(let i=0;i<count;i++) {
    const o=HEADER+i*STRIDE
    output.set(bytes.subarray(i*8,i*8+6),o)
    const pixel=pixels.getUint16(i*8+6,true)
    if (pixel>=320*180 || frame?.length!==320*180*4) continue
    output.set(frame.subarray(4*pixel,4*pixel+3),o+6)
    output[o+9]=1
  }
  // Reserved header bytes keep the original 15 KB budget. Pair the
  // closest frontal return with its own OpenCV pixel, never a neighbour.
  data.setUint16(48,0x4153,true)
  data.setUint16(50,Math.min(65535,Math.ceil(Math.max(0,delay))),true)
  let front
  for (const p of candidates(data)) {
    if (p.side==='front' && (!front || p.d<front.d)) front=p
  }
  if (front && output[HEADER+front.index*STRIDE+9]) {
    data.setUint16(52,front.index+1,true)
    data.setUint16(54,pixels.getUint16(front.index*8+6,true),true)
  }
  return buffer
}

export function decodeCloud(buffer,now) {
  if (!(buffer instanceof ArrayBuffer) || buffer.byteLength<=HEADER ||
      buffer.byteLength>HEADER+MAX_POINTS*STRIDE || (buffer.byteLength-HEADER)%STRIDE) return
  const data=new DataView(buffer)
  const [echo,stamp,...pose]=Array.from({length:6},(_,i)=>data.getFloat64(i*8,true))
  if (![echo,stamp,...pose].every(Number.isFinite) || stamp<=0 || echo>now || now-echo>850) return
  const marked=data.getUint16(48,true)===0x4153
  return {data,stamp,pose,echo,delay:marked?data.getUint16(50,true):Infinity,
    index:data.getUint16(52,true)-1,pixel:data.getUint16(54,true)}
}

// Display geometry follows shared/cbf.py's capsule, in base_footprint metres.
// This is not a CBF solver or an input to the motion controller.
export const shell={half:.175,radius:.35,horizon:1.2}
export const colors=['#a4b6cc','#ffdc69','#ff9947','#ff505e']
const maxRange=2.5
function clearance(x,y) {
  return Math.max(0,Math.hypot(Math.max(0,Math.abs(x)-shell.half),y)-shell.radius)
}

// Use the VR jog that survived desktop input checks, including its speed
// settings. Preview never updates the jog, lease, or the motion watchdog.
export function previewMotion(input) {
  if (!input?.vr || input.stopping || typeof input.command!=='string' ||
      !Array.isArray(input.speeds) || input.speeds.length!==3 ||
      !input.speeds.every(s=>Number.isFinite(s) && s>0)) return null
  const keys=input.command.split('+')
  const sign=(a,b)=>Number(keys.includes(a))-Number(keys.includes(b))
  const v=sign('forward','back')*input.speeds[0], w=sign('turn-left','turn-right')*input.speeds[2]
  return v || w ? [v,w] : null
}

function sweep(motion) {
  if (!Array.isArray(motion) || motion.length!==2 || !motion.every(Number.isFinite)) return []
  const [v,w]=motion
  if ((!v && !w) || Math.abs(v)>1 || Math.abs(w)>2) return []
  const path=[]
  for (let i=0;i<=12;i++) {
    const t=shell.horizon*i/12, a=w*t, c=Math.cos(a), s=Math.sin(a)
    const x=Math.abs(w)<1e-6?v*t:v*s/w, y=Math.abs(w)<1e-6?0:v*(1-c)/w
    path.push({x,y,c,s})
  }
  return path
}

// Exclude the nominal floor, the self-mask and returns above the body
// band. An isolated hit is still evidence, never certify free space.
function candidates(data) {
  const hits=[]
  for (let o=HEADER;o<data.byteLength;o+=STRIDE) {
    const z=data.getInt16(o+4,true)*.001
    if (z<.1 || z>1.05) continue
    const x=data.getInt16(o,true)*.001, y=data.getInt16(o+2,true)*.001
    if (Math.abs(x)<.45 && Math.abs(y)<.23 && z<.9) continue
    const d=clearance(x,y)
    if (d>maxRange) continue
    const side=Math.abs(y)<=shell.radius ? (x>=0?'front':'rear') : (y>0?'left':'right')
    hits.push({x,y,z,d,side,index:(o-HEADER)/STRIDE})
  }
  return hits
}

export function proximity(scan,motion,now) {
  if (!scan || !Number.isFinite(now) || now<scan.echo || now-scan.echo+scan.delay>=1000) return null
  const path=sweep(motion), hits=candidates(scan.data), nearest={}
  let conflict=false, focus
  for (const p of hits) {
    const intersects=path.some(({x,y,c,s})=>clearance((p.x-x)*c+(p.y-y)*s,(p.y-y)*c-(p.x-x)*s)===0)
    conflict ||= intersects
    p.level=intersects || p.d<=.35 ? 3 : p.d<=.8 ? 2 : 1
    if (p.d<(nearest[p.side]?.d??Infinity)) nearest[p.side]=p
    if (!focus || (intersects && !focus.intersects) ||
        (intersects===focus.intersects && p.d<focus.d)) focus=p
    p.intersects=intersects
  }
  const front=nearest.front
  if (front && scan.index===front.index && scan.pixel<320*180) front.pixel=scan.pixel
  return {path,hits,nearest,conflict,focus}
}

// Fixed origin and axes for the current odometry session. X points along the
// initial heading, Y to its left. The camera pans only at the follow margin.
export function localMap() {
  const cells=new Map(), path=[], capacity=90000
  let origin, last, pose, center
  function clear() {
    cells.clear()
    path.length=0
    origin=last=pose=center=undefined
  }
  function put(scan) {
    const [x,y,z,yaw]=scan.pose
    if (last) {
      if (scan.echo<=last.echo || scan.stamp<=last.stamp) return false
      const dt=scan.stamp-last.stamp
      const jump=Math.hypot(x-last.pose[0],y-last.pose[1],z-last.pose[2])
      if (dt>60 || jump>Math.min(4,Math.max(1,dt*3))) clear()
    }
    origin ??= scan.pose
    last=scan
    const [ox,oy,oz,angle]=origin, ca=Math.cos(angle), sa=Math.sin(angle)
    const px=(x-ox)*ca+(y-oy)*sa, py=(y-oy)*ca-(x-ox)*sa, pz=z-oz
    const co=Math.cos(yaw-angle), si=Math.sin(yaw-angle)
    pose=[px,py,pz,Math.atan2(si,co)]
    center ??= [0,0]
    for (let i=0;i<2;i++) center[i]=Math.max(pose[i]-.32,Math.min(pose[i]+.32,center[i]))
    const prev=path.at(-1)
    if (!prev || Math.hypot(px-prev[0],py-prev[1])>.06) {
      path.push(pose)
      if (path.length>600) path.shift()
    }
    // Map iterators skip deleted entries, including cells refreshed later
    // in this scan. Avoid rescanning the deleted prefix for each eviction.
    const data=scan.data, oldest=cells.keys()
    for(let o=HEADER;o<data.byteLength;o+=STRIDE) {
      const dx=data.getInt16(o,true)*.001, dy=data.getInt16(o+2,true)*.001, dz=data.getInt16(o+4,true)*.001
      if (dx*dx+dy*dy>144 || dz<-.65 || dz>2.1 || (Math.abs(dx)<.45 && Math.abs(dy)<.23 && dz<.9)) continue
      const X=px+co*dx-si*dy, Y=py+si*dx+co*dy, Z=pz+dz
      // 5 cm voxels. A later view from behind must not erase known RGB.
      const key=Math.floor(X*20)*1073741824+Math.floor(Y*20)*4096+Math.floor(Z*20)
      let cell=cells.get(key)
      if (cell) cells.delete(key)
      else cell={x:X,y:Y,z:Z,samples:0,r:0,g:0,b:0}
      cell.time=scan.stamp
      if(data.getUint8(o+9)===1) {
        cell.samples=Math.min(4,cell.samples+1)
        cell.r+=(data.getUint8(o+6)-cell.r)/cell.samples
        cell.g+=(data.getUint8(o+7)-cell.g)/cell.samples
        cell.b+=(data.getUint8(o+8)-cell.b)/cell.samples
      }
      cells.set(key,cell)
      if (cells.size>capacity) cells.delete(oldest.next().value)
    }
    // LRU order also bounds the age of observations of moving objects.
    for (const [key,cell] of cells) {
      if (scan.stamp-cell.time<90) break
      cells.delete(key)
    }
    return true
  }
  function forEachVisible(visible,emit) {
    if (pose) for (const p of cells.values()) {
      if ((p.x-pose[0])**2+(p.y-pose[1])**2>81 ||
          p.z-pose[2]>2.1 || p.z-pose[2]<-.65) continue
      if (visible && !visible(p.x,p.y,p.z)) continue
      emit(p)
    }
  }
  function fill(xyz,rgb,visible) {
    let n=0, visibleRGB=0
    forEachVisible(visible,p=>{
      const i=3*n++
      xyz[i]=p.x
      xyz[i+1]=p.y
      xyz[i+2]=p.z
      if (!rgb) return
      const above=p.z-pose[2]
      // Subdue ground returns so vertical faces stand out against the floor.
      const gain=(1-Math.min(.48,(last.stamp-p.time)*.045))*(above<.10 ? .54 : 1)
      const h=Math.min(1,Math.max(0,(p.z-pose[2])/.85))
      if (p.samples) visibleRGB++
      rgb[i]=Math.round((p.samples?p.r:53+50*h)*gain)
      rgb[i+1]=Math.round((p.samples?p.g:91+104*h)*gain)
      rgb[i+2]=Math.round((p.samples?p.b:120+112*h)*gain)
    })
    return {n,colored:visibleRGB}
  }
  return {clear,put,fill,forEachVisible,capacity,path,get pose(){return pose},get center(){return center},
    get count(){return cells.size},get stamp(){return last?.stamp}}
}

export function jointSample(low,elapsed) {
  const q=low?.joints_rad, age=low?.age_ms
  if (!low?.fresh || low.paused || !Array.isArray(q) || q.length!==12 || !q.every(Number.isFinite) ||
      !Number.isFinite(age) || age<0 || !Number.isFinite(elapsed) || elapsed<0 || age+elapsed>=3000) return null
  return {q:q.map(v=>Math.round(v*10000)/10000),age:Math.round(age+elapsed)}
}

// Prefer the in-tab copy of the existing SDK subscription. Dashboard polls
// are a fallback for transports without decoded motor frames. Neither the
// heartbeat nor a view switch is evidence of a fresh sensor sample.
export function driveJoints(low,elapsed,frame,now) {
  if (low?.paused) return {joints:null,jointState:'paused'}
  const direct=frame && jointSample({fresh:true,age_ms:now-frame.time,joints_rad:frame.q},0)
  const joints=direct || jointSample(low,elapsed)
  return joints ? {joints} : {joints:null,jointState:low?.fresh && low.joint_positions!==12 ? 'partial' : 'waiting'}
}

export function rigFeedback(info) {
  const sample=info?.joints
  const joints=info?.connected && sample && Number.isFinite(sample.age) && sample.age>=0 &&
    sample.age<3000 && Array.isArray(sample.q) && sample.q.length===12 && sample.q.every(Number.isFinite) ? sample : null
  const rpy=info?.connected && Number.isFinite(info.age_ms) && info.age_ms>=0 && info.age_ms<650 &&
    Array.isArray(info.rpy_deg) && info.rpy_deg.length===3 && info.rpy_deg.every(Number.isFinite)
    ? info.rpy_deg.map(a=>a*Math.PI/180) : null
  const notice=info?.legacy ? '请刷新电脑驾驶页' : info?.jointState==='paused' ? '关节反馈已暂停' :
    info?.jointState==='partial' ? '关节数据不完整' : '关节未更新'
  return {rpy,q:joints?.q??null,age:joints?.age,notice}
}
