<script setup>
import Button from '../../shared/ui/Button.vue'

import {computed,ref,onBeforeUnmount} from 'vue'
import {Euler,Quaternion,MathUtils} from 'three'

const {state}=defineProps({state:{type:Object,required:true}})
const layers=defineModel('layers')
const emit=defineEmits(['command'])
const fmt=(v,d=3)=>Number.isFinite(v)?v.toFixed(d):'—'
const list=(v,d)=>v?.map(n=>fmt(n,d)).join('  ')||'—'
const rounded=v=>v.map(n=>+n.toFixed(4))
function rpy([w,x,y,z]){
  const e=new Euler().setFromQuaternion(new Quaternion(x,y,z,w),'ZYX')
  return [e.x,e.y,e.z].map(MathUtils.radToDeg)
}
const phases={approach:'接近',descend:'下降',closing:'夹紧',lift:'抬升',transport:'搬运',lower:'放置',release:'释放',retreat:'撤回',done:'完成',failed:'失败'}
const modes={ARM_ONLY:'固定底盘',WHOLE_BODY:'全身协同',AUTO:'自动搬放'}
const mode=ref(modes[state.mode]?state.mode:'WHOLE_BODY')
const target=ref(rounded(state.target||state.ee))
const place=ref(rounded(state.place||state.object||state.ee))
const grip=ref(Math.round(1000*state.gripper))
const angles=ref(rounded(rpy(state.target_quat||state.quat)))
const lock=ref(state.mode!=='IDLE'&&!!state.target_quat)
const auto=computed(()=>mode.value==='AUTO')
const valid=computed(()=>[...target.value,...(auto.value?place.value:[]),...(lock.value?angles.value:[]),grip.value].every(Number.isFinite))
function select(key){
  mode.value=key
  if(auto.value&&state.object)target.value=rounded(state.object)
}
const jogs={'前':[.12,0,0],'后':[-.12,0,0],'左':[0,.12,0],'右':[0,-.12,0],'左转':[0,0,.24],'右转':[0,0,-.24]}
let timer
function stopJog(){
  if(!timer)return
  clearInterval(timer)
  timer=null
  emit('command',{mode:'IDLE'})
}
function jog(event,velocity){
  if(timer||event.button!==0)return
  event.currentTarget.setPointerCapture(event.pointerId)
  const send=()=>emit('command',{mode:'MANUAL',velocity})
  send()
  timer=setInterval(send,70)
}
onBeforeUnmount(stopJog)
function apply(){
  if(!valid.value)return
  const data={mode:mode.value,target:target.value.slice(),gripper:grip.value/1000}
  if(auto.value)data.place=place.value.slice()
  else if(lock.value){
    const [x,y,z]=angles.value.map(MathUtils.degToRad)
    const q=new Quaternion().setFromEuler(new Euler(x,y,z,'ZYX'))
    data.quat=[q.w,q.x,q.y,q.z]
  }
  emit('command',data)
}
function drag(point){
  target.value=rounded(point)
  if(!auto.value)apply()
}
defineExpose({drag})
const margin=i=>{
  const bounds=state.ranges?.[i]
  return bounds?Math.min(state.joints[i]-bounds[0],bounds[1]-state.joints[i]):null
}
</script>

<template>
  <div class="piper">
    <div class="ws-switch">
      <Button variant="ghost" size="sm" v-for="(label,key) in modes" :key="key" :aria-pressed="mode===key" @click="select(key)">{{label}}</Button>
    </div>
    <div class="row"><b>{{auto?'抓取点':'末端目标'}} · m</b><Button variant="outline" size="sm" v-if="auto&&state.object" @click="target=rounded(state.object)">取仿真真值</Button>
      <Button variant="outline" size="sm" v-else @click="target=rounded(state.ee);angles=rounded(rpy(state.quat))">读取当前</Button></div>
    <div class="fields"><label v-for="(axis,i) in 'XYZ'" :key="axis">{{axis}}<input type="number" step=".01" v-model.number="target[i]"></label></div>
    <small>拖动橙球调整 XY，按住 Shift 拖动调整高度{{auto?'，点击开始执行':'，实时下发'}}</small>
    <template v-if="auto">
      <b>放置点 · m</b>
      <div class="fields"><label v-for="(axis,i) in 'XYZ'" :key="axis">{{axis}}<input type="number" step=".01" v-model.number="place[i]"></label></div>
    </template>
    <template v-else>
      <label><input type="checkbox" v-model="lock"> 指定姿态 · RPY °</label>
      <div class="fields" v-if="lock"><label v-for="(axis,i) in 'RPY'" :key="axis">{{axis}}<input type="number" step="1" v-model.number="angles[i]"></label></div>
      <label class="row">夹爪<input type="range" min="0" max="70" v-model.number="grip">{{grip}} mm</label>
    </template>
    <div class="row"><Button size="sm" :disabled="!valid" @click="apply">{{auto?'开始搬放':'应用目标'}}</Button>
      <Button variant="outline" size="sm" @click="emit('command',{mode:'IDLE'})">结束控制</Button></div>
    <details @toggle="!$event.target.open&&stopJog()"><summary>底盘接管 · 按住移动</summary>
      <div class="fields"><Button variant="outline" size="sm" v-for="(v,label) in jogs" :key="label"
        @pointerdown="jog($event,v)" @lostpointercapture="stopJog" @pointerup="stopJog"
        @pointercancel="stopJog">{{label}}</Button></div>
    </details>
    <div role="status" class="row"><b>{{modes[state.mode]||state.mode}}</b><span>{{phases[state.phase]||state.phase}}</span></div>
    <div role="alert" v-if="state.error">{{state.error}}</div>
    <div class="row"><label><input type="checkbox" v-model="layers.reach"> 臂展上界</label><label><input type="checkbox" v-model="layers.wire"> 几何线框</label></div>
    <dl>
      <dt>末端 · m</dt><dd>{{list(state.ee)}}</dd>
      <dt>RPY · °</dt><dd>{{list(rpy(state.quat),1)}}</dd>
      <dt>vx / vy / ω</dt><dd>{{list(state.command)}}</dd>
      <dt>末端速度贡献 · m/s</dt><dd>底盘 {{fmt(state.base_speed)}}　臂 {{fmt(state.arm_speed)}}</dd>
      <dt>实测开口</dt><dd>{{fmt(state.gripper*1000,1)}} mm</dd>
      <dt>可操作性</dt><dd>{{fmt(state.manipulability,5)}}</dd>
      <dt>最小间距</dt><dd>{{fmt(state.clearance==null?null:state.clearance*1000,1)}} mm</dd>
      <template v-if="state.overruns"><dt>超时丢弃</dt><dd class="warn">{{state.overruns}} 次</dd></template>
      <dt>QP 耗时</dt><dd>{{fmt(state.qp_ms,2)}} ms</dd>
    </dl>
    <b>关节角度 · °</b>
    <div class="fields"><span v-for="(q,i) in state.joints" :key="i" :class="{warn:margin(i)!=null&&margin(i)<.1}"
      :title="margin(i)==null?'':'限位裕量 '+fmt(MathUtils.radToDeg(margin(i)),1)+'°'">J{{i+1}}　{{fmt(MathUtils.radToDeg(q),1)}}</span></div>
  </div>
</template>

<style scoped>
.piper{font-size:13px;display:grid;gap:10px;padding-block:14px;border-block:1px solid var(--edge);font-variant-numeric:tabular-nums}
.row,.piper label{display:flex;align-items:center;gap:5px}
.row{justify-content:space-between}
.piper .ws-switch button,.row button{font-size:13px;flex:1;justify-content:center}
.row b+button{flex:none;padding:3px 9px;min-height:26px}
.fields button{min-width:0;padding:0 4px}
.fields{display:grid;gap:6px;grid-template-columns:repeat(3,minmax(0,1fr))}
.fields input{min-width:0;width:100%;padding:6px 3px;border:1px solid var(--edge);border-radius:6px;font:inherit;color:inherit}
input[type=range]{flex:1}
small,dt{font-size:12px;color:var(--muted)}
dl{display:grid;grid-template-columns:auto 1fr;gap:8px;margin:0;border-block:1px solid var(--edge);padding-block:12px}
dd{margin:0;text-align:right;white-space:pre}
.warn,[role=alert]{color:var(--danger)}
</style>
