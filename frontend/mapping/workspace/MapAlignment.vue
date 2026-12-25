<script setup>
import Button from '../../shared/ui/Button.vue'
import {computed,onMounted,ref,shallowRef} from 'vue'
import {sensorRequest} from '../../app/workspace.js'
import {darkView} from '../../shared/renderers/viewTheme.js'
import {mapTile} from '../viewer/surface.js'

const props=defineProps({id:String,copyName:String,initial:[String,Number]})
const emit=defineEmits(['close','apply','saved'])
const dialog=ref(),preview=ref(),suggestion=ref(null),degrees=ref(0)
const name=ref((props.copyName||'').slice(0,44)+' · 转正')
const loading=ref(true),saving=ref(false),error=ref(''),grid=shallowRef()
const valid=computed(()=>Number.isFinite(degrees.value)&&Math.abs(degrees.value)<=180)
const transform=computed(()=>{
  const {width:w,height:h,yaw=0}=grid.value
  const a=-yaw-(valid.value?degrees.value:0)*Math.PI/180
  const c=Math.abs(Math.cos(a)),s=Math.abs(Math.sin(a))
  const scale=96/Math.max(w*c+h*s,h*c+w*s)
  return {width:w*scale+'%',height:h*scale+'%',transform:'rotate('+a+'rad)'}
})
onMounted(async()=>{
  dialog.value.showModal()
  const id=props.id
  try{
    const [data,estimate]=await Promise.all([
      sensorRequest('/sensors/maps/grid?id='+encodeURIComponent(id)),
      sensorRequest('/sensors/maps/action',{op:'alignment',id})
    ])
    if(!preview.value)return
    const tile=mapTile(data,darkView.value,true)
    preview.value.width=data.width
    preview.value.height=data.height
    preview.value.getContext('2d').drawImage(tile,0,0)
    grid.value=data
    suggestion.value=estimate.degrees
    degrees.value=Number.isFinite(props.initial)?props.initial:suggestion.value??0
  }catch(e){error.value=e.message}
  finally{loading.value=false}
})
async function apply(){
  if(!grid.value||!valid.value||saving.value)return
  if(!props.copyName)return emit('apply',degrees.value)
  if(!name.value.trim()||!degrees.value)return
  saving.value=true
  error.value=''
  try{
    const saved=await sensorRequest('/sensors/maps/action',{op:'align',id:props.id,degrees:degrees.value,name:name.value.trim()},120000)
    emit('saved',saved)
  }catch(e){error.value=e.message}
  finally{saving.value=false}
}
</script>

<template>
  <Teleport to="body">
    <dialog ref="dialog" aria-label="地图转正" @cancel.prevent="!saving&&emit('close')">
      <form @submit.prevent="apply">
        <strong>地图转正</strong>
        <div class="preview">
          <canvas ref="preview" v-show="grid" :style="grid?transform:null"></canvas>
          <span v-if="loading">正在分析地图方向…</span>
        </div>
        <template v-if="grid">
          <div class="row">
            <Button variant="outline" size="sm" type="button" :disabled="saving||suggestion==null" @click="degrees=suggestion">{{suggestion==null?'未找到主方向':'自动 '+suggestion+'°'}}</Button>
            <Button variant="outline" size="sm" type="button" :disabled="saving" @click="degrees=0">原始方向</Button>
            <label>逆时针 <input v-model.number="degrees" type="number" min="-180" max="180" step="any" required :disabled="saving"> °</label>
          </div>
          <input v-model.number="degrees" aria-label="微调地图角度" type="range" min="-180" max="180" step="0.1" :disabled="saving">
          <label v-if="copyName">新地图名称 <input v-model="name" maxlength="50" required :disabled="saving"></label>
        </template>
        <span v-if="error" role="alert">{{error}}</span>
        <div class="actions">
          <Button variant="outline" size="sm" type="button" :disabled="saving" @click="emit('close')">取消</Button>
          <Button type="submit" size="sm" class="primary" :disabled="saving||!grid||!valid||(copyName&&(!name.trim()||!degrees))">{{copyName?(saving?'正在另存…':'另存为新地图'):'应用角度'}}</Button>
        </div>
      </form>
    </dialog>
  </Teleport>
</template>

<style scoped>
dialog{padding:18px;border:none;border-radius:14px;background:var(--panel);color:var(--ink);width:min(92vw,510px);max-height:95dvh;overflow:auto}
dialog::backdrop{background:#07172999}
form{display:grid;gap:12px;font-size:14px}
strong{font-size:17px}
.preview{width:min(100%,50dvh);aspect-ratio:1;justify-self:center;display:flex;justify-content:center;align-items:center;background:var(--view-bg);position:relative;border-radius:8px;overflow:hidden;color:var(--view-ink)}
.preview::after{content:'';position:absolute;inset:0;background:linear-gradient(#aecbf92b 1px,transparent 1px),linear-gradient(90deg,#aecbf92b 1px,transparent 1px);background-size:10% 10%}
canvas{flex:none;max-width:none;max-height:none;image-rendering:pixelated}
.row,.actions,label{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.actions{justify-content:flex-end}
.row label{margin-left:auto}
input,button{font:inherit;border:1px solid var(--edge);border-radius:7px;background:var(--panel);color:inherit;padding:7px}
input[type=number]{width:88px}
input[type=range]{width:100%;padding:0}
input:not([type]){flex:1;min-width:0}
.primary{color:white;background:#245bcc;border-color:#245bcc}
button:enabled{cursor:pointer}
button:disabled{opacity:.5}
[role=alert]{color:#ac2739}
</style>
