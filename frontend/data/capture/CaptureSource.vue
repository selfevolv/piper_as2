<script setup>
import Switch from '../../shared/ui/Switch.vue'
defineProps({locked:Boolean,limit:Number,manualStop:Boolean,liveMapping:Boolean,cleanupOptions:Boolean})
const cleanPreview=defineModel('cleanPreview',{type:Boolean,default:true})
const build=defineModel('build',{type:Boolean,default:true})
const duration=defineModel('duration',{type:Number,default:0})
</script>

<template>
  <div class="captureOptions">
    <label for="captureDuration">采集时长</label>
    <select id="captureDuration" v-model.number="duration" :disabled="locked">
      <option :value="0">手动结束{{ !manualStop&&limit?'（最长 '+limit+' 秒）':'' }}</option>
      <option v-for="n in [15,30,60,120].filter(n=>!limit||n<=limit)" :key="n" :value="n">
        {{ n<60?n+' 秒':n/60+' 分钟' }}
      </option>
    </select>
    <template v-if="liveMapping">
      <label for="buildMap">实时建图</label>
      <Switch id="buildMap" v-model="build" :disabled="locked"/>
      <template v-if="build&&cleanupOptions">
        <label for="cleanPreview" title="仅影响扫描中的预览，最终地图始终执行清理">实时清理动态点</label>
        <Switch id="cleanPreview" v-model="cleanPreview" :disabled="locked"/>
      </template>
    </template>
  </div>
</template>

<style scoped>
.captureOptions{display:grid;grid-template-columns:auto minmax(0,1fr);align-items:center;gap:16px 12px;padding-block:4px;
  margin:12px 0;font-size:13px;color:var(--muted)}
.captureOptions label{margin:0;white-space:nowrap;color:var(--ink)}
.captureOptions select{min-width:0;width:100%;height:32px;font-size:13px}
.captureOptions :deep([data-slot=switch]){justify-self:end}
</style>
