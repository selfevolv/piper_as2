<script setup>
import Button from '../../shared/ui/Button.vue'
import {computed, inject} from 'vue'
import DeviceLink from '../../communication/device/DeviceLink.vue'
import MotionPad from '../../control/input/MotionPad.vue'

defineProps({locked:Boolean})
defineEmits(['changed'])
const live=inject('live')
const {panel,ready,warning,toggleControl}=live
const eligible=computed(()=>ready.value&&!panel.current.check_sit)
const controls=inject('controls')
const {area,focusout,control}=controls
const inUse=computed(()=>!!panel.lease||!!panel.pending||!!panel.current.stop_pending)
</script>

<template>
<Teleport to="#pageActions" defer>
  <DeviceLink :locked="locked||inUse" @changed="live.poll();$emit('changed')"/>
</Teleport>
<section class="captureMotion" aria-label="移动控制">
  <div class="ws-heading">
    <h2>运动遥控</h2>
    <Button variant="default" size="sm" class="motionAccess" :disabled="!!panel.pending||(!panel.lease&&(!eligible||!panel.consent))"
      @click="toggleControl()">{{ panel.pending?'授权中…':panel.lease?'结束控制':'启用控制' }}</Button>
  </div>
  <label v-if="!panel.lease">
    <input type="checkbox" v-model="panel.consent" :disabled="!eligible||!!panel.pending">
    已确认周围安全
  </label>
  <div ref="area" role="group" aria-label="遥控按键" tabindex="-1" @focusout="focusout">
    <MotionPad/>
  </div>
  <p class="motionNote" role="status">{{ warning || control.notice || (panel.current.check_sit?'请在「运动控制」页退出坐姿。':'') }}</p>
</section>
</template>

<style scoped>
.captureMotion .ws-heading .motionAccess{width:auto;margin:0;min-height:32px;padding:0 12px;font-size:13px}
.captureMotion .motionAccess:enabled{background:var(--brand);border-color:var(--brand);color:white}
.captureMotion .motionAccess:enabled:hover{filter:brightness(.93)}
.captureMotion label{display:flex;align-items:center;gap:7px;margin:8px 0 12px;line-height:20px}
.captureMotion input{margin:0;width:15px;height:15px;accent-color:var(--brand)}
.captureMotion [tabindex="-1"]:focus{outline:none}
.captureMotion [tabindex="-1"]:focus-visible{outline:2px solid var(--brand);outline-offset:3px;border-radius:7px}
</style>
