<script setup>
import Button from '../../shared/ui/Button.vue'
defineProps({task:String,standalone:Boolean,physics:Boolean,dashboard:{type:String,default:''}})
const emit=defineEmits(['switch'])
</script>

<template>
  <div v-if="physics" class="simTabs">
    <a href="/simulation">
      <svg aria-hidden="true" viewBox="0 0 24 24"><path d="M20 12H4m7-7-7 7 7 7"/></svg>返回仿真操作
    </a>
  </div>
  <div v-else-if="standalone" class="ws-switch simTabs" role="group" aria-label="仿真任务">
    <Button size="sm" variant="ghost" v-for="[name,id,label] in [['operate','manual','运动控制'],['capture','simCaptureMode','采集建图'],['nav','auto','自主导航']]"
      :key="name" :id="id" :aria-pressed="task===name" @click="emit('switch',name)">{{label}}</Button>
  </div>
  <a v-else id="experiment" :href="dashboard+'/simulation?mode=mujoco'" title="独立实验 · 平地四足动力学">
    <svg aria-hidden="true" viewBox="0 0 24 24"><path d="m12 2 9 5v10l-9 5-9-5V7zM3 7l9 5 9-5m-9 5v10"/></svg>物理仿真
  </a>
</template>
