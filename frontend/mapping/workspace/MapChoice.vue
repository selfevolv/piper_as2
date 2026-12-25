<script setup>
import Button from '../../shared/ui/Button.vue'
import {SvgIcon} from '../../app/workspace.js'

const props=defineProps({inline:Boolean,options:Array,value:String,title:String,summary:String,state:String,back:Boolean,error:String})
const emit=defineEmits(['choose','focus','back'])
function choose(event){
  const select=event.target,id=select.value,name=select.selectedOptions[0]?.textContent
  // Keep the current map selected until the caller accepts the switch.
  select.value=props.value
  if(id&&id!==props.value)emit('choose',id,name)
}
</script>

<template>
  <Teleport defer to="#navigationSource" :disabled="inline">
    <div class="navMapSelect">
      <label for="planMapChoice">地图</label>
      <select id="planMapChoice" :value="value" :class="{sceneMaps:summary}" :title="title"
              @change="choose" @focus="emit('focus')">
        <button v-if="summary" type="button" class="mapSummary">{{summary}}</button>
        <option v-for="option in options" :key="option.id" :value="option.id" :disabled="option.disabled"
                :data-detail="option.detail" :title="option.detail">{{option.label}}</option>
      </select>
      <Button variant="outline" size="sm" v-if="back" id="backMap" title="在数据中查看当前地图" aria-label="返回地图" @click="emit('back')"><SvgIcon name="expand" :size="15"/></Button>
    </div>
    <span v-if="error" role="alert">{{error}}</span>
    <span v-if="state" class="navLocator" :class="{located:state==='已定位'}" role="status">{{state}}<slot/></span>
  </Teleport>
</template>

<style scoped>
.navMapSelect,.navLocator{display:flex;align-items:center;gap:6px;font-size:13px;color:var(--muted);white-space:nowrap}
.navMapSelect{padding-left:12px;border-left:1px solid var(--edge)}
.navMapSelect select{width:clamp(150px,12vw,218px);height:32px;min-width:0;border:1px solid var(--edge);background:var(--panel);color:var(--ink);font:inherit;border-radius:7px;text-overflow:ellipsis;padding:0 8px;cursor:pointer}
.navMapSelect select:hover{background:var(--control-hover);border-color:var(--control-edge)}
.navMapSelect #backMap{background:none;border:0;padding:2px;color:var(--muted);display:flex;height:auto}
.navLocator:before{content:'';width:6px;height:6px;border-radius:50%;background:#ce8e30}
.navLocator.located:before{background:#16a576}
@supports (appearance:base-select){
  .sceneMaps{--picker-min:300px}
  .sceneMaps .mapSummary{display:block;min-width:0;padding:0;border:none;background:none;font:inherit;text-align:left;overflow:hidden;white-space:nowrap;text-overflow:ellipsis}
  .sceneMaps option[data-detail]{display:grid;grid-template-columns:1fr auto;row-gap:2px}
  .sceneMaps option[data-detail]::after{content:attr(data-detail);grid-column:1;color:var(--muted);font-size:12px;font-weight:400}
  .sceneMaps option:disabled:checked{display:none}
}
@media(max-width:1450px){.navMapSelect{padding-left:8px}.navMapSelect select.sceneMaps{width:142px}}
</style>
