<script setup>
import {computed,ref,watch,onMounted,onBeforeUnmount} from 'vue'
import {useDocumentVisibility} from '@vueuse/core'
import * as T from 'three'
import {OrbitControls} from 'three/addons/controls/OrbitControls.js'
import {localRobot,localStage} from '../../navigation/map/localStage.js'
import {stage} from '../../shared/renderers/scene.js'
import {darkView} from '../../shared/renderers/viewTheme.js'
import {useLivePose} from '../../perception/state/useLivePose.js'

const props=defineProps(['visible','connected','frame','message'])
const host=ref(),error=ref(''),ready=ref(false)
const visibility=useDocumentVisibility()
const active=computed(()=>props.visible&&visibility.value==='visible')
const {angles,joints}=useLivePose(()=>ready.value&&active.value&&props.connected)
const lifetime=new AbortController()
let world,controls,robot,cloud,request
function draw(){
  if(!world||!active.value||request!=null)return
  request=requestAnimationFrame(()=>{
    request=null
    if(active.value)world.draw()
  })
}
function reset(){
  if(!controls)return
  controls.target.set(0,.32,-1.2)
  world.camera.position.set(.48,1.8,2.45)
  controls.update()
  draw()
}
defineExpose({reset})

// Input is ROS odom. Rotate about the synchronized footprint, preserving gravity.
function update(){
  if(!cloud||!active.value)return
  const frame=props.frame
  cloud.visible=!!frame
  if(frame){
    const {xyz,pose:[x,y,z,yaw]}=frame
    const c=Math.cos(yaw),s=Math.sin(yaw)
    let position=cloud.geometry.attributes.position
    if(!position||position.array.length<xyz.length){
      cloud.geometry.dispose()
      cloud.geometry=new T.BufferGeometry()
      position=new T.BufferAttribute(new Float32Array(xyz.length),3).setUsage(T.DynamicDrawUsage)
      cloud.geometry.setAttribute('position',position)
    }
    for(let i=0;i<xyz.length;i+=3){
      const dx=xyz[i]-x,dy=xyz[i+1]-y
      position.setXYZ(i/3,dx*s-dy*c,xyz[i+2]-z,-dx*c-dy*s)
    }
    position.needsUpdate=true
    cloud.geometry.setDrawRange(0,xyz.length/3)
  }
  draw()
}
watch([active,()=>props.frame],update)
watch([ready,angles,joints],()=>{
  robot?.(angles.value,joints.value)
  draw()
})
watch(darkView,dark=>{
  if(cloud)cloud.material.uniforms.dark.value=dark
  draw()
})
onMounted(async()=>{
  try{world=stage(host.value,{fov:53,pixels:2})}
  catch{error.value='无法启用 WebGL';return}
  const {camera,scene,canvas}=world
  canvas.setAttribute('aria-label','实时点云 · 第三人称跟随视角')
  camera.up.set(0,1,0)
  controls=new OrbitControls(camera,canvas)
  controls.enablePan=false
  controls.minDistance=.65
  controls.maxPolarAngle=Math.PI/2-.02
  controls.addEventListener('change',draw)
  localStage(scene)
  cloud=new T.Points(new T.BufferGeometry(),new T.ShaderMaterial({
    transparent:true,depthWrite:false,
    uniforms:{dark:{value:darkView.value},scale:{value:world.renderer.getPixelRatio()}},
    vertexShader:`
      uniform float scale;
      varying float height,fade;
      void main(){
        vec4 eye=modelViewMatrix*vec4(position,1.);
        gl_Position=projectionMatrix*eye;
        gl_PointSize=scale*clamp(17./max(.1,-eye.z),2.,7.);
        height=position.y;
        fade=1.-.68*smoothstep(6.,24.,-eye.z);
      }`,
    fragmentShader:`
      uniform bool dark;
      varying float height,fade;
      void main(){
        float r=length(gl_PointCoord-.5);
        vec3 low=dark?vec3(.22,.46,1.):vec3(.09,.24,.75);
        vec3 mid=dark?vec3(.19,.94,.89):vec3(.0,.56,.53);
        vec3 high=dark?vec3(1.,.77,.38):vec3(.84,.37,.04);
        vec3 tint=mix(mix(low,mid,smoothstep(0.,.8,height)),high,smoothstep(.8,2.,height));
        gl_FragColor=vec4(tint,fade*(1.-smoothstep(.28,.5,r)));
      }`
  }))
  cloud.frustumCulled=false
  scene.add(cloud)
  world.onResize(draw)
  reset()
  update()
  try{
    robot=await localRobot(scene,lifetime.signal)
    ready.value=!!robot
  }catch{error.value='模型不可用'}
})
onBeforeUnmount(()=>{
  lifetime.abort()
  controls?.dispose()
  cancelAnimationFrame(request)
  world?.dispose()
})
</script>

<template>
  <div ref="host" class="liveScan" title="拖动旋转，滚轮缩放">
    <span v-if="error||!frame" class="notice">{{error||(connected?message:'未连接')}}</span>
    <span v-if="frame" class="scale">低<i/>高</span>
    <span v-if="ready&&(!angles||!joints)" class="pose">{{joints?'倾角示意':angles?'关节示意':'模型示意'}}</span>
  </div>
</template>

<style scoped>
.liveScan{position:relative;overflow:hidden;background:radial-gradient(ellipse at 50% 66%,color-mix(in srgb,var(--view-bg),#508abd 18%),var(--view-bg) 75%);color:var(--view-muted)}
.liveScan :deep(canvas){display:block;width:100%;height:100%;cursor:grab}
.liveScan :deep(canvas:active){cursor:grabbing}
span{position:absolute;bottom:12px;font-size:11px;pointer-events:none;background:var(--view-tool);padding:4px 8px;border-radius:6px}
.notice{left:50%;transform:translateX(-50%);bottom:auto;top:54px}
.pose{right:12px}
.scale{left:12px;display:flex;align-items:center;gap:6px}
i{width:74px;height:4px;border-radius:2px;background:linear-gradient(90deg,#3875ff,#30f0e3 40%,#ffc462)}
</style>
