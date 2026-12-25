<script setup>
import Button from '../../shared/ui/Button.vue'
import {computed,ref,nextTick,watch,watchEffect} from 'vue'
import {useResizeObserver} from '@vueuse/core'
import {SvgIcon} from '../../app/workspace.js'

const position=defineModel({type:Number,required:true})
const props=defineProps({duration:Number,tracks:Array,previousDisabled:Boolean,nextDisabled:Boolean})
const emit=defineEmits(['step'])
const playing=ref(false),rate=ref(1),loop=ref(false),zoom=ref(1),expanded=ref(false)
const from=ref(0),to=ref(props.duration),canvas=ref(),picker=ref(),menu=ref(false)
const state=computed(()=>playing.value?'pause':position.value>=to.value?'replay':'play')
const title=computed(()=>({pause:'暂停',replay:'重播',play:'播放'})[state.value])
const clockWidth=computed(()=>((props.duration/1000).toFixed(2).length*2+5)+'ch')
const span=computed(()=>props.duration/zoom.value)
const offset=computed(()=>Math.min(props.duration-span.value,Math.max(0,position.value-span.value/2)))
function seek(ms){
  playing.value=false
  position.value=Math.min(props.duration,Math.max(0,ms))
}
function step(direction){
  playing.value=false
  emit('step',direction)
}
function reset(){
  from.value=0
  to.value=props.duration
  zoom.value=1
}
watch(()=>props.duration,reset)
watch(playing,(on,_,cleanup)=>{
  if(!on)return
  if(position.value>=to.value||position.value<from.value)position.value=from.value
  let last=performance.now()
  const timer=setInterval(()=>{
    const now=performance.now(),next=position.value+(now-last)*rate.value
    last=now
    if(next>=to.value&&!loop.value)playing.value=false
    position.value=next>=to.value?(loop.value?from.value:to.value):next
  },50)
  cleanup(()=>clearInterval(timer))
})
function paint(){
  const el=canvas.value
  if(!expanded.value||!el?.clientWidth||!props.duration)return
  const w=el.width=el.clientWidth*2,h=el.height=Math.max(46,props.tracks.length*38)
  const ctx=el.getContext('2d')
  const x=t=>100+(t-offset.value)/span.value*(w-110)
  ctx.fillStyle='#eef4ff'
  ctx.fillRect(Math.max(100,x(from.value)),0,Math.max(0,x(to.value)-Math.max(100,x(from.value))),h)
  ctx.font='22px sans-serif'
  props.tracks.forEach(([label,points,color],i)=>{
    ctx.fillStyle='#506482'
    ctx.fillText(label,2,38*i+27)
    ctx.fillStyle=color
    for(const t of points)if(t>=offset.value&&t<=offset.value+span.value)ctx.fillRect(x(t),38*i+6,4,26)
  })
  ctx.fillStyle='#142d4e'
  ctx.fillRect(x(position.value),0,3,h)
}
watchEffect(paint,{flush:'post'})
useResizeObserver(canvas,paint)
async function rates(open){
  menu.value=open
  await nextTick()
  picker.value.querySelector(open?'[aria-pressed=true]':'#playbackRate').focus({preventScroll:true})
}
function navigate(e){
  if(!menu.value)return
  if(e.key==='Escape'){
    e.preventDefault()
    e.stopPropagation()
    rates(false)
  }else if(e.key==='ArrowUp'||e.key==='ArrowDown'){
    e.preventDefault()
    const items=[...picker.value.querySelectorAll('.rateMenu button')]
    items[(items.indexOf(e.target)+(e.key==='ArrowUp'?-1:1)+items.length)%items.length].focus()
  }
}
defineExpose({seek})
</script>

<template>
<div id="transportBar">
  <div class="trackPane" :hidden="!expanded">
    <canvas ref="canvas" @click="seek(offset+Math.max(0,(2*$event.offsetX-100)/(canvas.width-110))*span)"></canvas>
    <Button variant="ghost" size="icon-sm" class="ws-tool" aria-label="缩小时间轴" :disabled="zoom===1" @click="zoom=Math.max(1,zoom/2)"><SvgIcon name="minus"/></Button>
    <Button variant="ghost" size="icon-sm" class="ws-tool" aria-label="放大时间轴" :disabled="zoom===128" @click="zoom=Math.min(128,zoom*2)"><SvgIcon name="plus"/></Button>
    <Button variant="outline" size="sm" :disabled="position>=to" @click="from=position">设为起点</Button>
    <Button variant="outline" size="sm" :disabled="position<=from" @click="to=position">设为终点</Button>
    <Button variant="ghost" size="sm" @click="reset">全部区间</Button>
    <span v-if="from||to!==duration">{{ (from/1000).toFixed(2) }} – {{ (to/1000).toFixed(2) }} s</span>
  </div>
  <div class="transportSteps" role="group" aria-label="回放控制">
    <Button variant="ghost" size="icon-sm" id="previousScan" class="ws-tool" aria-label="上一帧" title="上一帧" :disabled="previousDisabled" @click="step(-1)"><SvgIcon name="prevFrame"/></Button>
    <Button size="icon-sm" id="play" class="ws-tool" :aria-label="title" :title="title" :data-state="state" :disabled="!duration" @click="playing=!playing"><SvgIcon :name="state" :size="20"/></Button>
    <Button variant="ghost" size="icon-sm" id="nextScan" class="ws-tool" aria-label="下一帧" title="下一帧" :disabled="nextDisabled" @click="step(1)"><SvgIcon name="nextFrame"/></Button>
  </div>
  <output id="elapsed" :style="{width:clockWidth}">{{ (position/1000).toFixed(2) }} / {{ (duration/1000).toFixed(2) }} s</output>
  <input id="seek" type="range" min="0" :max="duration" step="any" :value="position" aria-label="回放进度"
    :style="{'--progress':(duration?100*position/duration:0)+'%'}" @input="seek(+$event.target.value)">
  <div class="transportOptions">
    <Button variant="ghost" size="icon-sm" class="ws-tool" aria-label="循环播放" title="循环播放" :aria-pressed="loop" @click="loop=!loop"><SvgIcon name="loop"/></Button>
    <div class="ratePicker" ref="picker" @keydown="navigate" @focusout="!picker.contains($event.relatedTarget)&&(menu=false)">
      <Button variant="outline" size="sm" id="playbackRate" :aria-label="'播放速度 '+rate+'×'" :aria-expanded="menu" @click="rates(!menu)">{{ rate }}×<SvgIcon name="up" :size="14"/></Button>
      <div class="rateMenu" :hidden="!menu" role="group" aria-label="播放速度">
        <Button variant="ghost" size="sm" v-for="value in [.25,.5,1,2,4]" :key="value" :aria-pressed="value===rate" @click="rate=value;rates(false)">{{ value }}×</Button>
      </div>
    </div>
    <Button variant="ghost" size="icon-sm" class="ws-tool" aria-label="多轨时间轴" title="多轨时间轴" :aria-pressed="expanded" @click="expanded=!expanded"><SvgIcon name="layers"/></Button>
  </div>
</div>
</template>

<style scoped>
#transportBar .transportSteps,#transportBar .transportOptions{gap:3px}
#transportBar .transportSteps #play{border-radius:50%}
#transportBar .transportOptions{background:var(--field);padding:3px;border-radius:10px}
#transportBar .transportOptions button{border-color:transparent;background:transparent}
#transportBar .trackPane{border-bottom:1px solid var(--edge);padding-bottom:8px}
#transportBar #elapsed{font-family:var(--ui-font);font-variant-numeric:tabular-nums;color:var(--ink)}
</style>
