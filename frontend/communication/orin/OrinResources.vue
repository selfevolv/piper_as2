<script setup>
import {computed} from 'vue'
import {SvgIcon} from '../../app/workspace'

const props=defineProps({metrics:Object,resources:Object})
const gib=bytes=>Number((bytes/2**30).toFixed(1))
function capacity(icon,name,used,total,fallback,remaining) {
  if(Number.isFinite(used)&&total>0&&used>=0&&used<=total)
    return {icon,name,value:gib(used),unit:'/ '+gib(total)+' GiB',percent:used/total*100,hint:remaining+' '+fallback}
  return {icon,name: fallback?remaining:name,value:fallback||'—'}
}
const readings=computed(()=>{
  const {cpu_percent:cpu,cpu_celsius:temp,cpu_critical_celsius:limit,memory_total:memory,memory_available:available,disk_total:disk,disk_used:used}=props.metrics||{}
  const r=props.resources||{}
  return [
    Number.isFinite(cpu)?{icon:'chip',name:'CPU 使用率',value:cpu,unit:'%',percent:cpu,hint:'本次查询期间的平均值'}:
      {icon:'chip',name:r.load?'1 分钟负载':'CPU 使用率',value:r.load||'—'},
    capacity('grid','内存占用',memory-available,memory,r.memory,'可用内存'),
    capacity('data','存储空间',used,disk,r.disk,'磁盘剩余'),
    {icon:'pulse',name:'CPU 温度',value:temp??'—',unit:temp!=null?'°C':'',
      percent:temp!=null&&limit>0?temp/limit*100:null,hint:limit>0?'临界温度 '+limit+' °C':''}
  ]
})
</script>

<template>
  <div class="readings" aria-label="机载资源">
    <div v-for="r in readings" :key="r.name" :title="r.hint">
      <div class="metric"><SvgIcon :name="r.icon" :size="17"/>{{r.name}}</div>
      <div class="value">{{r.value}} <small>{{r.unit}}</small></div>
      <div v-if="r.percent!=null" class="track"><i :style="{width:r.percent+'%'}"/></div>
    </div>
  </div>
  <details v-if="resources">
    <summary>资源详情</summary>
    1 分钟负载 {{resources.load||'未知'}} · 可用内存 {{resources.memory||'未知'}} · 磁盘剩余 {{resources.disk||'未知'}}
  </details>
</template>

<style scoped>
.readings{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:16px 4%;margin:18px 0 10px;padding:18px 20px;border:1px solid var(--edge);background:var(--panel);border-radius:12px}
.readings>div{min-width:0}
.metric{display:flex;align-items:center;gap:8px;color:var(--muted)}
.value{margin:7px 0 10px;font-size:clamp(20px,2.5cqi,27px);font-weight:600;line-height:1.3}
small{font-size:14px;font-weight:400;color:var(--muted)}
.track{height:4px;border-radius:5px;background:var(--edge);overflow:hidden}
.track i{display:block;height:100%;border-radius:inherit;background:var(--link)}
details{color:var(--muted);font-size:12px;padding:0}
summary{width:max-content;cursor:pointer}
@container (max-width:630px){.readings{grid-template-columns:repeat(2,minmax(0,1fr))}}
</style>
