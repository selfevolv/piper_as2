<script setup>
import Button from '../../shared/ui/Button.vue'
import {onBeforeUnmount,ref,watch} from 'vue'

const props=defineProps({visible:Boolean})
const active=ref(false),preview=ref(null),sources=ref([]),message=ref('')
let generation=0
function closeCamera(){
 generation++
 active.value=false
 message.value=''
 const el=preview.value
 el?.srcObject?.getTracks().forEach(track=>track.stop())
 if(el)el.srcObject=null
}
async function openCamera(id){
 closeCamera()
 active.value=true
 message.value='等待相机授权'
 const request=generation
 try{
  const media=navigator.mediaDevices
  const stream=await media.getUserMedia({audio:false,video:id?{deviceId:{exact:id}}:true})
  if(request!==generation){stream.getTracks().forEach(track=>track.stop());return}
  preview.value.srcObject=stream
  const track=stream.getVideoTracks()[0]
  track.onended=()=>{
   if(request!==generation)return
   closeCamera()
   message.value='相机已断开'
  }
  message.value=''
  const list=await media.enumerateDevices()
  if(request===generation)sources.value=list.filter(d=>d.kind==='videoinput')
 }catch{
  if(request===generation&&!preview.value.srcObject){
   active.value=false
   message.value='无法打开相机，请检查设备和权限'
  }
 }
}
watch(()=>props.visible,visible=>{if(!visible)closeCamera()})
onBeforeUnmount(closeCamera)
</script>
<template>
 <div class="patrol-camera">
  <video ref="preview" v-show="active&&!message" autoplay muted playsinline aria-label="外接相机实拍"></video>
  <span v-if="message" class="viewLabel">{{message}}</span>
  <div class="sources viewTools">
   <select v-if="active&&sources.length>1" aria-label="选择外接相机" :value="preview?.srcObject?.getVideoTracks()[0]?.getSettings().deviceId" @change="openCamera($event.target.value)">
    <option v-for="(source,i) in sources" :key="source.deviceId" :value="source.deviceId">{{source.label||'相机 '+(i+1)}}</option>
   </select>
   <Button variant="outline" size="sm" type="button" @click="active?closeCamera():openCamera()">{{active?'关闭外接相机':'开启外接相机'}}</Button>
  </div>
 </div>
</template>
<style scoped>
.patrol-camera{position:relative;min-width:0;min-height:0;background:var(--view-bg);display:grid;place-items:center;color:var(--view-muted);font-size:12px;overflow:hidden}
video{position:absolute;inset:0;width:100%;height:100%;object-fit:contain}
.sources{position:absolute;bottom:14px;display:flex;flex-wrap:wrap;justify-content:center;gap:5px;max-width:100%}
select{max-width:100%;background:var(--view-tool);color:var(--view-ink);border:1px solid var(--view-edge);padding:5px;border-radius:5px;cursor:pointer;font:inherit}
</style>
