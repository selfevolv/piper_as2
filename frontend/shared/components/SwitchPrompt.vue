<script setup>
import Button from '../ui/Button.vue'

import {nextTick,onBeforeUnmount,shallowRef,useTemplateRef} from 'vue'

const dialog=useTemplateRef('dialog')
const request=shallowRef(null)
let resolve
function finish(accepted=false){
  dialog.value?.close()
  resolve?.(accepted)
  resolve=null
  request.value=null
}
async function ask(options){
  if(request.value)return false
  request.value=options
  await nextTick()
  if(!dialog.value||!request.value)return false
  dialog.value.showModal()
  return new Promise(done=>{resolve=done})
}
function onSpace(event){
  if(request.value?.stop){
    event.preventDefault()
    stop()
  }
}
function stop(){
  const action=request.value?.stop
  finish()
  action?.()
}
onBeforeUnmount(()=>finish())
defineExpose({ask})
</script>

<template>
  <Teleport to="body">
    <dialog ref="dialog" class="ws-modal switchPrompt" aria-labelledby="switchTitle" aria-describedby="switchEffects"
            @cancel.prevent="finish()" @keydown.space="onSpace">
      <template v-if="request">
        <h2 id="switchTitle">{{request.title ?? `切换${request.kind}到「${request.name}」？`}}</h2>
        <p id="switchEffects">{{ request.effects }}</p>
        <div>
          <Button variant="outline" size="sm" autofocus type="button" id="keepCurrent" @click="finish()">取消</Button>
          <Button variant="ghost" size="sm" v-if="request.stop" type="button" class="ws-action brake" @click="stop">停止</Button>
          <Button size="sm" type="button" id="confirmSwitch" @click="finish(true)">{{request.action}}</Button>
        </div>
      </template>
    </dialog>
  </Teleport>
</template>

<style scoped>
.switchPrompt{width:420px;padding:20px;overflow-wrap:anywhere}
.switchPrompt h2{font-size:16px;line-height:1.5;margin:0}
.switchPrompt p{margin:10px 0 20px;color:var(--muted)}
.switchPrompt div{display:flex;gap:8px;justify-content:flex-end}
.switchPrompt .brake{order:-1;margin-right:auto;color:#b42318;border-color:#ffc8c3;background:#fff5f4}
</style>
