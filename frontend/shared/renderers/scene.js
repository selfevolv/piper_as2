import {watch} from 'vue'
import {viewBackground} from './viewTheme.js'
import {sceneResources} from './resources.js'
import * as T from 'three'
import {cloudPass} from './potree.js'
import {voxelLayer} from './voxelLayer.js'
import {cellSize,voxelGrid} from './sceneVoxels.js'
import {previewLayout,exteriorView,interiorView,eyeBlocked} from './previewView.js'

export function dragView(surface, move, zoom, hover) {
  let last
  surface.onpointerdown=e=>{
    surface.setPointerCapture(e.pointerId)
    last=e
  }
  surface.onlostpointercapture=surface.onpointerup=()=>{last=null}
  surface.onpointermove=e=>{
    if(!last)return hover?.(e)
    move(e.clientX-last.clientX,e.clientY-last.clientY,e)
    last=e
  }
  surface.onwheel=e=>{e.preventDefault();zoom(e.deltaY*.001)}
}

// Resolve the current parent every frame: simulation swaps its large and inset canvases.
export function stage(dom, {fov=48, near=.02, far=240, pixels=1.7, bg}){
  const scene=new T.Scene(),camera=new T.PerspectiveCamera(fov,1,near,far)
  const renderer=new T.WebGLRenderer({antialias:true,alpha:bg==null})
  const canvas=renderer.domElement
  renderer.setPixelRatio(Math.min(devicePixelRatio,pixels))
  if(bg!=null)renderer.setClearColor(bg)
  dom.prepend(canvas)
  camera.up.set(0,0,1)
  function draw(position,lens=camera){
    if(!canvas.parentElement)return
    const {clientWidth:w,clientHeight:h}=canvas.parentElement
    if(!w||!h)return
    const scale=renderer.getPixelRatio()
    if(canvas.width!==Math.floor(w*scale)||canvas.height!==Math.floor(h*scale))renderer.setSize(w,h,false)
    if(lens.isPerspectiveCamera)lens.aspect=w/h
    lens.updateProjectionMatrix()
    position?.()
    if(world.cloudPass&&lens.layers.isEnabled(0)){
      world.cloudPass.draw(lens,world.enhanced)
      renderer.autoClear=false
      try{renderer.render(scene,lens)}finally{renderer.autoClear=true}
    }else renderer.render(scene,lens)
  }
  let observer, frame
  function onResize(redraw, extra) {
    observer = new ResizeObserver(() => {
      cancelAnimationFrame(frame)
      frame = requestAnimationFrame(redraw)
    })
    observer.observe(dom)
    if (extra) observer.observe(extra)
  }
  function dispose(){
    observer?.disconnect()
    cancelAnimationFrame(frame)
    for(const resource of sceneResources(scene))resource.dispose()
    world.cloudPass?.dispose()
    renderer.dispose()
    renderer.forceContextLoss()
    canvas.remove()
  }
  const world={dom,canvas,scene,camera,renderer,draw,onResize,dispose,enhanced:true}
  return world
}

export function groundGrid(scene,size,steps,major,minor,z=0){
  const grid=new T.GridHelper(size,steps,major,minor)
  grid.rotation.x=Math.PI/2
  grid.position.z=z
  scene.add(grid)
  return grid
}

// Orbit in the AS2 frame (+Z up). Page-specific framing stays with the view.
export function orbit(surface,draw,{home,tilt,range,step=.009,vertical=step,hover,pan,panOnly,rotated}){
  const [azimuth,elevation,radius]=home
  const state={
    azimuth,elevation,radius,
    reset([az,el,r]=home){state.azimuth=az;state.elevation=el;state.radius=r;draw()},
    zoom(factor){state.radius=T.MathUtils.clamp(state.radius*factor,...range);draw()},
    offset(distance=state.radius,heading=0){
      const a=state.azimuth+heading,h=distance*Math.cos(state.elevation)
      return new T.Vector3(h*Math.cos(a),h*Math.sin(a),distance*Math.sin(state.elevation))
    }
  }
  dragView(surface,(dx,dy,e)=>{
    if(pan&&(e.shiftKey||e.buttons===2||panOnly?.()))pan(dx,dy)
    else{
      state.azimuth-=dx*step
      state.elevation=T.MathUtils.clamp(state.elevation+dy*vertical,...tilt)
      rotated?.()
    }
    draw()
  },delta=>state.zoom(Math.exp(delta)),hover)
  return state
}

// Reuse buffers between frames. Draw only the active vertices after a shorter update.
export function vertices(object,count){
  const geo=object.geometry
  if(!count&&geo.attributes.position){
    geo.dispose()
    for(const name of Object.keys(geo.attributes))geo.deleteAttribute(name)
  }else if(count&&(!geo.attributes.position||geo.attributes.position.count<count)){
    geo.dispose()
    const capacity=count>65536?count:T.MathUtils.ceilPowerOfTwo(Math.max(1,count))
    for(const name of object.material.vertexColors?['position','color']:['position']){
      geo.setAttribute(name,new T.BufferAttribute(new Float32Array(capacity*3),3))
    }
  }
  for(const attr of Object.values(geo.attributes)){
    attr.clearUpdateRanges()
    attr.addUpdateRange(0,count*3)
    attr.needsUpdate=true
  }
  geo.setDrawRange(0,count)
  object.frustumCulled=false
  object.visible=count>0
  return geo.attributes
}

export function trajectory(scene,color){
  const line=new T.Line(new T.BufferGeometry(),new T.LineBasicMaterial({color,depthTest:false}))
  const end=new T.Points(new T.BufferGeometry(),new T.PointsMaterial({color,depthTest:false,size:6,sizeAttenuation:false}))
  line.renderOrder=end.renderOrder=2
  scene.add(line,end)
  return (path=[])=>{
    const {position}=vertices(line,path.length)
    path.forEach(([x,y,z],i)=>position.setXYZ(i,x,y,z))
    const marker=vertices(end,path.length?1:0)
    if(path.length)marker.position.setXYZ(0,...path.at(-1))
  }
}

export function pointLayer(scene,size,heightColor){
  const points=new T.Points(new T.BufferGeometry(),new T.PointsMaterial({size,sizeAttenuation:false,vertexColors:true}))
  const tint=new T.Color()
  scene.add(points)
  return (data,cols=3,intensity=false,rgb=data?.rgb)=>{
    const count=data?data.length/cols:0
    const {position,color}=vertices(points,count)
    for(let i=0,j=0;i<count;i++,j+=cols){
      const z=data[j+2]
      position.setXYZ(i,data[j],data[j+1],z)
      if(rgb)tint.fromArray(rgb,j)
      else if(intensity)tint.setHSL(.63-.6*Math.min(1,Math.sqrt(Math.max(0,data[j+3])/255)),.94,.55)
      else heightColor(tint,z)
      color.setXYZ(i,tint.r,tint.g,tint.b)
    }
  }
}

export function mapLayer(world){
  const {renderer}=world
  const scene=new T.Scene()
  const cells=voxelLayer(scene)
  let pass
  world.cloudPass={
    draw(camera,enhanced){
      pass??=cloudPass(renderer,scene)
      pass.draw(camera,enhanced)
    },
    dispose(){
      pass?.dispose()
      for(const resource of sceneResources(scene))resource.dispose()
    }
  }
  return {
    scene,
    paint(xyz,step=0,rgb=xyz?.rgb,layout){
      if(step>0 || !xyz?.length)return cells.paint(xyz,step)
      const grid=voxelGrid()
      const colors=rgb&&new Float32Array(rgb.length)
      // Keep the first sample's color for each occupied cell.
      grid.accumulate(xyz,0,colors && ((offset,i)=>{
        colors[offset]=rgb[i]
        colors[offset+1]=rgb[i+1]
        colors[offset+2]=rgb[i+2]
      }))
      const {lo,hi}=layout??previewLayout(xyz,0,false)
      cells.paint(grid.xyz,cellSize,0,colors?.subarray(0,grid.length),[lo[2],Math.max(lo[2]+.01,hi[2])])
    },
    cut:cells.cut
  }
}

export function lidar(host,{cumulative=false,capture,project}={}){
  const world=stage(host,capture?{}:{bg:viewBackground.value})
  const {dom,scene,camera,draw,onResize,dispose}=world
  const grid=groundGrid(scene,24,24,0x446281,0x233950,-.31)
  grid.material.transparent=true
  grid.material.opacity=.38
  grid.material.depthWrite=false
  const axes=new T.AxesHelper(.45)
  scene.add(axes)
  const route=cumulative&&!capture?trajectory(scene,0x57e4ff):null
  const top=capture?new T.OrthographicCamera():null
  if(capture){
    // Layer zero contains the returns, regardless of the preview encoding.
    grid.layers.set(1)
    axes.layers.set(1)
  }
  function tint(c,z){
    return c.setHSL(.63-.6*T.MathUtils.clamp((z+.45)/2.1,0,1),.94,.55)
  }
  const map=cumulative?mapLayer(world):null
  const points=cumulative?null:pointLayer(scene,2.2,tint)
  const focus=new T.Vector3()
  const bounds=cumulative?new T.Box3():null
  let robotHeading=null
  let autoFit=cumulative,inside=false,layout,cutMode='auto'
  if(cumulative){
    const manual=()=>{autoFit=false}
    dom.addEventListener('pointerdown',manual)
    dom.addEventListener('wheel',manual,{passive:true})
  }
  const controls=orbit(dom,view,{home:[-1.08,.58,4.2],tilt:[-1.5,1.55],range:[.4,95],
    panOnly:()=>capture?.flat,
    pan(dx,dy){
      if(inside)return
      if(capture)capture.follow=false
      const lens=capture?.flat?top:camera
      const k=controls.radius/dom.clientHeight
      focus.addScaledVector(new T.Vector3().setFromMatrixColumn(lens.matrix,0),-k*dx)
      focus.addScaledVector(new T.Vector3().setFromMatrixColumn(lens.matrix,1),k*dy)
    }
  })
  function view(){
    const lens=capture?.flat?top:camera
    if(capture){
      if(capture.follow&&capture.track.length)focus.fromArray(capture.track.at(-1))
      lens.layers.disableAll()
      if(capture.cloud)lens.layers.enable(0)
      if(capture.grid)lens.layers.enable(1)
    }
    grid.visible=axes.visible=!inside
    if(lens===top){
      top.top=controls.radius/2
      top.bottom=-top.top
      top.right=top.top*dom.clientWidth/Math.max(1,dom.clientHeight)
      top.left=-top.right
      top.position.set(focus.x,focus.y,focus.z+100)
    }else if(inside){
      camera.near=.12
      controls.radius=T.MathUtils.clamp(controls.radius,1,7.2)
      camera.fov=T.MathUtils.radToDeg(2*Math.atan(controls.radius/5.5))
      camera.position.copy(focus)
      camera.lookAt(controls.offset(1,robotHeading??0).add(focus))
    }else{
      camera.near=.02
      camera.fov=48
      camera.position.copy(controls.offset()).add(focus)
      camera.lookAt(focus)
    }
    draw(null,lens)
    project?.(lens,dom.clientWidth,dom.clientHeight)
    capture?.project(lens,dom.clientWidth,dom.clientHeight)
  }
  function cutZ(){return cutMode==='auto'?layout?.cut??null:cutMode}
  function frame(){
    if(!autoFit||!layout)return view()
    const aspect=dom.clientWidth/Math.max(1,dom.clientHeight)
    const pose=exteriorView(layout,cutZ(),aspect)
    if(capture?.flat){
      const {hi,lo}=layout
      pose.orbit[2]=Math.max(1,(hi[0]-lo[0])/Math.max(.1,aspect),hi[1]-lo[1])*1.12
    }
    focus.fromArray(pose.focus)
    controls.reset(pose.orbit)
  }
  function reset(){
    if(!cumulative){focus.set(0,0,0);controls.reset();return}
    inside=false
    robotHeading=null
    autoFit=true
    cutMode='auto'
    map.cut(cutZ())
    frame()
  }
  function followRobot({position,heading}){
    focus.fromArray(position)
    robotHeading=heading
    view()
  }
  function enter(robot){
    const pose=layout&&(robot??interiorView(layout))
    if(!pose)return false
    inside=true
    autoFit=false
    cutMode=null
    map.cut(null)
    focus.fromArray(pose.position)
    robotHeading=robot?.heading??null
    // Orbit angles are relative to the live heading. Start level at 55° vertical FOV.
    controls.reset(robot?[0,0,5.5*Math.tan(T.MathUtils.degToRad(55/2))]:[pose.heading,-.18,4.8])
    return true
  }
  dom.oncontextmenu=e=>e.preventDefault()
  onResize(frame)
  points?.(null)
  view()
  const stopTheme=capture?null:watch(viewBackground,color=>{
    world.renderer.setClearColor(color)
    frame()
  })
  const viewer={zoom(factor){autoFit=false;controls.zoom(factor)},reset,dispose(){stopTheme?.();dispose()}}
  if(cumulative)return {
    attach(object){
      scene.add(object)
      view()
      return ()=>scene.remove(object)
    },
    track(path){route?.(path)},
    enhance(on){world.enhanced=on;view()},
    ...viewer,bounds,inside:enter,followRobot,refresh:frame,
    get interior(){return inside},
    get cutZ(){return cutZ()},
    get autoCut(){return layout?.cut??null},
    cut(z){cutMode=z;map.cut(cutZ());frame()},
    paint({xyz,step=0,cameraInit,levelled}){
      layout=previewLayout(xyz,step,cameraInit)
      map.paint(layout.xyz,step,xyz.rgb,layout)
      bounds.setFromArray(layout.xyz).expandByScalar(step/2)
      grid.position.z=levelled?-.02:layout.lo[2]-.02
      if(typeof cutMode==='number'&&(cutMode<=bounds.min.z||cutMode>=bounds.max.z))cutMode='auto'
      map.cut(cutZ())
      if(inside&&robotHeading===null&&eyeBlocked(layout,focus.toArray())){
        if(!enter())reset()
        return
      }
      frame()
    }
  }
  return {
    ...viewer,
    paint(data,cols,intensity){
      points(data,cols,intensity&&cols===4)
      draw()
    }
  }
}
