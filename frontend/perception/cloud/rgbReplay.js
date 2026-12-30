import * as T from 'three'
import {OrbitControls} from 'three/addons/controls/OrbitControls.js'
import {stage} from '../../shared/renderers/scene.js'

// Live frames and exported frames both carry little-endian XYZ + sRGB.
export function unpackRgb(bytes){
  if(!bytes.length||bytes.length%15)throw Error('真彩点云长度无效')
  const view=new DataView(bytes.buffer,bytes.byteOffset,bytes.byteLength)
  const xyz=new Float32Array(bytes.length/5),rgb=new Uint8Array(xyz.length)
  const bits=new Uint32Array(xyz.buffer)
  for(let j=0,pos=0;j<xyz.length;j+=3,pos+=15){
    bits[j]=view.getUint32(pos,true)
    bits[j+1]=view.getUint32(pos+4,true)
    bits[j+2]=view.getUint32(pos+8,true)
    rgb[j]=bytes[pos+12]
    rgb[j+1]=bytes[pos+13]
    rgb[j+2]=bytes[pos+14]
  }
  if(!xyz.every(Number.isFinite))throw Error('真彩点云坐标无效')
  return {xyz,rgb}
}

// One JSON line, then [exposure ns u64, number of points u32, XYZ f32 + RGB u8].
// HTTP chunks do not necessarily end on message boundaries.
export async function readRgb(response,onHeader,onFrame){
  if(!response.ok)throw Error('未找到真彩回放文件')
  let tail=new Uint8Array(),header,first,last,frames=0
  for await(const chunk of response.body){
    const bytes=new Uint8Array(tail.length+chunk.length)
    bytes.set(tail)
    bytes.set(chunk,tail.length)
    let pos=0
    if(!header){
      pos=bytes.indexOf(10)+1
      if(!pos){tail=bytes;continue}
      header=JSON.parse(new TextDecoder().decode(bytes.subarray(0,pos)))
      if(header.format!=='AS2-XYZRGB-1'||!Number.isInteger(header.frames)||header.frames<1||
        !Number.isFinite(header.duration)||header.duration<0)throw Error('真彩回放格式不匹配')
      onHeader(header)
    }
    const view=new DataView(bytes.buffer)
    while(pos+12<=bytes.length){
      const stamp=view.getBigUint64(pos,true),count=view.getUint32(pos+8,true)
      if(!count||(last!==undefined&&stamp<=last)||frames>=header.frames)throw Error('真彩点云帧序列无效')
      if(pos+12+count*15>bytes.length)break
      first??=stamp
      last=stamp
      pos+=12
      onFrame({time:Number(stamp-first)/1e9,...unpackRgb(bytes.subarray(pos,pos+count*15))})
      pos+=count*15
      frames++
    }
    tail=bytes.subarray(pos)
  }
  if(tail.length||frames!==header?.frames||Number(last-first)/1e9!==header.duration)
    throw Error('真彩回放数据不完整')
}

export function rgbScene(host,meta){
  const world=stage(host,{bg:0,near:.01})
  const {camera,scene,canvas}=world
  let rendering,dirty=false
  const draw=()=>{
    if(dirty)return
    dirty=true
    rendering=requestAnimationFrame(()=>{
      dirty=false
      world.draw()
      meta.onDraw?.()
    })
  }
  const transform=a=>new T.Matrix4().compose(new T.Vector3().fromArray(a),
    new T.Quaternion().fromArray(a,3).normalize(),new T.Vector3(1,1,1))
  // Express the original camera_init points in the first optical view. The
  // OpenCV camera looks along +Z with +Y down, WebGL along -Z with +Y up.
  const cloud=new T.Group()
  cloud.matrixAutoUpdate=false
  const live=!!meta.level
  if(live){
    // camera_init -> levelled AS2 (+X forward, +Y left, +Z up) -> WebGL.
    const basis=new T.Matrix4().set(0,-1,0,0, 0,0,1,0, -1,0,0,0, 0,0,0,1)
    cloud.matrix.multiplyMatrices(basis,transform([0,0,0,...meta.level]))
  }else{
    cloud.matrix.multiplyMatrices(transform(meta.firstPose),transform(meta.bodyFromOptical)).invert()
    cloud.matrix.premultiply(new T.Matrix4().makeRotationX(Math.PI))
  }
  scene.add(cloud)
  camera.up.set(0,1,0)
  const controls=new OrbitControls(camera,canvas)
  controls.addEventListener('change',draw)
  const fov=live?48:2*Math.atan(meta.size[1]/(2*meta.intrinsics[1]))*180/Math.PI
  // One physical pixel with unmodified sRGB bytes, independent of camera distance.
  const history=new T.ShaderMaterial({
    defines:{LINEAR_RGB:meta.linear?1:0},
    vertexShader:`attribute vec3 rgb; varying vec3 tint;
      void main(){
        tint=rgb;
        vec4 p=modelViewMatrix*vec4(position,1.);
        gl_Position=projectionMatrix*p;
        gl_PointSize=1.;
      }`,
    fragmentShader:`varying vec3 tint;
      void main(){
        gl_FragColor=vec4(tint,1.);
        #if LINEAR_RGB
          #include <colorspace_fragment>
        #endif
      }`
  })
  const red=new T.PointsMaterial({color:0xef2929,size:4/world.renderer.getPixelRatio(),sizeAttenuation:false,depthWrite:false})
  const scans=[]
  let overlay
  let current=-1,autoFit=live,following=false
  let focus=null
  controls.addEventListener('start',()=>{autoFit=false})
  // Project actual returns into the oblique view instead of framing empty
  // corners of the world bounding box. Only visit newly appended scans.
  const rotation=new T.Matrix4().lookAt(live?new T.Vector3(.47,.36,1):new T.Vector3(.52,-.025,1),
    new T.Vector3(),camera.up)
  const view=rotation.clone().transpose().multiply(cloud.matrix)
  const point=new T.Vector3(),anchor=new T.Vector3()
  let left,right,top,bottom,near,far,projected=0,aspect=0,distance=0
  function fit(reset=false){
    if(!scans.length||!host.clientWidth||!host.clientHeight)return
    const ratio=host.clientWidth/host.clientHeight
    if(aspect!==ratio||!projected){
      aspect=ratio
      projected=0
      left=bottom=far=Infinity
      right=top=near=-Infinity
      reset=true
    }
    const vertical=Math.tan(camera.fov*Math.PI/360)
    const horizontal=vertical*aspect
    for(;projected<scans.length;projected++){
      const positions=scans[projected].geometry.attributes.position
      for(let i=0;i<positions.count;i++){
        point.fromBufferAttribute(positions,i).applyMatrix4(view)
        near=Math.max(near,point.z)
        far=Math.min(far,point.z)
        left=Math.min(left,point.x-horizontal*point.z)
        right=Math.max(right,point.x+horizontal*point.z)
        bottom=Math.min(bottom,point.y-vertical*point.z)
        top=Math.max(top,point.y+vertical*point.z)
      }
    }
    if(reset)anchor.set((left+right)/2,(bottom+top)/2,(near+far)/2)
    const depth=Math.max((right-anchor.x)/horizontal,(anchor.x-left)/horizontal,
      (top-anchor.y)/vertical,(anchor.y-bottom)/vertical,near+camera.near)
    camera.far=Math.max(camera.far,depth-far+(depth-anchor.z))
    if(!reset&&depth<=distance)return
    distance=depth+Math.max(2*camera.near,(depth-anchor.z)*.1)
    camera.position.set(anchor.x,anchor.y,distance).applyMatrix4(rotation)
    controls.target.copy(anchor).applyMatrix4(rotation)
    controls.update()
  }
  function reset(overview=false){
    camera.fov=overview?48:fov
    if(live){
      following=false
      autoFit=true
      fit(true)
    }else if(overview){
      fit(true)
    }else{
      camera.position.set(0,0,0)
      const center=scans[0].geometry.boundingSphere.center.clone().applyMatrix4(cloud.matrix)
      controls.target.set(0,0,center.z)
    }
    controls.update()
    draw()
  }
  world.onResize(()=>{if(autoFit)fit();draw()})
  return {
    append({xyz,rgb,position}){
      const geo=new T.BufferGeometry()
      geo.setAttribute('position',new T.BufferAttribute(xyz,3))
      geo.setAttribute('rgb',new T.BufferAttribute(rgb,3,!meta.linear))
      const points=new T.Points(geo,history)
      points.visible=false
      scans.push(points)
      cloud.add(points)
      if(live){
        if(position)focus=new T.Vector3().fromArray(position).applyMatrix4(cloud.matrix)
        if(autoFit)fit()
        if(following&&focus){
          camera.position.sub(controls.target).add(focus)
          controls.target.copy(focus)
          controls.update()
        }
      }else if(scans.length===1){
        geo.computeBoundingSphere()
        reset()
      }
    },
    follow(enabled){
      if(!enabled){reset(true);return}
      if(!focus)return
      following=true
      autoFit=false
      camera.position.sub(controls.target).add(focus)
      controls.target.copy(focus)
      controls.update()
      draw()
    },
    show(index,highlight){
      if(overlay)overlay.visible=false
      for(let i=current+1;i<=index;i++)scans[i].visible=true
      for(let i=index+1;i<=current;i++)scans[i].visible=false
      current=index
      if(highlight&&current>=0){
        if(!overlay){
          overlay=new T.Points(scans[current].geometry,red)
          overlay.renderOrder=1
          cloud.add(overlay)
        }
        overlay.geometry=scans[current].geometry
        overlay.visible=true
      }
      draw()
    },
    reset,
    dispose(){
      cancelAnimationFrame(rendering)
      controls.dispose()
      world.dispose()
      red.dispose()
      history.dispose()
    }
  }
}

const table=Uint32Array.from({length:256},(_,n)=>{
  for(let i=0;i<8;i++)n=(n>>>1)^((n&1)?0xedb88320:0)
  return n
})
function parseNativeRgb(buffer,seq,previous){
  const bytes=new Uint8Array(buffer),header=new DataView(buffer)
  const count=header.getUint32(16,true),time=header.getBigUint64(8,true)
  if(header.getUint32(0,false)!==0x52474231||header.getUint32(4,true)!==seq||
      !count||buffer.byteLength!==40+count*15||time<=previous)throw Error('真彩帧顺序或点数错误')
  let crc=-1
  for(let i=0;i<36;i++)crc=table[(crc^bytes[i])&255]^(crc>>>8)
  for(let i=40;i<bytes.length;i++)crc=table[(crc^bytes[i])&255]^(crc>>>8)
  if((~crc>>>0)!==header.getUint32(36,true))throw Error('XYZ/RGB 字节校验失败')
  return {time,count,position:[20,24,28].map(i=>header.getFloat32(i,true)),...unpackRgb(bytes.subarray(40))}
}

// Keep a bounded number of HTTP requests in progress. Promise.all retains
// sequence order regardless of response order. Only display validated points.
export async function readNativeRange(job,start,end,previous,signal,onFrame){
  const base='/api/capture/livo/'+encodeURIComponent(job)+'/'
  for(let seq=start;seq<=end;){
    const batch=Array.from({length:Math.min(4,end-seq+1)},async(_,i)=>{
      const response=await fetch(base+(seq+i),{signal})
      if(response.status!==200)throw Error('真彩帧读取失败 · '+(seq+i))
      return response.arrayBuffer()
    })
    for(const buffer of await Promise.all(batch)){
      if(signal.aborted)return
      const frame=parseNativeRgb(buffer,seq,previous)
      onFrame(frame,seq++)
      previous=frame.time
    }
  }
}

// Load the same checksummed frames used by the live canvas. Play on the
// exposure clock even when local archive reads run faster than the sensor.
export async function readNativeRgb(info,signal,onHeader,onFrame){
  let first,points=0
  if(!info.rgbVerified||!info.rgbReceived||!info.level)throw Error('真彩存档不完整')
  await readNativeRange(info.job,1,info.rgbReceived,0n,signal,(frame,seq)=>{
    if(!first){
      first=frame.time
      onHeader({recording:info.recording||info.job,frames:info.rgbReceived,level:info.level,
        duration:Number(BigInt(info.rgbStamp)-first)/1e9})
    }
    points+=frame.count
    if(seq===info.rgbReceived&&(points!==info.rgbReceivedPoints||frame.time!==BigInt(info.rgbStamp))){
      throw Error('真彩累计与存档不一致')
    }
    onFrame({...frame,time:Number(frame.time-first)/1e9})
  })
}
