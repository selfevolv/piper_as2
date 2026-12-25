<script setup>
import Button from '../../shared/ui/Button.vue'
import Switch from '../../shared/ui/Switch.vue'
import Input from '../../shared/ui/Input.vue'
import SceneMaps from './SceneMaps.vue'
import {gridResolution} from './scenes.js'
const section=defineModel('section',{default:'实时建图'})
async function extend(mapId){
  if(await props.send('extend',{mapId}))section.value='实时建图'
}
import {computed, ref, watch} from 'vue'
import MapSave from '../../mapping/workspace/MapSave.vue'
import {settled} from '../../control/input/motion.js'
import {manualSurvey} from '../session/useSimulationControl.js'

const props=defineProps({
  visible:Boolean, presetSurvey:Boolean, frame:Object, sceneName:String, blocked:Boolean, review:Boolean,
  recorder:Object, recordable:Boolean, access:Object, send:Function, archive:Object, records:String,
})
const full=defineModel('full',{type:Boolean,default:false})
const emit=defineEmits(['leave'])
const hold=ref(2),routeName=ref(''),teaching=ref(false)
const slam=ref(true), raw=ref(false), method=ref('survey')
const starting=ref(''), saving=ref(false), name=ref(''), completed=ref(''), stored=ref('')
const dismissed=ref('')
const recording=computed(()=>props.recorder?.active)
const mapping=computed(()=>props.frame.phase==='mapping')
const manual=computed(()=>manualSurvey(props.frame))
const finishing=computed(()=>props.frame.saving||!!props.access.state.saving||props.access.state.waiting?.intent==='save')
const result=computed(()=>!!completed.value&&completed.value===props.frame.mapId&&!!props.frame.map&&!mapping.value)
const saved=computed(()=>result.value&&(props.frame.mapSaved||stored.value===completed.value))
const allowed=computed(()=>{
  const s=props.frame
  if(props.blocked||starting.value||recording.value||mapping.value||!raw.value&&!slam.value)return false
  if(!s.active)return true
  if(!slam.value)return props.recordable
  return ['unmapped','ready','arrived'].includes(s.phase)&&settled(s)&&!props.access.state.granted&&!props.access.state.waiting
})
const description=computed(()=>manual.value?'手动遥控':mapping.value?(props.frame.exploring?'自动探索':'预设路线扫描'):'仅录制')

// Wait for the requested session to produce its own first frame. Never
// append the previous map to a new survey or arm recording on a page return.
watch(()=>props.presetSurvey,available=>{
  if(!available&&method.value==='rebuild')method.value='survey'
})
watch(()=>props.visible,show=>{if(!show)starting.value=''})
watch(()=>props.frame,(s,prev)=>{
  if(s.scene!==prev?.scene||s.sceneVersion!==prev?.sceneVersion){
    dismissed.value=completed.value=stored.value=starting.value=''
  }
  if(s.phase==='error'||s.phase==='stopping'||s.phase==='offline'&&prev?.active)starting.value=''
  if(mapping.value){
    dismissed.value=completed.value=stored.value=''
    if(prev?.phase!=='mapping'){
      teaching.value=!!s.teaching
      method.value=s.teaching?'teach':manual.value?'survey':s.exploring?'explore':'rebuild'
      slam.value=true
    }
  }
  if(starting.value&&props.recordable&&(starting.value==='launch'||mapping.value)){
    if(raw.value)props.recorder?.start()
    starting.value=''
  }
  if(prev?.phase==='mapping'&&s.phase!=='mapping'&&s.phase!=='boot')props.recorder?.stop()
  if(s.mapId&&s.map&&s.mapFrame==='map'&&s.phase!=='mapping'&&s.mapId!==completed.value&&s.mapId!==dismissed.value&&
     (prev?.phase==='mapping'||s.mapSaved===false)){
    completed.value=s.mapId
    name.value=teaching.value&&routeName.value.trim()||s.mapName||props.sceneName+' · '+new Date().toLocaleString('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'})
  }
  if(teaching.value&&result.value&&!saved.value&&!saving.value&&s.localized&&!props.blocked){
    teaching.value=false
    save(name.value)
  }
},{flush:'post',immediate:true})
async function start(){
  if(!allowed.value)return
  if(!slam.value&&props.frame.active)return props.recorder.start()
  props.access.release()
  const op=slam.value?method.value:'launch'
  teaching.value=op==='teach'
  starting.value=op
  if(!await props.send(op))starting.value=''
}
function end(){
  if(finishing.value)return
  if(!mapping.value)return props.recorder.stop()
  if(manual.value)props.access.save()
  else props.send('save_map')
}
async function save(value){
  if(saving.value||saved.value||!result.value)return
  saving.value=true
  const mapId=completed.value
  try{
    if(await props.send('store_map',{name:value,mapId,mapFrame:'map'})){
      stored.value=mapId
      name.value=value
    }
  }finally{saving.value=false}
}
</script>

<template>
  <article class="surveySettings" v-show="visible">
    <span id="surveyRecent"></span>
    <div class="bar" v-if="!mapping&&!recording&&!review">
      <Button size="sm" variant="outline" v-for="tab in ['实时建图','地图管理']" :key="tab" :aria-pressed="section===tab" :class="{primary:section===tab}" @click="section=tab">{{tab}}</Button>
    </div>
    <div v-else class="bar">
      <b>{{ review?'采集回放':result&&!recording?'建图完成':mapping||recording?'正在采集':'采集设置' }}</b>
      <div class="captureLinks">
        <a :href="records+(archive?.saved?'view/'+archive.id:'library')" @click="emit('leave')">{{archive?.saved?'查看记录':'数据'}}</a>
      </div>
    </div>
    <div class="form">
      <template v-if="visible&&!review">
        <SceneMaps v-if="!mapping&&!recording&&section==='地图管理'" :frame="frame" :send="send" @extend="extend"/>
        <template v-else-if="mapping||recording">
          <div class="surveyLine">
            <span>{{finishing?(frame.saving&&frame.note||'正在生成地图'):description}}</span>
            <small v-if="recording">原始数据 · {{archive?.frames||0}} 帧</small>
            <small v-else>{{frame.surveyPaused?'已暂停':frame.localization||'建图中'}}</small>
          </div>
          <div v-if="frame.teaching" class="surveyLine">
            <Button size="sm" variant="outline" @click="send('mark',{seconds:hold})">添加巡检点 · {{frame.marks}}</Button>
            <label>停留 <input v-model.number="hold" type="number" min="0" style="width:55px"> 秒</label>
          </div>
          <div class="surveyLine">
            <Button size="sm" variant="outline" v-if="mapping&&!manual&&!finishing" :disabled="blocked||finishing" @click="send('takeover')">手动接管</Button>
            <Button size="sm" variant="outline" v-if="mapping&&!manual&&frame.surveyPaused" id="resumeSurvey" :disabled="blocked||finishing" @click="send('resume')">继续扫描</Button>
            <Teleport defer to="#surveyFooter"><Button size="sm" variant="outline" id="capture" class="on" :disabled="mapping&&(finishing||!frame.map||manual&&!access.canSave.value||!manual&&blocked)" @click="end">
              {{finishing?'正在生成地图…':frame.teaching?'结束并保存':'结束采集'}}
            </Button></Teleport>
          </div>
        </template>
        <template v-else-if="result">
          <small v-if="frame.mapAlgorithm">{{frame.mapAlgorithm}}</small>
          <MapSave v-model="name" :saved="saved" :busy="saving" @save="save"/>
          <a v-if="saved" href="/simulation#nav" class="primary">前往自主导航</a>
          <div class="surveyLine">
            <small>{{frame.map.w}} × {{frame.map.h}} · {{gridResolution(frame.map.res)}}</small>
            <Button size="sm" variant="outline" class="again" :disabled="saving" @click="dismissed=completed;completed=''">再次采集</Button>
          </div>
        </template>
        <template v-else>
          <fieldset :disabled="!!starting">
            <div class="surveyLine options">
              <label><Switch id="surveySlam" v-model="slam"/>SLAM 建图</label>
              <label><Switch id="surveyRaw" v-model="raw"/>保存原始数据</label>
            </div>
            <div class="surveyLine" v-if="slam">
              <label for="surveyMethod">采集方式</label>
              <select id="surveyMethod" v-model="method">
                <option value="teach">示教巡检路线</option>
                <option value="survey">手动遥控</option>
                <option value="explore">自动探索</option>
                <option v-if="presetSurvey" value="rebuild">预设路线扫描</option>
              </select>
              <small title="导航栅格分辨率">5 cm / 格</small>
            </div>
            <Input v-if="slam&&method==='teach'" v-model="routeName" maxlength="50" placeholder="路线名称（可选）"/>
            <div class="surveyLine" v-if="raw">
              <label for="surveyContents">录制内容</label>
              <select id="surveyContents" v-model="full">
                <option :value="false">激光、位姿和地图</option>
                <option :value="true">加录代价图</option>
              </select>
            </div>
          </fieldset>
          <small v-if="!slam&&!raw">请选择建图或保存原始数据</small>
          <small v-else-if="slam&&access.state.granted">请先停止并锁定控制</small>
          <small v-else-if="slam&&method==='explore'">Explore Lite</small>
          <small v-else-if="slam&&method==='rebuild'">将沿预设路线自动行走</small>
          <Teleport defer to="#surveyFooter"><Button size="sm" id="capture" class="primary" :disabled="!allowed" @click="start">{{starting?'正在启动…':slam&&method==='teach'?'开始示教':'开始采集'}}</Button></Teleport>
        </template>
      </template>
      <div id="surveyNotice"></div>
    </div>
  </article>
</template>

<style scoped>
.surveySettings .surveyLine.options label{cursor:pointer;min-width:0}
.surveySettings .surveyLine.options label:has([aria-checked=true]){background:var(--tint);color:var(--accent);border-color:transparent}
.surveySettings .bar:has([aria-pressed]){display:grid;grid-template-columns:1fr 1fr;gap:4px}
.surveySettings .surveyLine.options :deep(button[role=switch]:is(#surveySlam,#surveyRaw)){
  background:var(--edge);justify-content:flex-start;border-color:transparent;padding:0
}
.surveySettings .surveyLine.options :deep(button[aria-checked=true]:is(#surveySlam,#surveyRaw)){background:#2563da}
</style>
