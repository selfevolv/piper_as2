<script setup>
import {darkView,viewBackground} from '../../shared/renderers/viewTheme.js'
import {computed,onMounted,onBeforeUnmount,ref,watch} from 'vue'
import {useDocumentVisibility} from '@vueuse/core'
import {useLivePose} from '../../perception/state/useLivePose.js'
import {localRobot,localStage} from './localStage.js'
import * as THREE from 'three'
import {OrbitControls} from 'three/addons/controls/OrbitControls.js'
import {placeCloud,scanScene,scanXYZ} from './scanLayers.js'
import {useAccumulatedCloud} from './useAccumulatedCloud.js'

const props=defineProps(['layers','pose','state','planner','path','visible'])
const scan=computed(()=>props.planner==='SCAN')
const historySelected=ref(false)
const history=computed(()=>scan.value&&historySelected.value)
const canvas=ref(null),count=ref(0),samples=ref(0),error=ref('')
let renderer,controls,resize,scene,camera,cloud,fan,best,obstacles,guide
let debug,robot
const lifetime=new AbortController()
const visibility=useDocumentVisibility()
const showRobot=computed(()=>props.visible&&visibility.value==='visible')
const {cloud:accumulated,status:historyStatus}=useAccumulatedCloud(()=>
 history.value&&showRobot.value&&props.pose?props.state.localView:null)
const selectedCloud=computed(()=>history.value?accumulated.value:props.layers.cloud)
const historyAge=computed(()=>accumulated.value?Math.max(0,(performance.now()-accumulated.value.sampled)/1000).toFixed(1):'')
const modelReady=ref(false),modelFailed=ref(false)
const {angles,joints}=useLivePose(()=>modelReady.value&&showRobot.value&&!!props.state?.connected)
const modelStatus=computed(()=>{
 if(modelFailed.value)return '模型不可用'
 if(!modelReady.value)return ''
 if(joints.value)return angles.value?'实测姿态':'实测关节 · 倾角示意'
 return angles.value?'实测倾角 · 关节示意':'模型示意'
})
watch([modelReady,angles,joints],([ready,rpy,positions])=>{
 if(!ready)return
 robot(rpy,positions)
 render()
})
let loading=false
async function startRobot(){
 if(!scene||loading||robot||!showRobot.value)return
 loading=true
 try{
  robot=await localRobot(scene,lifetime.signal)
  modelReady.value=!!robot
  modelFailed.value=false
 }catch{modelFailed.value=true}
 finally{loading=false}
}
watch(showRobot,startRobot)
const overlays=ref({occupied:true,inflated:false,search:true,trials:true,cylinders:true})
const collisionLabel=hit=>hit===1?'命中':hit===0?'未命中':'越界'
const totals=ref({occupied:0,inflated:0}),stats=ref({})
function toggle(key){
 overlays.value[key]=!overlays.value[key]
 debug?.toggle(key,overlays.value[key])
 render()
}
function updateOverlay(key,data){
 if(!debug)return
 try{
  if(key==='attempts')stats.value=debug.attempts(data||[])
  else totals.value[key]=debug.voxels(key,data)
 }catch{
  if(key==='attempts')stats.value=debug.attempts([])
  else totals.value[key]=debug.voxels(key,null)
 }
 render()
}
// Stop tracking live payloads while hidden. Rebuild once from the latest frame on reveal.
function watchVisible(source,update){
 const paused=Symbol()
 watch(()=>props.visible?source():paused,value=>{if(value!==paused)update(value)})
}
for(const key of ['occupied','inflated','attempts'])watchVisible(()=>props.layers[key],data=>updateOverlay(key,data))
watchVisible(()=>props.layers.cylinders,data=>{debug?.cylinders(data);render()})
let drawFrame=null,sizeDirty=true
function render(){
 if(!props.visible||!renderer||drawFrame!==null)return
 drawFrame=requestAnimationFrame(()=>{
  drawFrame=null
  if(!props.visible)return
  // Resizing clears the WebGL buffer. Resize and paint in the same frame.
  if(sizeDirty){
   const {clientWidth:w,clientHeight:h}=canvas.value
   if(!w||!h)return
   renderer.setSize(w,h,false)
   camera.aspect=w/h
   camera.zoom=Math.min(1,Math.max(.55,camera.aspect*1.55))
   camera.updateProjectionMatrix()
   sizeDirty=false
  }
  renderer.render(scene,camera)
 })
}
const cameraKey='as2.patrol.localCamera.v2'
function rememberCamera(){
 try{sessionStorage.setItem(cameraKey,JSON.stringify(camera.position.toArray()))}catch{}
}
function setView(position){
 if(!controls)return
 controls.target.set(0,.12,-.78)
 camera.position.set(0,3.14,1.74)
 if(Array.isArray(position)&&position.length===3&&position.every(Number.isFinite)){
  const saved=new THREE.Vector3(...position)
  const distance=saved.distanceTo(controls.target)
  if(distance>=controls.minDistance&&distance<=controls.maxDistance)camera.position.copy(saved)
 }
 controls.update()
 render()
}
function reset(){
 setView()
 try{sessionStorage.removeItem(cameraKey)}catch{}
}
function sideView(){
 if(!controls)return
 controls.target.set(0,.24,0)
 camera.position.set(2.1,.48,0)
 controls.update()
 render()
}
defineExpose({reset,sideView})
function positions(object,xyz,colors){
 const g=new THREE.BufferGeometry()
 g.setAttribute('position',new THREE.Float32BufferAttribute(xyz,3))
 if(colors)g.setAttribute('color',new THREE.Float32BufferAttribute(colors,3))
 object.geometry.dispose()
 object.geometry=g
 object.visible=xyz.length>0
}
const bytes=data=>Uint8Array.from(atob(data),c=>c.charCodeAt(0))
function updateCloud(){
 if(!cloud)return
 const data=selectedCloud.value
 try{
  const packed=scanXYZ(data?.data)
  const n=packed.length/3
  if(n&&(!cloud.geometry.attributes.position||cloud.geometry.attributes.position.count<n)){
   cloud.geometry.dispose()
   cloud.geometry=new THREE.BufferGeometry()
   const capacity=THREE.MathUtils.ceilPowerOfTwo(n)
   for(const name of ['position','color']){
    const buffer=new THREE.BufferAttribute(new Float32Array(3*capacity),3)
    cloud.geometry.setAttribute(name,buffer.setUsage(THREE.DynamicDrawUsage))
   }
  }
  const {position,color}=cloud.geometry.attributes
  const shade=new THREE.Color(),low=new THREE.Color(0x397bff),high=new THREE.Color(0x61f6e5)
  for(let i=0;i<packed.length;i+=3){
   const z=packed[i+1]
   position.setXYZ(i/3,packed[i],z,packed[i+2])
   shade.lerpColors(low,high,THREE.MathUtils.clamp(z/1.2,0,1))
   color.setXYZ(i/3,shade.r,shade.g,shade.b)
  }
  if(n)for(const attr of [position,color]){
   attr.clearUpdateRanges()
   attr.addUpdateRange(0,packed.length)
   attr.needsUpdate=true
  }
  count.value=n
 }catch{count.value=0}
 cloud.geometry.setDrawRange(0,count.value)
 cloud.visible=count.value>0
 render()
}
function updateFan(){
 if(!fan)return
 const coords=[],colors=[]
 samples.value=0
 try{
  const data=new DataView(bytes(props.layers.fan||'').buffer)
  for(let i=0;i<data.byteLength;){
   const color=new THREE.Color().setRGB(data.getUint8(i)/255,data.getUint8(i+1)/255,data.getUint8(i+2)/255,THREE.SRGBColorSpace)
   const n=data.getUint8(i+3)
   i+=4
   if(n<2||i+n*4>data.byteLength)throw Error()
   let last
   for(let j=0;j<n;j++,i+=4){
    const point=[-data.getInt16(i+2,true)/1000,.03,-data.getInt16(i,true)/1000]
    if(last){
     coords.push(...last,...point)
     colors.push(color.r,color.g,color.b,color.r,color.g,color.b)
    }
    last=point
   }
   samples.value++
  }
 }catch{coords.length=colors.length=samples.value=0}
 positions(fan,coords,colors)
 render()
}
function updateMap(){
 if(!obstacles)return
 const [x,y,a]=props.pose||[]
 const c=Math.cos(a),s=Math.sin(a)
 const grid=props.layers.grid
 const cells=[],line=[]
 if(Number.isFinite(a)){
  if(grid?.hits){
   const {origin,res,w,hits,yaw}=grid
   const dx=origin[0]-x,dy=origin[1]-y
   const left=dx*s-dy*c,back=-dx*c-dy*s
   const ca=Math.cos(yaw-a)*res,sa=Math.sin(yaw-a)*res
   // Occupied cells are a 2D projection. Never infer vertical extent from them.
   for(let i=0;i<hits.length;i++)if(hits[i]===3){
    const u=i%w+.5,v=Math.floor(i/w)+.5
    const px=left-sa*u-ca*v,pz=back-ca*u+sa*v
    const du=sa*.5,dv=ca*.5
    cells.push(px+du+dv,.005,pz+dv-du,px-du+dv,.005,pz-dv-du,px-du-dv,.005,pz-dv+du,
               px+du+dv,.005,pz+dv-du,px-du-dv,.005,pz-dv+du,px+du-dv,.005,pz+dv+du)
   }
  }
  for(const [u,v] of props.path||[])line.push((u-x)*s-(v-y)*c,.025,-(u-x)*c-(v-y)*s)
 }
 positions(obstacles,cells)
 positions(guide,line)
 guide.computeLineDistances()
 render()
}
function updateBest(){
 if(!best)return
 const points=props.layers.trajectory||[]
 const [x,y,a]=props.pose||[]
 const c=Math.cos(a),s=Math.sin(a)
 const vertices=points.map(([u,v],i)=>new THREE.Vector3((u-x)*s-(v-y)*c,props.layers.heights?.[i]??.045,-(u-x)*c-(v-y)*s))
 best.geometry.dispose()
 best.visible=vertices.length>1&&Number.isFinite(a)
 best.geometry=best.visible?new THREE.TubeGeometry(new THREE.CatmullRomCurve3(vertices),vertices.length*2,.032,8,false):new THREE.BufferGeometry()
 render()
}
function positionCloud(){
 if(!cloud)return
 const layer=history.value?selectedCloud.value:null
 placeCloud(cloud,layer?.odomToBase,layer?.origin)
 render()
}
watchVisible(()=>selectedCloud.value?.data,updateCloud)
watchVisible(()=>history.value?selectedCloud.value:null,positionCloud)
watchVisible(()=>props.layers.fan,updateFan)
watchVisible(()=>[props.layers.trajectory,props.pose],updateBest)
watchVisible(()=>[props.layers.grid,props.path,props.pose],updateMap)
onMounted(()=>{
 const el=canvas.value
 try{renderer=new THREE.WebGLRenderer({canvas:el,antialias:true})}
 catch{error.value='浏览器未启用 WebGL，二维图仍可使用';return}
 renderer.setPixelRatio(Math.min(2,devicePixelRatio))
 scene=new THREE.Scene()
 debug=scanScene(scene)
 if(props.visible)debug.cylinders(props.layers.cylinders)
 debug.toggle('inflated',false)
 camera=new THREE.PerspectiveCamera(48,1,.025,50)
 controls=new OrbitControls(camera,el)
 controls.enablePan=false
 controls.minDistance=.65
 controls.maxDistance=10
 controls.maxPolarAngle=Math.PI/2-.02
 controls.addEventListener('change',render)
 controls.addEventListener('end',rememberCamera)
 localStage(scene)
 startRobot()
 cloud=new THREE.Points(new THREE.BufferGeometry(),new THREE.PointsMaterial({
  vertexColors:true,size:.045,transparent:true,opacity:.87,depthWrite:false
 }))
 cloud.frustumCulled=false // Local cloud changes bounds every frame.
 obstacles=new THREE.Mesh(new THREE.BufferGeometry(),new THREE.MeshBasicMaterial({color:0xff4864,side:THREE.DoubleSide,transparent:true,opacity:.72,depthWrite:false}))
 guide=new THREE.Line(new THREE.BufferGeometry(),new THREE.LineDashedMaterial({color:0x80b7ff,dashSize:.11,gapSize:.06}))
 fan=new THREE.LineSegments(new THREE.BufferGeometry(),new THREE.LineBasicMaterial({vertexColors:true,transparent:true,opacity:.34,depthWrite:false}))
 fan.renderOrder=2
 best=new THREE.Mesh(new THREE.BufferGeometry(),new THREE.MeshBasicMaterial({color:0x40ffd1,transparent:true}))
 best.renderOrder=3
 scene.add(cloud,fan,best,guide,obstacles)
 watch(darkView,dark=>{
  renderer.setClearColor(viewBackground.value)
  guide.material.color.setHex(dark?0x80b7ff:0x2264c9)
  best.material.color.setHex(dark?0x40ffd1:0x008870)
  render()
 },{immediate:true})
 resize=new ResizeObserver(()=>{
  sizeDirty=true
  render()
 })
 resize.observe(el)
 let saved
 try{saved=JSON.parse(sessionStorage.getItem(cameraKey))}catch{}
 setView(saved)
 if(!props.visible)return
 updateCloud();positionCloud();updateFan();updateMap();updateBest()
 for(const key of ['occupied','inflated','attempts'])updateOverlay(key,props.layers[key])
})
onBeforeUnmount(()=>{
 lifetime.abort()
 if(drawFrame!==null)cancelAnimationFrame(drawFrame)
 resize?.disconnect()
 controls?.removeEventListener('end',rememberCamera)
 controls?.dispose()
 debug?.dispose()
 scene?.traverse(o=>{o.geometry?.dispose();o.material?.dispose()})
 renderer?.dispose()
})
</script>
<template>
 <section class="local-planner" aria-label="三维局部规划">
  <div class="plot">
   <canvas ref="canvas" :aria-label="scan?'三维点云与 SCAN 轨迹':planner==='MPPI'?'三维点云与 MPPI 候选轨迹':'三维点云与局部轨迹'" title="拖动旋转，滚轮缩放"/>
   <div v-if="error||(state?.connected&&!count&&(history||!totals.occupied))" class="notice">{{error||(!pose?'等待定位':history?historyStatus:'等待三维点云')}}</div>
   <div v-if="count||layers.grid?.hits||totals.occupied" class="legend">
    <template v-if="count">低 <i/> 高</template>
    <span v-if="layers.grid?.hits||totals.occupied">■ {{totals.occupied?'三维占用':'障碍投影'}}</span>
   </div>
   <span v-if="modelStatus&&(!count||!angles||!joints)" class="source">{{modelStatus}}</span>
  </div>
  <footer v-if="count||totals.occupied||scan">
   <div v-if="scan" class="scan-switches">
    <button v-if="layers.cylinders" type="button" :aria-pressed="overlays.cylinders"
     :title="'半径 '+(layers.cylinders.radius*100).toFixed(1)+' cm，球心为实际查询点'"
     :class="{clear:layers.cylinders.hits.every(v=>v===0)}" @click="toggle('cylinders')">双圆柱 · 前{{collisionLabel(layers.cylinders.hits[0])}} / 后{{collisionLabel(layers.cylinders.hits[1])}}</button>
    <button v-for="(label,key) in {occupied:'占用',inflated:'膨胀',search:'A* 搜索',trials:'候选'}" :key="key"
     type="button" :class="key" :aria-pressed="overlays[key]" @click="toggle(key)">{{label}} {{totals[key]??(key==='search'?stats.nodes:stats.candidates)}}</button>
   </div>
   <div v-if="scan" class="cloud-source" role="group" aria-label="点云来源">
    <button type="button" :aria-pressed="!history" @click="historySelected=false">实时点云</button>
    <button type="button" :aria-pressed="history" title="DUFOMap 清理动态残影，仅用于显示" @click="historySelected=true">累计点云</button>
   </div>
   <div v-if="count">{{count.toLocaleString()}} 点<template v-if="history"> · DUFOMap {{historyAge}} 秒前</template><template v-else-if="scan&&layers.trajectory"> · B 样条</template><template v-else-if="samples"> · {{samples}} 条候选</template></div>
   <details><summary>图例</summary>
   <div>{{modelStatus}} · 网格 0.5 m</div>
   <div v-if="scan&&layers.attempts?.length" class="trace-key">紫点 搜索 · 青线 绕行 {{stats.branches}} · 黄线 初始 · 绿线 候选 · 粉线 优化失败 {{stats.rejected}} · 青绿线 最终</div>
   <div v-else-if="samples"><em>低代价</em> → <strong>高代价</strong> · <b>碰撞</b> · 青绿线为最优轨迹</div>
   <div v-else>蓝虚线 全局路径 · 青绿线 局部轨迹</div>
   </details>
  </footer>
 </section>
</template>
<style scoped>
.platform .local-planner{border:none;border-radius:0;position:relative;display:grid;grid-template-rows:minmax(0,1fr) auto;min-height:0;min-width:0;background:var(--view-bg);color:var(--view-ink);overflow:hidden}
footer{background:var(--view-bg);font-size:12px}
em{color:#66edb2;font-style:normal}
footer details{margin-left:auto}
footer summary{cursor:pointer}
footer details[open],.scan-switches{flex-basis:100%}
footer{display:flex;align-items:center;flex-wrap:wrap;padding:5px 12px;color:var(--view-muted);line-height:1.7;font-variant-numeric:tabular-nums}
.scan-switches{display:flex;gap:5px;flex-wrap:wrap;margin-bottom:4px}
.scan-switches button{color:#ff8096;border:1px solid currentColor;background:#112940;font:inherit;border-radius:5px;padding:1px 6px;cursor:pointer}
.scan-switches button.inflated{color:#ffb464}
.scan-switches button.search{color:#d3a1ff}
.scan-switches button.trials,.scan-switches button.clear{color:#72edb1}
.scan-switches button[aria-pressed=false]{opacity:.55;text-decoration:line-through}
.cloud-source{display:flex;background:var(--view-tool);border:1px solid var(--view-edge);border-radius:6px;padding:2px;margin-right:8px}
.cloud-source button{color:var(--view-muted);font:inherit;background:transparent;border:0;border-radius:4px;padding:1px 7px;cursor:pointer}
.cloud-source button:hover,.cloud-source button[aria-pressed=true]{background:var(--view-hover);color:var(--view-ink)}
.trace-key{font-size:11px}
footer b{color:#ff5ffb}strong{color:#ff7562}
.plot{position:relative;display:grid;place-items:center;min-height:0}
canvas{position:absolute;inset:0;width:100%;height:100%;cursor:grab}
.notice,.legend{position:absolute;pointer-events:none;background:var(--view-tool);color:var(--view-ink);font-size:12px;padding:6px 10px;border-radius:6px}
.notice{top:54px}
.legend,.source{position:absolute;left:14px;bottom:12px;pointer-events:none;font-size:11px}
.source{color:var(--view-muted)}
.legend+.source{bottom:44px}
.legend{display:flex;gap:6px;align-items:center;flex-wrap:wrap;background:var(--view-tool)}
.legend span{color:#ff788a}
.legend i{display:inline-block;width:56px;height:4px;border-radius:3px;background:linear-gradient(90deg,#397bff,#61f6e5)}
</style>
