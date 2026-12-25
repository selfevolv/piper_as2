<script setup>
import Button from '../../shared/ui/Button.vue'
import {computed, inject, ref, watch} from 'vue'

const props=defineProps({panel:{type:Boolean,default:null}})
const emit=defineEmits(['edit'])
const {speeds, defaults, limits, setSpeeds, speedLocked} = inject('controls')
const axes = [
  {id:'vx', label:'前后', unit:'m/s', digits:2},
  {id:'vy', label:'横移', unit:'m/s', digits:2},
  {id:'yaw', label:'转向', unit:'°/s', digits:1},
]
const display = values => values.map((v,i)=>(i===2?v*180/Math.PI:v).toFixed(axes[i].digits))
const shown = computed(()=>display(speeds.value))
const custom = computed(()=>speeds.value.some((v,i)=>v!==defaults[i]))
const maximum = display(limits).map(Number)
const draft = ref(null)
const invalid = computed(()=>draft.value?.findIndex((v,i)=>
  !Number.isFinite(v) || v<=0 || v>maximum[i] || Number(v.toFixed(axes[i].digits))!==v) ?? -1)

function edit(values) {
  draft.value = values && display(values).map(Number)
}
function apply() {
  if (!draft.value || invalid.value>=0 || speedLocked.value) return
  const [x,y,degrees] = draft.value
  // Editing a different axis must not round-trip 0.25 rad/s through 14.3°/s.
  const original = [defaults,speeds.value,limits].find(v=>Number(display(v)[2])===degrees)
  if (setSpeeds([x,y,original ? original[2] : degrees*Math.PI/180])) edit(null)
}
watch(()=>props.panel,on=>{if(on===false)edit(null)})
watch(draft,(value,previous)=>{
  const expanded=Boolean(value)
  if(props.panel!==null&&expanded!==Boolean(previous)&&expanded!==props.panel)emit('edit',expanded)
})
watch([speeds,speedLocked],()=>edit(null))
</script>

<template>
  <div class="motionRates" role="group" aria-label="高级速度设置" @keydown.esc="edit(null)">
    <Button size="sm" variant="ghost" v-show="!panel" type="button" id="edit-speeds" :aria-expanded="!!draft" :disabled="speedLocked"
      title="设置下一次手动移动的指令速度" @click="edit(draft ? null : speeds)">
      <svg v-if="panel!==null" viewBox="0 0 24 24" aria-hidden="true" stroke-linecap="round"><path d="M3 6h3m6 0h9M3 12h9m6 0h3M3 18h4m6 0h8"/><circle cx="9" cy="6" r="2.5"/><circle cx="15" cy="12" r="2.5"/><circle cx="10" cy="18" r="2.5"/></svg>
      <svg v-else viewBox="0 0 16 16" aria-hidden="true"><path d="m6 3 5 5-5 5"/></svg>
      高级设置<span v-if="custom && !draft">已自定义</span>
    </Button>
    <template v-if="draft">
      <div v-if="panel" class="speed-caption">当前指令速度</div>
      <div class="speed-values">
        <div v-for="(axis,i) in axes" :key="axis.id">
          <span>{{ axis.label }}</span>
          <b :id="'drive-'+axis.id">{{ shown[i] }}</b> {{ axis.unit }}
        </div>
      </div>
      <div v-if="panel" class="speed-caption">调整速度</div>
      <div class="speedInputs" @keydown.enter.prevent="apply">
        <label v-for="(axis,i) in axes" :key="axis.id">
          <template v-if="panel">
            <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="axis.id==='vx'?'M12 3v18M7 8l5-5 5 5M7 16l5 5 5-5':axis.id==='vy'?'M3 12h18M8 7l-5 5 5 5m8-10 5 5-5 5':'M4 5v6h6M4 11a8 8 0 1 1 2 7'"/></svg>
            {{axis.label}}
          </template>
          <input type="number" v-model.number="draft[i]"
            :aria-label="axis.label+'指令速度 '+axis.unit" :id="'set-'+axis.id" :aria-invalid="invalid===i"
            :min="10**-axis.digits" :step="10**-axis.digits" :max="maximum[i]" required>
          <span v-if="panel">{{axis.unit}}</span>
        </label>
      </div>
      <span v-if="invalid>=0" role="alert">{{ axes[invalid].label }}范围 {{ 10**-axes[invalid].digits }}–{{maximum[invalid]}} {{ axes[invalid].unit }}，最多 {{axes[invalid].digits}} 位小数</span>
      <div class="speedActions">
        <Button size="sm" variant="outline" type="button" @click="edit(defaults)">恢复默认</Button>
        <Button size="sm" variant="ghost" type="button" @click="edit(null)">取消</Button>
        <Button size="sm" type="button" id="apply-speeds" :disabled="invalid>=0 || speedLocked" @click="apply">应用</Button>
      </div>
    </template>
  </div>
</template>

<style scoped>
.speedInputs label{display:contents}
</style>
