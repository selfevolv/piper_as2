<script setup>
import Button from '../../shared/ui/Button.vue'
import {computed,onMounted,ref,shallowReactive,watch} from 'vue'
import {SvgIcon} from '../../app/workspace.js'
import {alignmentIssue,sampleAt,sourceLabel,stepTime,readTrace,channel,metrics} from '../library/archive.js'
import {fmt,num} from '../../app/format.js'
import {kind} from '../library/library.js'
import Timeline from './Timeline.vue'
import RunChart from './RunChart.vue'

const {runs,initial}=defineProps({runs:Array,initial:Array})
defineEmits(['close'])
const dialog=ref(),player=ref(),ms=ref(0),ids=ref([...initial])
const records=shallowReactive([null,null]),error=ref(['',''])
const colors=['#2260ce','#078372'],letters=['A','B']
const items=computed(()=>ids.value.map(id=>runs.find(r=>r.id===id)))
const chosen=ref(['',''])
const channels=computed(()=>records.map((run,i)=>channel(run,chosen.value[i],colors[i])))
const ready=computed(()=>records.every(Boolean))
const problem=computed(()=>alignmentIssue(...records))
const overlay=computed(()=>ready.value&&!problem.value&&channels.value.every(c=>c.metric==='pose'))
const graphs=computed(()=>overlay.value?[channels.value]:channels.value.map(c=>[c]))
const duration=computed(()=>Math.max(...records.map(run=>run?.duration||0)))
const tracks=computed(()=>records.map((run,i)=>[letters[i],run?.samples.map(s=>s.ms)||[],colors[i]]))
const times=computed(()=>Array.from(new Set([0,...tracks.value.flatMap(t=>t[1]),duration.value])).sort((a,b)=>a-b))
const current=computed(()=>records.map(run=>sampleAt(run,ms.value)))
const fields=computed(()=>Object.keys(metrics).filter(k=>k!=='pose'&&channels.value.some(c=>c?.options.includes(k))))
const seconds=t=>fmt(t/1000,3)+' s'

function step(direction){
  const t=stepTime(times.value,ms.value,direction)
  if(t!=null)player.value.seek(t)
}

for(const i of [0,1])watch(()=>items.value[i]?.id,async(id,_,cleanup)=>{
  ms.value=0
  records[i]=null
  chosen.value[i]=''
  error.value[i]=''
  if(!id)return
  const controller=new AbortController()
  cleanup(()=>controller.abort())
  try{
    const data=await readTrace(id,controller.signal,items.value[i]?.type==='result')
    if(!controller.signal.aborted)records[i]=data
  }catch(e){
    if(!controller.signal.aborted)error.value[i]=e.message
  }
},{immediate:true})
onMounted(()=>dialog.value.showModal())
</script>

<template>
  <dialog ref="dialog" id="runCompare" class="ws-modal" aria-label="运行对比" @close="$emit('close')">
    <div class="ws-heading">
      <h2>运行对比</h2><span>只读 · 各自从录制起点计时</span>
      <Button variant="ghost" size="icon-sm" class="ws-tool" aria-label="关闭运行对比" @click="dialog.close()"><SvgIcon name="close"/></Button>
    </div>
    <p v-if="runs.length<2" role="status">需要两份含采样数据的录包、仿真记录或任务结果。</p>
    <template v-else>
      <div class="runPair">
        <div v-for="(item,i) in items" :key="i">
          <label>
            <b :style="{color:colors[i]}">{{ letters[i] }}</b>
            <select v-model="ids[i]" :aria-label="'对比记录 '+letters[i]">
              <option v-for="r in runs" :key="r.id" :value="r.id" :disabled="r.id===ids[1-i]">
                {{ sourceLabel(r) }} · {{ r.name }}{{ r.scene?' · '+r.scene:'' }}
              </option>
            </select>
          </label>
          <span v-if="!item">此记录已不可用，请重新选择</span>
          <template v-else>
            <div class="runInfo" :title="[item.originNote,item.id].filter(Boolean).join(' · ')">
              {{ kind(item) }} · {{ item.scene||'未归属' }}
              <span v-if="records[i]?.mapId" :title="records[i].mapId"> · 地图 {{ records[i].mapId.slice(0,10) }}</span>
            </div>
            <span v-if="error[i]" role="alert">{{ error[i] }}</span>
            <span v-else-if="!records[i]" role="status">读取记录…</span>
            <div v-else class="runInfo" :title="records[i].mapId">
              {{ records[i].topic }} · {{ records[i].frameId||'坐标系未标明' }}
              · {{ seconds(records[i].duration) }} · {{ num(records[i].total) }} 帧
              {{ records[i].total>records[i].samples.length?'（抽取 '+records[i].samples.length+' 帧）':'' }}
            </div>
          </template>
        </div>
      </div>
      <template v-if="ready">
        <div class="runAlignment" :data-mode="overlay?'overlay':'parallel'" role="status">
          {{ overlay?'轨迹叠加 · 地图指纹与坐标系一致':problem?'并排显示 · '+problem:'并排显示' }}
        </div>
        <div class="runPair">
          <div v-for="(c,i) in channels" :key="i">
            <select class="runMetric" :value="c.metric" @change="chosen[i]=$event.target.value" :aria-label="'图表指标 '+letters[i]">
              <option v-for="k in c.options" :key="k" :value="k">
                {{ metrics[k] }}{{ k==='pose'?'':' · 时间（s）' }}
              </option>
            </select>
          </div>
        </div>
        <div :class="{runPair:!overlay}">
          <RunChart v-for="(graph,i) in graphs" :key="i" :channels="graph" :ms="ms" :duration="duration"/>
        </div>
        <div class="runPair">
          <dl v-for="(s,i) in current" :key="i">
            <dt>{{ letters[i] }} · 样本时间</dt>
            <dd>{{ s?seconds(s.ms):ms>records[i].duration?'记录已结束':'等待首帧' }}</dd>
            <template v-if="channels.some(c=>c.options.includes('pose'))">
              <dt>位置 X / Y · m</dt><dd>{{ s?.pose?s.pose.slice(0,2).map(v=>fmt(v,3)).join(' / '):'—' }}</dd>
              <dt>航向 · rad</dt><dd>{{ fmt(s?.pose?.[2],3) }}</dd>
            </template>
            <template v-for="key in fields" :key="key">
              <dt>{{ metrics[key] }}</dt><dd>{{ key==='size'||key==='contacts'?num(s?.[key]):fmt(s?.[key],4) }}</dd>
            </template>
          </dl>
        </div>
        <Timeline ref="player" v-model="ms" :tracks="tracks" :duration="duration" @step="step"
          :previous-disabled="ms<=0" :next-disabled="ms>=duration"/>
      </template>
    </template>
  </dialog>
</template>
