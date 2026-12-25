<script setup>
import Button from '../../shared/ui/Button.vue'
import {Timer,Square,ChevronsDown} from '@lucide/vue'
import ResizeGrip from '../../navigation/map/ResizeGrip.vue'
import SimulationRecorder from '../evaluation/SimulationRecorder.vue'
import SimulationTabs from './SimulationTabs.vue'
import {computed, shallowRef, ref, watch, onMounted, onBeforeUnmount, useTemplateRef} from 'vue'
import JointTable from '../../shared/components/JointTable.vue'
import {SvgIcon} from '../../app/workspace.js'
import PiperPanel from '../../shared/components/PiperPanel.vue'
import TwinPanel from '../../shared/components/TwinPanel.vue'

const arm=useTemplateRef('arm')
const layers=ref({reach:false,wire:false})
const plot=useTemplateRef('plot')
const twin=useTemplateRef('twin')
const keys=['FR','FL','RR','RL'].flatMap(leg=>['hip','thigh','calf'].map(part=>leg+'_'+part+'_joint'))
let drawnPose=null, trace=[]

function renderTrace(){
  const canvas=plot.value,ctx=canvas.getContext('2d')
  const {width:w,height:h}=canvas
  ctx.clearRect(0,0,w,h)
  ctx.strokeStyle='#dbe5ef';ctx.lineWidth=1
  for(let i=0;i<4;i++){ctx.beginPath();ctx.moveTo(0,10+i*40);ctx.lineTo(w,10+i*40);ctx.stroke()}
  if(!trace.length)return
  ctx.strokeStyle='#2561c8';ctx.lineWidth=3;ctx.beginPath()
  const start=Math.max(0,trace.at(-1).time-3)
  for(const s of trace)ctx.lineTo(w*(s.time-start)/3,h-8-s.position_m[2]*168)
  ctx.stroke()
}
function orientation([w,x,y,z]){
  const deg=v=>(v*180/Math.PI).toFixed(1)+'°'
  return '横滚 '+deg(Math.atan2(2*(w*x+y*z),1-2*(x*x+y*y)))+
    '　俯仰 '+deg(Math.asin(Math.max(-1,Math.min(1,2*(w*y-z*x)))))+
    '　偏航 '+deg(Math.atan2(2*(w*z+x*y),1-2*(y*y+z*z)))
}
function draw(s,motors){
  const active=s.valid, running=s.status==='running'
  // Suppress subpixel motion after impact. Telemetry and paused views stay exact.
  const pose=active?[...s.position_m,...s.quaternion_wxyz,...motors.map(m=>m.q)]:null
  const p=s.piper
  if(p)pose.push(...p.joints,p.gripper,...p.target,...(p.target_quat||[]),...p.place,...p.object,...p.command)
  if(!pose||!drawnPose||pose.length!==drawnPose.length||
    pose.some((v,i)=>!Number.isFinite(v)||Math.abs(v-drawnPose[i])>=(!running?1e-9:i<7||i>=25 ? .0005:.004))){
    twin.value?.update(s.quaternion_wxyz??null,active?motors:null,s.position_m,s,layers.value)
    drawnPose=pose
  }
  if(p)return
  if(active){
    trace.push(s)
    trace=trace.filter(p=>p.time>=s.time-3).slice(-200)
  }
  renderTrace()
}
const frame=shallowRef({}), latency=ref(0), error=ref(''), pending=ref(null)
const active=computed(()=>frame.value.valid)
const running=computed(()=>frame.value.status==='running')
const motors=computed(()=>keys.map(k=>({q:frame.value.joints_rad?.[k]})))
const snapshot=computed(()=>{
  const s=frame.value
  if(!s.valid)return s
  const [w,x,y,z]=s.quaternion_wxyz
  const yaw=Math.atan2(2*(w*z+x*y),1-2*(y*y+z*z))
  return {...s,truth:[...s.position_m.slice(0,2),yaw],angles:motors.value.map(m=>m.q),phase:s.status}
})
const requests={start_piper:'正在加载联合模型',whole_body:'发送中',start:'正在加载',step:'单步执行中',reset:'正在重置',stop:'正在停止',resume:'正在启动',slow:'正在切换',pause:'正在暂停'}
const phase=computed(()=>error.value?'状态待确认':requests[pending.value]||(!frame.value.status?'':
  !active.value?'已停止':running.value?'运行中 · '+frame.value.speed+'×':'已暂停'))

const disabled=op=>!!pending.value||(running.value?['step','resume','slow'].includes(op):op==='pause')
watch(frame,(s,last)=>{
  if(!s.piper&&last.instance===s.instance&&last.frame===s.frame&&last.valid===s.valid)return
  if(!s.valid||last.instance!==s.instance){trace=[];drawnPose=null}
  draw(s,motors.value)
})

watch(layers,()=>twin.value?.update(frame.value.quaternion_wxyz,motors.value,frame.value.position_m,frame.value,layers.value),{deep:true})
let timer, request, queued
function control(data){
  if(!frame.value.piper)return
  if(pending.value==='whole_body')queued=data
  else exchange('whole_body',data)
}
async function exchange(op=null,data={}){
  if(pending.value)return
  clearTimeout(timer)
  request?.abort()
  const current=request=new AbortController(), start=performance.now()
  pending.value=op
  if(op)error.value=''
  try{
    const res=await fetch(op?'/api/simulation':'/api/robot-state?source=mujoco',{
      method:op?'POST':'GET',headers:op?{'Content-Type':'application/json'}:undefined,
      signal:AbortSignal.any([current.signal,AbortSignal.timeout(op?.startsWith('start')?60000:3000)]),
      body:op?JSON.stringify({...data,op,instance:frame.value.instance}):undefined
    })
    const state=await res.json()
    if(current.signal.aborted)return
    if(!res.ok||state.error)throw Error(state.error||'仿真请求失败')
    if(state.valid)error.value=''
    latency.value=performance.now()-start
    frame.value=state
  }catch(e){
    if(current.signal.aborted)return
    error.value=e.name==='TimeoutError'?'仿真请求超时，请检查本机服务':e.message
    queued=null
    if(!op)frame.value={status:'stopped',valid:false}
  }finally{
    if(!current.signal.aborted){
      pending.value=null
      if(queued&&frame.value.piper){
        const next=queued
        queued=null
        control(next)
      }else timer=setTimeout(()=>exchange(),running.value?33:550)
    }
  }
}
onMounted(()=>exchange())
onBeforeUnmount(()=>{
  clearTimeout(timer)
  request?.abort()
})
</script>

<template>
  <Teleport to="#physicsActions" defer>
    <div class="simModes">
      <SimulationTabs physics/>
      <a class="sample-link" title="点云示例" aria-label="点云示例" href="/pointcloud">
        <SvgIcon name="scan"/><span>点云示例</span>
      </a>
      <div class="physicsRecorder">
        <SimulationRecorder mode="mujoco" :frame="snapshot" :available="active"/>
      </div>
    </div>
  </Teleport>
  <div class="experiment">
    <section class="experiment-view">
      <TwinPanel :piper="frame.piper" home-label="视角复位" :title="frame.piper?'AS2 × PiPER · MuJoCo':'AS2 · MuJoCo'" @target="arm?.drag($event)" :mode="active?'动力学反馈':'模型预览'" ref="twin" physical
        :angles="active?orientation(frame.quaternion_wxyz):'横滚 —　俯仰 —　偏航 —'" />
      <div class="transport" role="group" aria-label="仿真播放控制" id="transport">
        <template v-if="!active">
          <Button size="sm" data-op="start" :disabled="disabled('start')" @click="exchange('start')">
            <SvgIcon name="lab"/>{{pending==='start'?'加载中…':'加载 AS2'}}
          </Button>
          <Button size="sm" variant="outline" data-op="start_piper" :disabled="disabled('start_piper')" @click="exchange('start_piper')">
            {{pending==='start_piper'?'加载中…':'加载 AS2 + PiPER'}}
          </Button>
        </template>
        <template v-else>
          <Button size="sm" :variant="running?'outline':'default'" data-op="resume" :disabled="disabled('resume')" @click="exchange('resume')" :class="{primary:!running}">
            <SvgIcon name="play"/>运行
          </Button>
          <Button size="sm" variant="outline" data-op="slow" :disabled="disabled('slow')" @click="exchange('slow')"><ChevronsDown/>慢放 0.2×</Button>
          <Button size="sm" :variant="running?'default':'outline'" data-op="pause" :disabled="disabled('pause')" @click="exchange('pause')" :class="{primary:running}">
            <SvgIcon name="pause"/>暂停
          </Button>
          <Button size="sm" variant="outline" data-op="step" :disabled="disabled('step')" @click="exchange('step')">
            <SvgIcon name="nextFrame"/>单步
          </Button>
          <Button size="sm" variant="outline" data-op="reset" :disabled="disabled('reset')" @click="exchange('reset')">
            <SvgIcon name="reset"/>重置
          </Button>
          <Button size="sm" variant="outline" data-op="stop" :disabled="disabled('stop')" @click="exchange('stop')"><Square/>停止</Button>
        </template>
      </div>
    </section>
    <ResizeGrip/>
    <section class="instrument" data-resize-panel>
      <div class="bar"><h2>{{frame.piper?'全身协同':active?'无驱动落地':'仿真状态'}}</h2><span v-if="phase" id="phase" :data-state="error?'error':frame.status" role="status" v-text="phase"></span></div>
      <div class="clockline">
        <div><Timer :size="16"/>仿真时间 <b id="simTime">{{active?frame.time.toFixed(3):'—'}}</b><span v-if="active"> 秒</span></div>
        <span v-if="active" id="simFrame">第 {{frame.frame}} 帧</span>
      </div>
      <PiperPanel v-if="frame.piper" ref="arm" :key="frame.instance" :state="frame.piper" v-model:layers="layers" @command="control"/>
      <dl v-show="!frame.piper" class="readings">
        <div><dt>机身高度</dt><dd id="height" v-text="active?frame.position_m[2].toFixed(3)+' m':'—'"></dd></div>
        <div><dt>接触点</dt><dd id="touches" v-text="active?frame.contacts:'—'"></dd></div>
        <div><dt>时间步长</dt><dd id="dt" v-text="active?(frame.step*1000).toFixed(1)+' ms':'—'"></dd></div>
        <div><dt>状态往返</dt><dd id="rtt" v-text="active?latency.toFixed(0)+' ms':'—'"></dd></div>
      </dl>
      <div v-show="active&&!frame.piper" class="trace">
        <div>高度变化 · m <span>最近 3 秒</span></div>
        <canvas ref="plot" id="trace" width="520" height="136" aria-label="近三秒机身高度变化"></canvas>
      </div>
      <JointTable v-if="active&&!frame.piper" physical :angles="active?snapshot.angles:undefined"/>
      <div class="run-id" id="runId" v-text="active?'实例  '+frame.instance.slice(0,12)+'   ·   Z 轴向上':'平地实验 · Z 轴向上'"></div>
    </section>
  </div>
  <div id="physicsNote" :class="{warn:!!error}" role="status" v-text="error"></div>
</template>

<style scoped>
.experiment .clockline>div{display:flex;align-items:center;gap:5px}
.experiment .instrument .readings{gap:1px;padding:0;border:1px solid var(--edge);border-radius:10px;overflow:hidden;background:var(--edge)}
.experiment .readings>div{background:var(--field);padding:10px 14px}
.experiment .readings dd{font-variant-numeric:tabular-nums}
.experiment #transport [data-op=stop]{color:var(--danger);background:color-mix(in srgb,var(--danger) 8%,var(--panel));border-color:color-mix(in srgb,var(--danger) 30%,var(--edge))}
.experiment #transport [data-op=stop]:enabled:hover{background:color-mix(in srgb,var(--danger) 18%,var(--panel))}
</style>
